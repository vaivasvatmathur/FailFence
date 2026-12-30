"""Bearer-token authentication delegated to the external auth service."""

import logging
import time
from typing import Annotated

from fastapi import Header, HTTPException

import config
from security_client import ServiceUnavailable, post_json

logger = logging.getLogger("uvicorn.error")

CACHE_SECONDS = 600.0

# token -> (time stored, user or None if the token was rejected)
_decisions: dict[str, tuple[float, str | None]] = {}


def _cached(token: str) -> tuple[bool, str | None]:
    """Return whether a recent decision exists, and the decision."""
    stored_at, user = _decisions.get(token, (float("-inf"), None))
    return time.monotonic() - stored_at < CACHE_SECONDS, user


def _bearer_token(authorization: str | None) -> str:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Bearer token required")
    return token


async def require_user(authorization: Annotated[str | None, Header()] = None) -> str:
    """Return the authenticated user, or raise 401/503."""
    token = _bearer_token(authorization)
    known, user = _cached(token)

    if not (known and config.AUTH_CACHE_MODE == "ttl"):
        try:
            claims = await post_json(f"{config.AUTH_URL}/introspect", {"token": token})
        except ServiceUnavailable as exc:
            logger.warning("auth service unavailable: %s", exc)
            if known and user and config.AUTH_CACHE_MODE == "stale_if_error":
                return user
            if config.AUTH_FAILURE_MODE_ALLOW:
                return "unverified"
            raise HTTPException(503, "Authentication service unavailable") from exc

        user = str(claims["sub"]) if claims.get("active") is True and claims.get("sub") else None
        if config.AUTH_CACHE_MODE == "ttl" or (config.AUTH_CACHE_MODE != "off" and user):
            _decisions[token] = (time.monotonic(), user)

    if user is None:
        raise HTTPException(401, "Invalid token")
    return user


async def logout(authorization: Annotated[str | None, Header()] = None) -> dict[str, str]:
    """Revoke the caller's token."""
    token = _bearer_token(authorization)
    try:
        await post_json(f"{config.AUTH_URL}/revoke", {"token": token})
    except ServiceUnavailable as exc:
        raise HTTPException(503, "Authentication service unavailable") from exc
    if config.AUTH_CACHE_EVICT_ON_LOGOUT:
        _decisions.pop(token, None)
    return {"status": "logged out"}
