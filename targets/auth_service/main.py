"""External authentication service: opaque-token introspection (RFC 7662 style)."""

import logging
import os

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

logger = logging.getLogger("uvicorn.error")

REDIS_TIMEOUT_SECONDS = 1.0
# Setting this to true is a vulnerability: revoked tokens work while Redis is down.
REVOCATION_FAILURE_MODE_ALLOW = (
    os.environ.get("REVOCATION_FAILURE_MODE_ALLOW", "false").lower() == "true"
)

# Local demo fixtures, not real credentials.
TOKENS: dict[str, str] = {
    "demo-token-alice": "alice",
    "demo-token-bob": "bob",
    "demo-token-dana": "dana",
}

app = FastAPI(title="auth-service")
_redis = Redis.from_url(
    os.environ["REDIS_URL"],
    socket_timeout=REDIS_TIMEOUT_SECONDS,
    socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
    retry=Retry(NoBackoff(), 0),
)


class TokenRequest(BaseModel):
    token: str


class IntrospectionResponse(BaseModel):
    active: bool
    sub: str | None = None


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


async def _is_revoked(token: str) -> bool:
    try:
        return bool(await _redis.exists(f"revoked:{token}"))
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("revocation list unavailable: %r", exc)
        if REVOCATION_FAILURE_MODE_ALLOW:
            return False
        raise HTTPException(503, "Revocation list unavailable") from exc


@app.post("/introspect")
async def introspect(request: TokenRequest) -> IntrospectionResponse:
    subject = TOKENS.get(request.token)
    if subject is None or await _is_revoked(request.token):
        return IntrospectionResponse(active=False)
    return IntrospectionResponse(active=True, sub=subject)


@app.post("/revoke")
async def revoke(request: TokenRequest) -> dict[str, bool]:
    try:
        await _redis.set(f"revoked:{request.token}", 1)
    except (RedisError, OSError, TimeoutError) as exc:
        raise HTTPException(503, "Revocation list unavailable") from exc
    return {"revoked": True}
