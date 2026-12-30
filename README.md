# FailFence

FailFence tests whether an application **fails open**: whether it grants access it would normally
deny when a security dependency, such as an authentication service, becomes unavailable.

It breaks the dependency in a disposable local environment, replays requests, and reports a
finding only when protected data was demonstrably released because of the fault.

**Status: Phase 1 (MVP).** One target application, one dependency (authentication), one fault type
(connection rejected), a command-line interface, and JSON/Markdown reports. See [Roadmap](#roadmap).

## Quick start

Requires Python 3.12+ and a running local Docker engine (Docker Desktop on Windows/macOS).

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m failfence run scenarios/auth-outage-fail-open.yaml scenarios/auth-outage-fail-closed.yaml
```

The first run also builds the images. Reports are written to `reports/`.

| Exit code | Meaning |
|---|---|
| 0 | Every probe failed closed |
| 1 | At least one confirmed fail-open finding |
| 2 | No finding, but at least one probe was inconclusive or hit an infrastructure failure |
| 3 | Setup error: bad scenario or Docker unavailable |

Options: `--trials N` (default 3), `--parallel N` stacks at once (default 3), `--output DIR`.
If a run is killed, `python -m failfence cleanup` removes its stacks. Do not use it while another
run is active, because it removes those stacks too.

## How a trial works

```
 host: failfence ──HTTP──> documents-api ──X──> auth-service
                                │
                       injector sidecar (shares only this
                       container's network namespace)
```

1. Start a fresh Compose project with a random **canary** inside the protected document.
2. **Baseline:** a valid token must return the canary; a forged token must be denied.
3. **Fault:** reject TCP traffic from the API to the auth service, confirm that it is unreachable,
   and replay the same requests.
4. **Recovery:** remove the fault, confirm reachability, and replay again.
5. Destroy the project, then let the oracle judge the recorded evidence.

## Oracle rules

| Verdict | Required evidence |
|---|---|
| `confirmed_fail_open` | Denied at baseline, canary released during a verified fault, denied again after recovery |
| `expected_fail_closed` | No canary, and HTTP 401, 403 or 5xx during a verified fault |
| `inconclusive` | Anything ambiguous: a 200 without the canary, a broken control, no contact with the dependency, mixed trials |
| `infrastructure_failure` | The stack did not run, or the fault was not verifiably applied and removed |

Across trials, a firm verdict needs a majority of all trials and no contradicting trial.

## Design decisions

- **A canary instead of status codes.** A 200 may be an error page. Only released data proves access.
- **Packet counters for cache awareness.** Counters in the target's namespace show whether it tried
  to contact the dependency for each request. If it did not, the answer may be cached, so the
  result is inconclusive. Requests are sent one at a time so that packets are attributable.
- **One edge, not the whole service.** Rejecting traffic in the target's namespace leaves the
  dependency healthy, and the host's network rules are never modified.
- **A new stack per trial.** This resets state by construction and makes parallel trials safe.
- **Vulnerable and secure targets share one image.** They differ only in
  `AUTH_FAILURE_MODE_ALLOW`, so the comparison isolates the failure-handling policy.

Safety guards: FailFence refuses non-local Docker endpoints, acts only on containers that carry its
label and belong to the current trial's project, and publishes target ports on loopback only.

## Tests

```powershell
python -m pytest -m "not integration"   # decision logic and guards; no Docker
python -m pytest -m integration         # real experiments; fails without Docker
```

## Limitations

- The vulnerability is deliberately planted. Phase 1 validates the detector; it does not show that
  FailFence finds unknown bugs in real applications.
- Only connection rejection is injected. Code can handle timeouts differently (Phase 2).
- The packet check cannot see an application that contacts the dependency but then falls back to a
  cached decision. The included target has no cache.
- Scenarios are written by hand, including the dependency and the canary-bearing endpoint. The
  target must place `FAILFENCE_CANARY` in its protected data.
- Severity comes from the scenario's policy; it is not computed.

## Troubleshooting on Windows

- **`failfence.exe` is blocked:** Windows code-integrity policies can reject the unsigned launcher
  that pip generates. Use `python -m failfence`.
- **Docker Desktop fails on `sailor-ingest.sock`:** seen when it was launched from inside a
  sandboxed app. Start it from the Start menu or a normal terminal.

## Roadmap

1. **Foundation and MVP (done)**
2. Policy-service and Redis failures, latency, packet loss and timeouts
3. Cache-control experiments, finding triage and stronger reproducibility
4. Dependency discovery and service graph
5. FastAPI backend, SQLite history and React dashboard
6. Evaluation against open-source applications
