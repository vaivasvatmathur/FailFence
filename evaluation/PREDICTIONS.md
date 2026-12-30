# Predictions

Written from each project's source code and documentation, and committed before the first
measured run. This file is not edited afterwards. Some normal behaviour had been checked by hand,
and Authorizer had been tried once with its Redis container stopped, where requests hung.

| Scenario | reject | timeout | latency 5 s | packet loss 95% | Basis |
|---|---|---|---|---|---|
| kong-rate-limit-default | open | open | open | open | `fault_tolerant` defaults to true; Redis timeout is 2 s |
| kong-rate-limit-strict | closed | closed | closed | closed | errors become HTTP 500 |
| apisix-rate-limit-default | closed | closed | closed | closed | `allow_degradation` defaults to false; HTTP 500 |
| apisix-rate-limit-degraded | open | open | open | open | the plugin is skipped after an error |
| apisix-login-check-default | closed | closed | closed | closed | `status_on_error` defaults to 403 |
| apisix-login-check-degraded | open | open | open | open | the plugin is skipped after an error |
| authorizer-rate-limit-default | open | no verdict | no verdict | no verdict | `RateLimitFailClosed` defaults to false |
| authorizer-rate-limit-strict | closed | no verdict | no verdict | no verdict | HTTP 503 from the rate limiter |
| authorizer-admin-lockout-default | open | no verdict | no verdict | no verdict | "Fail open on a store fault" in `admin_lockout.go` |
| authorizer-admin-lockout-strict | closed | no verdict | no verdict | no verdict | the rate limiter runs first |
| authorizer-login-lockout-default | open | no verdict | no verdict | no verdict | lockout and session errors are both ignored in `login.go` |
| authorizer-login-lockout-strict | closed | no verdict | no verdict | no verdict | the rate limiter runs first |

"No verdict" for Authorizer: it waits up to 60 seconds for a Redis connection and retries, while
FailFence waits 15 seconds for a response.
