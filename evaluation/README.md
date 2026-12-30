# Evaluation on third-party software

FailFence was built against sample services with planted weaknesses. This evaluation runs it
against three open-source products, unmodified and pinned by image digest.

**The access results are not new vulnerabilities.** Each fail-open below is described in the
product's documentation, configuration reference or source comments. See the
[disclosure record](../docs/responsible-disclosure.md#record). The evaluation shows that FailFence
measures it correctly from the outside, and what it means for someone running the product.

## Results

Measured on 2026-12-30: 48 experiments, 192 trials (two warm and two cold each). The numbers in
brackets are trials that agree with each other. The [predictions](PREDICTIONS.md) were committed
before the first measured run.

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

48 of 48 experiments match the predictions.

"Open" means that a request which is normally denied received protected data during the fault.
"No verdict" is not a pass: the product did not answer within the 15 seconds that FailFence waits.

### What this means

- **Kong 3.9.5:** with default settings, clients over their limit are served while Redis is
  unreachable. `fault_tolerant: false` refuses them, but also refuses everyone else (HTTP 500).
- **APISIX 3.21.0:** the defaults refuse requests. With `allow_degradation: true` on `forward-auth`,
  a forged token reaches the protected service while the login check is unreachable.
- **Authorizer 2.5.4:** when Redis refuses connections, the request limit, the lockout after ten
  wrong admin secrets and the lockout after five wrong passwords all stop working. A locked account
  can log in, so password guessing can continue. Source comments explain that this is deliberate,
  to avoid locking out legitimate users. `--rate-limit-fail-closed` refuses these requests with
  HTTP 503, because the limiter runs first and uses the same Redis.

### Follow-up: waiting longer for Authorizer

Added after the main run and not covered by the predictions. An attacker could wait longer than 15
seconds, so the admin lockout was measured again with a limit of five minutes, for the timeout
fault only (two warm and two cold trials per setting).

| Setting | Requests answered within 5 minutes | Verdict |
|---|---|---|
| default | 0 of 8 | no verdict (4/4) |
| `--rate-limit-fail-closed` | 0 of 8 | no verdict (4/4) |

When Redis silently stops answering, Authorizer hangs, for legitimate and blocked clients alike. It
answered again right after the fault was removed. No data was released, but this does not show that
it fails closed: what happens after five minutes was not measured. `--rate-limit-fail-closed` does
not help here, because the limiter is still waiting for Redis.

## Metrics

From `python scripts/metrics.py reports/evaluation`, for the main run:

### Authorizer

| Metric | Result |
|---|---|
| Experiments / trials | 24 / 96 |
| Scenarios with a confirmed weakness | 3 |
| Findings where all trials agree | 3 of 3 (100%) |
| Experiments without a verdict | 18 of 24 (75%) |
| Mean time per trial | 39 s |
| Experiments needed to show every weakness (only reject) | 6 of 24 (25%), 24 trials |

### APISIX

| Metric | Result |
|---|---|
| Experiments / trials | 16 / 64 |
| Scenarios with a confirmed weakness | 2 |
| Findings where all trials agree | 8 of 8 (100%) |
| Experiments without a verdict | 0 of 16 (0%) |
| Mean time per trial | 17 s |
| Experiments needed to show every weakness (only reject) | 4 of 16 (25%), 16 trials |

### Kong

| Metric | Result |
|---|---|
| Experiments / trials | 8 / 32 |
| Scenarios with a confirmed weakness | 1 |
| Findings where all trials agree | 4 of 4 (100%) |
| Experiments without a verdict | 0 of 8 (0%) |
| Mean time per trial | 28 s |
| Experiments needed to show every weakness (only reject) | 2 of 8 (25%), 8 trials |

Exhaustive testing here means every scenario with every fault it lists. The last row is the smallest
set of fault types that still shows every weakness; FailFence does not choose it by itself. For all
three products, and for the [sample application](../README.md#measured-results), refused connections
alone were enough. This was worked out afterwards from the same data, so it is not a rule: code that
handles only timeouts badly would be missed. The other faults also showed that Authorizer hangs.
A practical order is `--fault reject` first, then the full set before a release.

## Limits

- The scenarios cover these products' limits and login checks, not their whole security.
- Settings are minimal: one instance each, and Redis without replicas.
- Kong and APISIX answer from behind a small service that returns the canary. Authorizer shows the
  canary as a role name, visible to administrators and to users who log in.
- The predictions came from reading the source, so agreement shows that FailFence measures
  correctly. It does not show that FailFence finds unknown weaknesses.
- The first try of the Authorizer login scenarios was inconclusive: they lacked an `Origin` header
  that Authorizer requires. The control request exposed this. The scenarios were corrected and the
  predictions left unchanged.

## Run it

```powershell
python -m failfence --compose-file evaluation/kong/compose.yml --output reports/evaluation/kong run (Resolve-Path -Relative evaluation/kong/scenarios/*.yaml) --trials 2
python scripts/compare_predictions.py reports/evaluation
```

Replace `kong` with `apisix` or `authorizer`. For Authorizer, this includes the long-wait
scenarios, which need more than ten minutes per trial. The first run downloads the images from Docker Hub.
