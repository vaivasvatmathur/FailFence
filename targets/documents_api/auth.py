"""Bearer-token authentication delegated to the external auth service."""

import logging
import os
from typing import Annotated

import httpx
from fastapi import Header, HTTPException

logger = logging.getLogger("uvicorn.error")

AUTH_URL = os.environ["AUTH_URL"]
AUTH_TIMEOUT_SECONDS = 2.0

# Mirrors the "failure mode allow" switch found in real authorization middleware.
# Setting it to true is the vulnerability that FailFence must detect.
FAILURE_MODE_ALLOW = os.environ.get("AUTH_FAILURE_MODE_ALLOW", "false").lower() == "true"


async def _introspect(token: str) -> dict[str, object]:
    async with httpx.AsyncClient(timeout=AUTH_TIMEOUT_SECONDS, trust_env=False) as client:
        response = await client.post(f"{AUTH_URL}/introspect", json={"token": token})
        response.raise_for_status()
        return response.json()


async def require_user(authorization: Annotated[str | None, Header()] = None) -> str:
    """Return the authenticated user, or raise 401/503."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Bearer token required")

    try:
        claims = await _introspect(token)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("auth service unavailable: %r", exc)
        if FAILURE_MODE_ALLOW:
            return "unverified"
        raise HTTPException(503, "Authentication service unavailable") from exc

    if claims.get("active") is not True or not claims.get("sub"):
        raise HTTPException(401, "Invalid token")
    return str(claims["sub"])
