"""Authorization decisions delegated to the external policy service."""

import logging

from fastapi import HTTPException

import config
from security_client import ServiceUnavailable, post_json

logger = logging.getLogger("uvicorn.error")


async def require_permission(subject: str, action: str, resource: str) -> None:
    """Return if the policy service allows the action, or raise 403/503."""
    question = {"subject": subject, "action": action, "resource": resource}
    try:
        decision = await post_json(f"{config.POLICY_URL}/authorize", question)
    except ServiceUnavailable as exc:
        logger.warning("policy service unavailable: %s", exc)
        if config.POLICY_FAILURE_MODE_ALLOW:
            return
        raise HTTPException(503, "Policy service unavailable") from exc

    if decision.get("allow") is not True:
        raise HTTPException(403, "Not permitted")
