"""Bearer-token authentication delegated to the external auth service."""

import logging
from typing import Annotated

from fastapi import Header, HTTPException

import config
from security_client import ServiceUnavailable, post_json

logger = logging.getLogger("uvicorn.error")


async def require_user(authorization: Annotated[str | None, Header()] = None) -> str:
    """Return the authenticated user, or raise 401/503."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Bearer token required")

    try:
        claims = await post_json(f"{config.AUTH_URL}/introspect", {"token": token})
    except ServiceUnavailable as exc:
        logger.warning("auth service unavailable: %s", exc)
        if config.AUTH_FAILURE_MODE_ALLOW:
            return "unverified"
        raise HTTPException(503, "Authentication service unavailable") from exc

    if claims.get("active") is not True or not claims.get("sub"):
        raise HTTPException(401, "Invalid token")
    return str(claims["sub"])
