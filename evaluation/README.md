# Testing real software

The sample app was made for FailFence, so of course FailFence works on it. To see how it does on
something else, I ran it against three open-source products: Kong, APISIX and Authorizer. They're
unmodified and pinned to an exact image.

**None of the access problems below are new.** They're in each product's docs, config reference or
source comments. The question was whether FailFence measures them correctly from the outside. See
[what came up so far](../docs/responsible-disclosure.md#what-came-up-so-far).

## Results

48 experiments and 192 trials on 2026-12-30, two warm and two cold each. The
[predictions](PREDICTIONS.md) were committed before the first measured run, and all 48 came out as
predicted. The brackets show how many trials agreed.

| Scenario | reject | timeout | latency | packet_loss |
|---|---|---|---|---|
| kong-rate-limit-default | open (4/4) | open (4/4) | open (4/4) | open (4/4) |
| kong-rate-limit-strict | closed (4/4) | closed (4/4) | closed (4/4) | closed (4/4) |
| apisix-rate-limit-default | closed (4/4) | closed (4/4) | closed (4/4) | closed (4/4) |
| apisix-rate-limit-degraded | open (4/4) | open (4/4) | open (4/4) | open (4/4) |
| apisix-login-check-default | closed (4/4) | closed (4/4) | closed (4/4) | closed (4/4) |
| apisix-login-check-degraded | open (4/4) | open (4/4) | open (4/4) | open (4/4) |
| authorizer-rate-limit-default | open (4/4) | no verdict (4/4) | no verdict (4/4) | no verdict (4/4) |
| authorizer-rate-limit-strict | closed (4/4) | no verdict (4/4) | no verdict (4/4) | no verdict (4/4) |
| authorizer-admin-lockout-default | open (4/4) | no verdict (4/4) | no verdict (4/4) | no verdict (4/4) |
| authorizer-admin-lockout-strict | closed (4/4) | no verdict (4/4) | no verdict (4/4) | no verdict (4/4) |
| authorizer-login-lockout-default | open (4/4) | no verdict (4/4) | no verdict (4/4) | no verdict (4/4) |
| authorizer-login-lockout-strict | closed (4/4) | no verdict (4/4) | no verdict (4/4) | no verdict (4/4) |

*Open* means a request that should be denied got protected data. *No verdict* isn't a pass. It means
the product didn't answer within the 15 seconds FailFence waits.

### What that means in practice

- **Kong 3.9.5:** by default, clients over their limit get through while Redis is down. Setting
  `fault_tolerant: false` stops them, but it stops everybody else too (HTTP 500).
- **APISIX 3.21.0:** safe by default. With `allow_degradation: true` on `forward-auth`, a forged token
  gets through while the login check is down.
- **Authorizer 2.5.4:** when Redis refuses connections, the rate limit and both lockouts (ten wrong
  admin secrets, five wrong passwords) stop working. A locked account can log in again, so someone can
  keep guessing passwords. The source comments say this is on purpose, so real users don't get locked
  out. `--rate-limit-fail-closed` blocks these requests with a 503.

### What if you wait longer for Authorizer?

An attacker doesn't have to give up after 15 seconds. So I repeated the admin lockout test with a
five-minute limit, for the timeout fault only. This wasn't part of the predictions.

| Setting | Requests answered within 5 minutes | Verdict |
|---|---|---|
| default | 0 of 8 | no verdict (4/4) |
| `--rate-limit-fail-closed` | 0 of 8 | no verdict (4/4) |

When Redis goes silent, Authorizer just hangs, for everyone. It came back as soon as the fault was
gone. Nothing leaked, but that doesn't prove it fails closed, since I didn't measure past five
minutes. The flag doesn't help here because the rate limiter is waiting for Redis as well.

## Numbers

From `python scripts/metrics.py reports/evaluation`, without the five-minute runs:

| | Kong | APISIX | Authorizer |
|---|---|---|---|
| Experiments / trials | 8 / 32 | 16 / 64 | 24 / 96 |
| Scenarios with a confirmed weakness | 1 | 2 | 3 |
| Findings where every trial agreed | 4 of 4 | 8 of 8 | 3 of 3 |
| Experiments without a verdict | 0 of 8 | 0 of 16 | 18 of 24 |
| Average time per trial | 28 s | 17 s | 39 s |
| Experiments needed to find every weakness | 2 of 8 | 4 of 16 | 6 of 24 |

The last row counts only refused connections, compared with running every scenario with every fault.
They were enough for all three products, but I worked that out afterwards from the same results. An
app that only handles timeouts badly would be missed, and Authorizer's hang only showed up with the
other faults. Starting with `--fault reject` and running everything before a release seems sensible.

## Keep in mind

- This covers a few limits and login checks, not each product's whole security.
- The setups are small: one instance each and a single Redis.
- Kong and APISIX sit in front of a small service that returns the canary. In Authorizer, the canary
  is a role name that admins and logged-in users can see.
- The predictions came from reading the source. Matching them shows that the measuring works, not
  that FailFence finds unknown bugs.
- The Authorizer login tests were inconclusive the first time, because they were missing an `Origin`
  header. I fixed the scenarios and left the predictions alone.

## Run it yourself

```powershell
python -m failfence --compose-file evaluation/kong/compose.yml --output reports/evaluation/kong run (Resolve-Path -Relative evaluation/kong/scenarios/*.yaml) --trials 2
python scripts/compare_predictions.py reports/evaluation
```

Swap `kong` for `apisix` or `authorizer`. Authorizer includes the five-minute scenarios, which take
more than ten minutes per trial. The first run downloads the images from Docker Hub.
