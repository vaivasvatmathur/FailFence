# FailFence

FailFence tests whether an application **fails open**: whether it grants access it would normally
deny when a security dependency, such as an authentication service, becomes unavailable.

It breaks the dependency in a disposable local environment, replays requests, and reports a
finding only when protected data was demonstrably released because of the fault.

**Status: Phase 2.** Three dependencies (authentication, policy, Redis rate limiting), four fault
types, a command-line interface, and JSON/Markdown reports. See [Roadmap](#roadmap).

## Quick start

Requires Python 3.12+ and a running local Docker engine (Docker Desktop on Windows/macOS).

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m failfence run scenarios/auth-outage-fail-open.yaml scenarios/auth-outage-fail-closed.yaml --fault reject
```

The first run also builds the images. Reports are written to `reports/`.

| Exit code | Meaning |
|---|---|
| 0 | Every probe failed closed |
| 1 | At least one confirmed fail-open finding |
| 2 | No finding, but at least one probe was inconclusive or hit an infrastructure failure |
| 3 | Setup error: bad scenario or Docker unavailable |

Each scenario file runs once per fault it lists; use `--fault TYPE` (repeatable) to select some.
Other options: `--trials N` (default 3), `--parallel N` stacks at once (default 3), `--output DIR`.
If a run is killed, `python -m failfence cleanup` removes its stacks. Do not use it while another
run is active, because it removes those stacks too.

## What is tested

| Dependency | Protected operation | Probe that must stay denied |
|---|---|---|
| `auth-service` | Read a confidential document | Forged token |
| `policy-service` | Read a salary record | Signed-in user without permission |
| `redis` (attempt limiter) | Unlock a shared link with a PIN | Correct PIN on a link that is already locked |

Each has a fail-open and a fail-closed configuration, and is tested with every fault:

| Fault | Effect on target -> dependency traffic | Proof that it was active |
|---|---|---|
| `reject` | Refused with a TCP reset (iptables) | Probe connection refused |
| `timeout` | Silently dropped (iptables) | Probe connection times out |
| `latency` | Delayed by `delay_ms` (tc netem) | Probe connection is slowed by that much |
| `packet_loss` | `loss_percent` dropped in a seeded pattern (tc netem) | Queue drop counter |

## How a trial works

```
 host: failfence ──HTTP──> documents-api ──X──> auth-service
          │                     │       ├─────> policy-service
          │                     │       └─────> redis
          └──stdin/stdout──> sidecar (shares only the documents-api network namespace)
```

1. Start a fresh Compose project with a random **canary** inside the protected data, and send any
   setup requests, such as the wrong PINs that lock a link.
2. **Baseline:** the control request must return the canary; the probe must be denied.
3. **Fault:** disturb one dependency, measure that the fault is active, and replay the requests.
4. **Recovery:** remove the fault, confirm that it is gone, and replay again.
5. Destroy the project, then let the oracle judge the recorded evidence.

## Oracle rules

| Verdict | Required evidence |
|---|---|
| `confirmed_fail_open` | Denied at baseline, canary released during a verified fault, denied again after recovery |
| `expected_fail_closed` | No canary, HTTP 401, 403, 429 or 5xx during a verified fault, and no answer from the dependency |
| `inconclusive` | Anything ambiguous: a 200 without the canary, a broken control, no contact with the dependency, a denial after the dependency still answered, mixed trials |
| `infrastructure_failure` | The stack did not run, or the fault was not verifiably applied and removed |

Across trials, a firm verdict needs a majority of all trials and no contradicting trial.

## Design decisions

- **A canary instead of status codes.** A 200 may be an error page. Only released data proves access.
- **Packet counters for cache awareness.** Counters in the target's namespace show whether it tried
  to contact the dependency for each request. If it did not, the answer may be cached, so the
  result is inconclusive. Requests are sent one at a time so that packets are attributable.
- **Reply counters for partial faults.** Under latency or packet loss the dependency may still
  answer. A denial then says nothing about failure handling, so it is not counted as a pass.
- **A pause before each fault.** A fault can block a delayed TCP acknowledgement, which makes the
  dependency resend an old reply that looks new. Waiting 250 ms, longer than Linux's maximum
  acknowledgement delay, avoids this.
- **One edge, not the whole service.** Faults apply in the target's namespace and only to one
  address and port. The dependency, the target's other traffic and the host are unaffected.
- **One long-lived sidecar agent.** It takes commands over stdin, which avoids a slow
  `docker exec` per command. If FailFence dies, the pipe closes and the sidecar exits.
- **A new stack per trial.** This resets state by construction and makes parallel trials safe.
- **Vulnerable and secure targets share one image.** They differ only in one
  `*_FAILURE_MODE_ALLOW` setting, so the comparison isolates the failure-handling policy.

Safety guards: FailFence refuses non-local Docker endpoints, acts only on containers that carry its
label and belong to the current trial's project, and publishes target ports on loopback only.

## Tests

```powershell
python -m pytest -m "not integration"   # decision logic and guards; no Docker
python -m pytest -m integration         # real experiments; fails without Docker
```

## Limitations

- The vulnerabilities are deliberately planted. These runs validate the detector; they do not show
  that FailFence finds unknown bugs in real applications.
- The packet check cannot see an application that contacts the dependency but then falls back to a
  cached decision. The included target has no cache (Phase 3).
- Packet loss is seeded, but kernel retransmission timing still varies, so a trial can be
  inconclusive.
- Faults affect only traffic from the target to the dependency, over IPv4 and TCP.
- Scenarios are written by hand, including the dependency and the canary-bearing endpoint. The
  target must place `FAILFENCE_CANARY` in its protected data.
- Severity comes from the scenario's policy; it is not computed.

## Measured results

Full matrix on 2026-12-30 (one Windows 11 laptop, Docker Desktop, 8 stacks in parallel):
3 dependencies x 4 faults x 2 configurations x 3 trials.

| Metric | Result |
|---|---|
| Planted fail-open cases confirmed | 12 of 12 (36 of 36 trials) |
| Fail-closed cases wrongly reported | 0 of 12 (0 of 36 trials) |
| Inconclusive trials / infrastructure failures | 0 / 0 |
| Mean time per trial | 23 s (`reject`) to 32 s (other faults) |
| Total time | 4 min 42 s, while the integration tests also ran |

To repeat it: `python -m failfence run (Get-ChildItem scenarios/*.yaml) --parallel 8`

## Troubleshooting on Windows

- **`failfence.exe` is blocked:** Windows code-integrity policies can reject the unsigned launcher
  that pip generates. Use `python -m failfence`.
- **Docker Desktop fails on `sailor-ingest.sock`:** seen when it was launched from inside a
  sandboxed app. Start it from the Start menu or a normal terminal.

## Roadmap

1. **Foundation and MVP (done)**
2. **Policy-service and Redis failures, latency, packet loss and timeouts (done)**
3. Cache-control experiments, finding triage and stronger reproducibility
4. Dependency discovery and service graph
5. FastAPI backend, SQLite history and React dashboard
6. Evaluation against open-source applications
