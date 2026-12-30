# FailFence

[![Tests](https://github.com/vaivasvatmathur/FailFence/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/vaivasvatmathur/FailFence/actions/workflows/tests.yml)

What does your app do when its login service goes down? Hopefully it says no. Some apps shrug and
let everyone in. That's called *failing open*, and it's easy to miss because everything looks fine
until the day something breaks.

FailFence breaks things on purpose to find out. It starts your app in Docker, cuts it off from one
security dependency (auth, a policy service, Redis), sends the same requests again, and checks
whether protected data leaks.

![Dashboard board with a verdict for every scenario and fault of the sample app](docs/images/board.png)

*Results for the sample app. The unsafe settings are there on purpose.*

## What it does

- Injects four kinds of faults: refused connections, timeouts, latency and packet loss
- Plants a random secret in the protected data, so a leak is proven and not guessed from a status code
- Tells a real fail-open apart from a stale cached login
- Maps which services talk to each other, including connections you can't see from outside
- Has a web dashboard for running tests, reading the evidence and reviewing findings

I also ran it against [Kong, APISIX and Authorizer](evaluation/README.md) to see how it does on
software that wasn't written for it.

**Built with:** Python, FastAPI, SQLite, React, TypeScript, Tailwind, Docker, iptables and tc.

## Try it

You need Python 3.12+ and Docker running on your machine.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m failfence run scenarios/auth-outage-fail-open.yaml scenarios/auth-outage-fail-closed.yaml --fault reject
```

The first run takes longer because it builds the images. It tests the same app with an unsafe and a
safe setting, so you should get one `CONFIRMED_FAIL_OPEN` and one `EXPECTED_FAIL_CLOSED`. The full
reports end up in `reports/`.

Useful options:

| Option | What it does |
|---|---|
| `--fault TYPE` | Only run this fault. Can be repeated |
| `--trials N` | Warm trials and cold trials to run, N of each (default 3) |
| `--parallel N` | How many stacks to run at once (default 3, max 10) |
| `--output DIR` | Where reports go. Put it before `run` |

The exit code is 0 if all is well, 1 if there's an open finding, 2 if a test couldn't be decided and
3 if the setup is wrong. That makes it usable in CI.

If you kill a run halfway, `python -m failfence cleanup` removes what's left. Don't use it while
another run is going, because it will remove those containers too.

## Dashboard

The dashboard needs Node.js 20.19+ or 22.12+ to build:

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
python -m failfence serve
```

Then open http://127.0.0.1:8700. You get:

- **Board:** the latest result for every scenario and fault, and a button to run more
- **Findings:** what went wrong, the evidence, how to reproduce it and how to fix it
- **History:** every experiment so far, trial by trial
- **Service map:** which services each request touches, step by step

A finding shows what leaked and the command to see it again:

![A finding: a forged token gets HTTP 200 while the auth service is failing, and HTTP 401 afterwards](docs/images/finding.png)

The service map is built from real network traffic:

![Service map: documents-api calls auth-service, policy-service and redis, and auth-service calls redis](docs/images/map.png)

The dashboard includes the sample app and everything in `evaluation/`. To test something else, point it at a folder
with a Compose file and a `scenarios` folder: `python -m failfence serve --target path/to/folder`.

Command-line runs show up here as well. Older reports can be added with `python -m failfence import`.

The dashboard can start containers and has no login, so it only listens on your own machine and
rejects requests coming from other websites.

## Results

The sample app has weaknesses built in on purpose, so the right answer for each test is known. This
is the full set, run on 2026-12-30 from a fresh clone on a Windows 11 laptop, with 8 stacks at a time:

| | |
|---|---|
| Experiments / trials | 34 / 136 |
| Planted weaknesses found | 18 of 18 |
| False alarms on safe settings | 0 of 16 |
| Trials without a clear answer | 0 of 136 |
| Findings where every trial agreed | 18 of 18 |
| Average time per trial | 21 s |
| Total time | 6 min 20 s |

Refused connections alone (11 of the 34 experiments) would have found every weakness here. I only
know that from looking at the results afterwards, so don't take it as a rule.

To run it yourself:

```powershell
python -m failfence run (Get-ChildItem scenarios/*.yaml) --trials 2 --parallel 8
python scripts/metrics.py
```

## How it works

For every trial, FailFence starts a new copy of the app, checks that it behaves normally, breaks one
connection, repeats the requests, fixes the connection and checks that the app recovers. Then it
throws the whole thing away.

Half the trials are "cold": the app has never seen the request before the fault starts, so a cache
can't be the reason it lets someone in. Comparing cold and warm trials is how FailFence tells the two
problems apart.

There's more in [how it works](docs/how-it-works.md): the faults, how a verdict is decided, reviewing
findings, and why things are built the way they are.

## Limitations

- You write the scenarios by hand, and the app has to put the `FAILFENCE_CANARY` value in its
  protected data.
- The weaknesses in the sample app are planted, and what I saw in the other products was mostly
  documented already. So this shows the measuring works, not that it finds unknown bugs.
- Faults only cover IPv4 and TCP traffic from the app to the dependency.
- Caches outside the Docker stack aren't reset between trials.
- Packet loss follows a fixed pattern, but kernel timing still varies, so a trial can be inconclusive.
- The service map only shows connections that the test requests actually trigger.
- Severity is set in the scenario. It isn't calculated.

Only use this on software you run yourself or have permission to test. If it finds something in
someone else's project, [report it privately first](docs/responsible-disclosure.md).

## Development

```powershell
python -m pytest -m "not integration"   # quick, no Docker needed
python -m pytest -m integration         # runs real experiments in Docker
```

The dashboard has its own browser tests. They click through the built pages in a real browser, with the
real API behind them and made-up trials instead of containers:

```powershell
python -m pip install -e ".[browser]"
npm --prefix frontend run build
python -m pytest tests/browser --browser-channel msedge   # or chrome
```

GitHub Actions runs all of them on every push.

For frontend work, run `python -m failfence serve` and `npm --prefix frontend run dev` side by side.
If you change the API, run `python scripts/export_openapi.py` and `npm --prefix frontend run types`.
There's a test that fails if you forget the first one.

**Windows problems**

- `failfence.exe` gets blocked: some Windows policies don't like unsigned launchers. Use
  `python -m failfence` instead.
- Docker Desktop fails with an error about `sailor-ingest.sock`: start it from the Start menu or a
  normal terminal, not from inside another app.

## License

[MIT](LICENSE)
