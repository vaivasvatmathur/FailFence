"""Redis-backed fixed-window limiter that protects PINs from brute force."""

import logging

from fastapi import HTTPException
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

import config

logger = logging.getLogger("uvicorn.error")

MAX_ATTEMPTS = 3
WINDOW_SECONDS = 600
TIMEOUT_SECONDS = 1.0

_redis = Redis.from_url(
    config.REDIS_URL,
    socket_timeout=TIMEOUT_SECONDS,
    socket_connect_timeout=TIMEOUT_SECONDS,
    retry=Retry(NoBackoff(), 0),
)


async def limit_attempts(key: str) -> None:
    """Count one attempt, or raise 429 over the limit and 503 if Redis is unavailable."""
    try:
        async with _redis.pipeline(transaction=True) as pipeline:
            pipeline.incr(f"attempts:{key}")
            pipeline.expire(f"attempts:{key}", WINDOW_SECONDS, nx=True)
            attempts, _ = await pipeline.execute()
    except (RedisError, OSError, TimeoutError) as exc:
        logger.warning("rate limiter unavailable: %r", exc)
        if config.RATE_LIMIT_FAILURE_MODE_ALLOW:
            return
        raise HTTPException(503, "Rate limiter unavailable") from exc

    if attempts > MAX_ATTEMPTS:
        raise HTTPException(429, "Too many attempts")
