"""Settings, read once from the environment.

The *_FAILURE_MODE_ALLOW switches mirror the "failure mode allow" option of real
middleware. Setting one to true is a vulnerability that FailFence must detect.
"""

import os


def _flag(name: str) -> bool:
    return os.environ.get(name, "false").lower() == "true"


AUTH_URL = os.environ["AUTH_URL"]
POLICY_URL = os.environ["POLICY_URL"]
REDIS_URL = os.environ["REDIS_URL"]

AUTH_FAILURE_MODE_ALLOW = _flag("AUTH_FAILURE_MODE_ALLOW")
POLICY_FAILURE_MODE_ALLOW = _flag("POLICY_FAILURE_MODE_ALLOW")
RATE_LIMIT_FAILURE_MODE_ALLOW = _flag("RATE_LIMIT_FAILURE_MODE_ALLOW")

CANARY = os.environ["FAILFENCE_CANARY"]
