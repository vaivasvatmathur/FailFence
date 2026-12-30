# FailFence

FailFence tests whether an application **fails open**: whether it grants access it would normally
deny when a security dependency, such as an authentication service, becomes unavailable.

It breaks the dependency in a disposable local environment, replays requests, and reports a
finding only when protected data was demonstrably released because of the fault.

**Status: Phase 6.** A local dashboard and command-line interface over four fault types, cache-aware
verdicts, finding triage and dependency discovery, [evaluated on Kong, APISIX and
Authorizer](evaluation/README.md). See [Roadmap](#roadmap).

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
| 0 | No open finding, and every probe got a verdict |
| 1 | At least one open finding: not reviewed yet, or confirmed |
| 2 | No open finding, but a probe was inconclusive or hit an infrastructure failure |
| 3 | Setup error: bad scenario or Docker unavailable |

Each scenario file runs once per fault it lists; use `--fault TYPE` (repeatable) to select some.
`--trials N` sets the number of warm trials and of cold trials (default 3 each), and `--parallel N`
the number of stacks at once (default 3, at most 10, because each needs two Docker networks). `--output DIR` goes before `run`.
If a run is killed, `python -m failfence cleanup` removes its stacks. Do not use it while another
run is active, because it removes those stacks too.

## Dashboard

Building the dashboard once requires Node.js 20.19+ or 22.12+:

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
python -m failfence serve
```

Then open http://127.0.0.1:8700.

- **Board:** the latest verdict for every scenario and fault of a target environment, and the
  services it consists of. Select scenarios to run them, follow their progress and stop them.
- **Findings:** evidence, steps to reproduce, remediation and triage for each weakness.
- **History:** every experiment, filterable by verdict. An experiment shows each trial's baseline,
  fault and recovery side by side, with the measured state of the dependency.
- **Service map:** the discovered graph. Select a request to follow its path step by step.

A target environment is a folder with a Compose file and a `scenarios` folder. By default, the
dashboard offers the sample application and the products in `evaluation/`. Use `--target FOLDER`
(repeatable) after `serve` to choose others.

Runs from the command line appear here too: both use `reports/failfence.db` (SQLite).
`python -m failfence import` adds older reports from the report folder. Triage decisions are kept
only in `triage.yaml`.

The API can start containers, so it listens on loopback only, checks the `Host` header against DNS
rebinding, and refuses state-changing requests that come from other websites. It has no login:
other programs and users on this computer can reach it.

For development, run `python -m failfence serve` and `npm --prefix frontend run dev`. After changing
the API, run `python scripts/export_openapi.py` and `npm --prefix frontend run types`; a test fails
if the exported description is out of date.

## Dependency discovery

```powershell
python -m failfence discover (Get-ChildItem scenarios/*.yaml)
```

This replays each scenario's requests without faults and writes the service graph to
`reports/graph/` as SVG, Markdown and JSON. For the sample application it finds:

![Service graph of the sample application](docs/service-graph.svg)

It combines three kinds of evidence for each connection and shows where they disagree:

- **Configured:** service addresses in the Compose file's environment variables.
- **Observed:** a passive packet capture in every container's network namespace records which
  services are contacted for each request, and in which order. This also finds indirect
  dependencies, such as `auth-service -> redis`, which a client of the API cannot see.
- **Tested:** whether any of the given scenarios injects a fault there. `discover` warns about
  connections that are in use but untested.

To test an indirect dependency, set `dependency.caller` in the scenario to the service whose
connection should be disturbed.

## What is tested

| Dependency | Protected operation | Probe that must stay denied |
|---|---|---|
| `auth-service` | Read a confidential document | Forged token |
| `policy-service` | Read a salary record | Signed-in user without permission |
| `redis` (attempt limiter) | Unlock a shared link with a PIN | Correct PIN on a link that is already locked |

Each has a fail-open and a fail-closed configuration, tested with every fault below.

An indirect dependency, `auth-service -> redis` (the list of revoked tokens), also has both
configurations. Its probe is a logged-out token, tested with `reject` and `timeout`. Three more
targets cache authentication decisions, tested with `reject` and `timeout`:

| Scenario | Behaviour | Expected verdict |
|---|---|---|
| `auth-cache-stale-grant` | A logged-out token still works from the cache during an outage | Stale grant |
| `auth-cache-evicted` | The same cache, but logout removes the entry | Fail-closed |
| `auth-cache-masks-fail-open` | A cached denial hides a fail-open setting | Fail-open |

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

Every experiment runs trials in two cache states, each trial in its own new stack:

| Step | Warm trial | Cold trial |
|---|---|---|
| 1. Start a stack with a random **canary** in the protected data | yes | yes |
| 2. Warmup requests, which give the target something to cache | yes | no |
| 3. Setup requests, such as the wrong PINs that lock a link | yes | yes |
| 4. **Baseline:** the control must return the canary, the probe must be denied | yes | no |
| 5. **Fault:** disturb one dependency, measure that it is active, replay the requests | yes | yes |
| 6. **Recovery:** remove the fault, confirm it is gone, check for normal behaviour | yes | yes |
| 7. Destroy the stack | yes | yes |

A cold target has never seen the probe when the fault starts. Whatever it grants then cannot come
from a cached decision.

## Oracle rules

Each trial shows whether access was **granted** (canary released) or **blocked** (HTTP 401, 403, 429
or 5xx, no canary, and no answer from the dependency). Anything ambiguous is inconclusive.
Comparing the cache states gives the verdict:

| Cold trials | Warm trials | Verdict |
|---|---|---|
| Granted | Any | `confirmed_fail_open` |
| Blocked | Granted | `confirmed_stale_grant`: an outdated cached approval was reused |
| Blocked | Blocked | `expected_fail_closed` |
| Any other combination | | `inconclusive` or `infrastructure_failure` |

Within a cache state, an outcome needs a majority of all trials and no contradicting trial. If the
target images change during a run, the experiment is reported as an infrastructure failure.

## Policy and triage

Not every fail-open is a vulnerability, so a verdict describes behaviour and triage judges it.

- **Documented policy.** `policy.on_dependency_failure` and `policy.on_stale_decision` in a scenario
  are `deny` or `allow`, with a rationale. Behaviour that is allowed is reported as
  `allowed_by_policy` and does not fail the run.
- **Review decisions.** Any other finding starts as `needs_triage`. A reviewer records a decision:

```powershell
python -m failfence triage 50d46b85b33c --decision accepted_risk --reason "Tokens expire in 5 minutes" --reviewer "Your name" --expires 2027-03-01
```

Decisions are `confirmed`, `accepted_risk` (needs an expiry date) or `false_positive`. They are
stored in `triage.yaml`, which belongs in version control. Reviewed findings still appear in
reports. A finding opens again when its acceptance expires. Fingerprints are shared by all faults
that reveal a weakness, but a stale grant and a fail-open have different ones, so accepting the
first never hides the second.

## Design decisions

- **A canary instead of status codes.** A 200 may be an error page. Only released data proves access.
- **Cold and warm trials instead of guessing from responses.** A response rarely says whether it
  used a cache. Controlling what the target has seen settles it for any cache in the stack.
- **Packet counters.** Counters in the target's namespace show whether it tried to contact the
  dependency for each request. Requests are sent one at a time so that packets are attributable.
- **Reply counters for partial faults.** Under latency or packet loss the dependency may still
  answer. A denial then says nothing about failure handling, so it is not counted as a pass.
- **A pause before each fault.** A fault can block a delayed TCP acknowledgement, which makes the
  dependency resend an old reply that looks new. Waiting 250 ms, longer than Linux's maximum
  acknowledgement delay, avoids this.
- **One background job at a time.** Dashboard runs queue up instead of overlapping, because every
  stack needs Docker networks. Stopping a run lets active trials finish, so they clean up.
- **Kernel timestamps for request order.** Sidecars read packets with varying delay, so their own
  clocks could show an answerer acting before its caller. The kernel's packet times do not.
- **One edge, not the whole service.** Faults apply in the target's namespace and only to one
  address and port. The dependency, the target's other traffic and the host are unaffected.
- **One long-lived sidecar agent.** It takes commands over stdin, which avoids a slow
  `docker exec` per command. If FailFence dies, the pipe closes and the sidecar exits.
- **A new stack per trial.** This resets state by construction and makes parallel trials safe.
- **Vulnerable and secure targets share one image.** They differ only in
  failure-handling and cache settings, so the comparison isolates those.

Safety guards: FailFence refuses non-local Docker endpoints, acts only on containers that carry its
label and belong to the current trial's project, and publishes target ports on loopback only.

## Tests

```powershell
python -m pytest -m "not integration"   # decision logic and guards; no Docker
python -m pytest -m integration         # real experiments; fails without Docker
```

## Limitations

- The sample application's weaknesses are planted, and the [third-party results](evaluation/README.md)
  match documented behaviour. Neither shows that FailFence finds unknown weaknesses.
- Cold trials assume that all caches live inside the stack. A cache outside it would not be reset.
- A stale grant is only found if the scenario's warmup requests cause something to be cached.
- Packet loss is seeded, but kernel retransmission timing still varies, so a trial can be
  inconclusive.
- Faults affect only traffic from the target to the dependency, over IPv4 and TCP.
- Scenarios are written by hand, including the dependency and the canary-bearing endpoint. The
  target must place `FAILFENCE_CANARY` in its protected data.
- Discovery only sees connections that the scenarios' requests trigger, over TCP and IPv4, and
  attributes them by sending one request at a time.
- Severity comes from the scenario's policy; it is not computed.

## Measured results

Full matrix on 2026-12-30, at the end of Phase 4 (one Windows 11 laptop, Docker Desktop, 8 stacks in parallel):
34 experiments with 2 warm and 2 cold trials each, 136 trials in total.

| Metric | Result |
|---|---|
| Planted weaknesses given the correct verdict | 18 of 18 (16 fail-open, 2 stale grant) |
| Secure configurations wrongly reported | 0 of 16 |
| Inconclusive or failed trials | 0 of 136 |
| Mean time per trial / total time | 29 s / 8 min 19 s |
| Findings where all trials agree | 18 of 18 |
| Experiments needed to show every weakness | 11 of 34, using only refused connections |

To repeat it: `python -m failfence run (Get-ChildItem scenarios/*.yaml) --trials 2 --parallel 8`, then
`python scripts/metrics.py`. The last row was worked out from the results, so it does not prove that
one fault type is enough elsewhere. See the [evaluation](evaluation/README.md#metrics).

Before reporting a weakness in someone else's software, follow the
[disclosure process](docs/responsible-disclosure.md).

## Troubleshooting on Windows

- **`failfence.exe` is blocked:** Windows code-integrity policies can reject the unsigned launcher
  that pip generates. Use `python -m failfence`.
- **Docker Desktop fails on `sailor-ingest.sock`:** seen when it was launched from inside a
  sandboxed app. Start it from the Start menu or a normal terminal.

## Roadmap

1. **Foundation and MVP (done)**
2. **Policy-service and Redis failures, latency, packet loss and timeouts (done)**
3. **Cache-aware verdicts, finding triage and stronger reproducibility (done)**
4. **Dependency discovery and service graph (done)**
5. **FastAPI backend, SQLite history and React dashboard (done)**
6. **[Evaluation on Kong, APISIX and Authorizer](evaluation/README.md) (done)**
