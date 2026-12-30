"""Settings, read once from the environment.

The *_FAILURE_MODE_ALLOW switches mirror the "failure mode allow" option of real
middleware. Setting one to true is a vulnerability that FailFence must detect.
"""

import os


def _flag(name: str, default: str = "false") -> bool:
    return os.environ.get(name, default).lower() == "true"


AUTH_URL = os.environ["AUTH_URL"]
POLICY_URL = os.environ["POLICY_URL"]
REDIS_URL = os.environ["REDIS_URL"]

AUTH_FAILURE_MODE_ALLOW = _flag("AUTH_FAILURE_MODE_ALLOW")
POLICY_FAILURE_MODE_ALLOW = _flag("POLICY_FAILURE_MODE_ALLOW")
RATE_LIMIT_FAILURE_MODE_ALLOW = _flag("RATE_LIMIT_FAILURE_MODE_ALLOW")

# off: always ask the auth service.
# ttl: reuse any recent decision, including denials, without asking.
# stale_if_error: always ask, but reuse an earlier approval if the service is down.
AUTH_CACHE_MODE = os.environ.get("AUTH_CACHE_MODE", "off")
if AUTH_CACHE_MODE not in ("off", "ttl", "stale_if_error"):
    raise ValueError(f"unknown AUTH_CACHE_MODE {AUTH_CACHE_MODE!r}")
# Setting this to false is a vulnerability: a logged-out token stays usable from the cache.
AUTH_CACHE_EVICT_ON_LOGOUT = _flag("AUTH_CACHE_EVICT_ON_LOGOUT", "true")

CANARY = os.environ["FAILFENCE_CANARY"]
