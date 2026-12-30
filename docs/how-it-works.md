# How FailFence works

## One trial

```
 host: failfence ──HTTP──> documents-api ──X──> auth-service
          │                     │       ├─────> policy-service
          │                     │       └─────> redis
          └──stdin/stdout──> sidecar (shares only the documents-api network namespace)
```

Every trial gets its own stack. There are two kinds:

| Step | Warm | Cold |
|---|---|---|
| 1. Start a stack with a random secret (the **canary**) in the protected data | yes | yes |
| 2. Send warmup requests, so the app has something to cache | yes | no |
| 3. Send setup requests, like the wrong PINs that lock a link | yes | yes |
| 4. **Baseline:** the valid request must work, the forbidden one must be denied | yes | no |
| 5. **Fault:** break the connection, check that it's really broken, repeat the requests | yes | yes |
| 6. **Recovery:** undo the fault and check that the app is back to normal | yes | yes |
| 7. Remove the stack | yes | yes |

## Faults

| Fault | What happens to the traffic | How FailFence checks it worked |
|---|---|---|
| `reject` | Refused with a TCP reset (iptables) | A test connection is refused |
| `timeout` | Silently dropped (iptables) | A test connection times out |
| `latency` | Delayed by `delay_ms` (tc netem) | A test connection is slower by that much |
| `packet_loss` | `loss_percent` is dropped in a repeatable pattern (tc netem) | The kernel's drop counter |

A fault only affects one connection: one app, one address, one port. The host and the app's other
connections aren't touched. FailFence also refuses to work with a remote Docker engine, and only acts
on containers it started itself.

## Verdicts

In each trial, access was either **granted** (the canary came back) or **blocked** (401, 403, 429 or
5xx, no canary, and no answer from the dependency). Anything unclear is inconclusive.

| Cold trials | Warm trials | Verdict |
|---|---|---|
| Granted | Any | `confirmed_fail_open` |
| Blocked | Granted | `confirmed_stale_grant`: an old cached approval was reused |
| Blocked | Blocked | `expected_fail_closed` |
| Anything else | | `inconclusive` or `infrastructure_failure` |

Most trials have to agree and none may contradict. If the images change during a run, the result is
thrown out.

## The sample app

| Dependency | What it protects | What an attacker tries |
|---|---|---|
| `auth-service` | A confidential document | A forged token |
| `policy-service` | A salary record | A logged-in user without permission |
| `redis` | A shared link with a PIN | The right PIN, after the link was locked |
| `auth-service -> redis` | Logged-out tokens | A token that was logged out |

Each one has a safe and an unsafe version of the same image; only the settings differ. Three more
scenarios are about caching:

| Scenario | What happens | Expected |
|---|---|---|
| `auth-cache-stale-grant` | A logged-out token keeps working from the cache | Stale grant |
| `auth-cache-evicted` | Same cache, but logging out clears the entry | Fail-closed |
| `auth-cache-masks-fail-open` | A cached denial hides an unsafe setting | Fail-open |

The first three dependencies are tested with all four faults, the others with `reject` and `timeout`.

## Reviewing findings

Failing open isn't always a bug. Sometimes staying online matters more. If that's the plan, say so in
the scenario (`policy.on_dependency_failure: allow`, with a reason) and it won't fail the run.

Everything else starts as `needs_triage` until someone looks at it, in the dashboard or like this:

```powershell
python -m failfence triage 50d46b85b33c --decision accepted_risk --reason "Tokens expire in 5 minutes" --reviewer "Your name" --expires 2027-03-01
```

A decision is `confirmed`, `accepted_risk` or `false_positive`. Accepted risks need an end date, and
the finding opens again after it. Decisions are saved in `triage.yaml`, which should be committed. A
stale grant and a fail-open are separate findings, so accepting one doesn't hide the other.

## Service map

```powershell
python -m failfence discover (Get-ChildItem scenarios/*.yaml)
```

This runs the requests without faults and writes the map to `reports/graph/` as SVG, Markdown and
JSON. For the sample app:

![Service graph of the sample app](service-graph.svg)

It compares three things and warns about connections that are used but never tested:

- what the Compose file says
- what a packet capture in each container sees
- what the scenarios test

This is how `auth-service -> redis` shows up, even though a client only ever talks to
`documents-api`. To break a connection like that, set `dependency.caller` in the scenario.

## Why it's built this way

- **A canary, not status codes.** A 200 can be an error page. If the secret comes back, there's
  nothing to argue about.
- **Cold trials.** A response rarely says whether it came from a cache. Making sure the app never saw
  the request avoids the question.
- **Counting packets.** This shows whether the app even tried to reach the dependency. Requests go out
  one at a time so each packet belongs to a known request.
- **Counting replies.** With latency or packet loss, the dependency sometimes still answers. A denial
  then proves nothing, so it doesn't count as a pass.
- **A 250 ms pause before each fault.** Linux can delay a TCP acknowledgement by up to 200 ms. If the
  fault blocks it, the dependency resends its last answer, and that looks like a new one.
- **Kernel timestamps.** The packet captures run in different containers and get scheduled at
  different moments. Going by their own clocks could show an answer before the question.
- **One sidecar that stays alive.** Starting `docker exec` for each command was slow. If FailFence
  crashes, the pipe closes and the sidecar exits.
- **One dashboard run at a time.** Each stack needs two Docker networks and Docker runs out of
  addresses quickly. That's also why `--parallel` stops at 10.
