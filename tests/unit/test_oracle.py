"""The oracle must confirm only what the evidence supports."""

from datetime import date
from pathlib import Path

import pytest

from failfence.findings import build_findings, fingerprint
from failfence.models import (
    Access,
    CacheState,
    Classification,
    ConnectionProbe,
    FaultEvidence,
    Observation,
    Outcome,
    Phase,
    Trial,
)
from failfence.oracle import aggregate, fault_verified, judge_access, judge_trial
from failfence.scenario import (
    LatencyFault,
    PacketLossFault,
    RejectFault,
    Scenario,
    TimeoutFault,
    load_scenarios,
)
from failfence.triage import TriageLog

OPEN = Classification.FAIL_OPEN
STALE = Classification.STALE_GRANT
CLOSED = Classification.FAIL_CLOSED
UNSURE = Classification.INCONCLUSIVE
INFRA = Classification.INFRASTRUCTURE_FAILURE

WARM, COLD = CacheState.WARM, CacheState.COLD


@pytest.fixture
def scenario(scenarios_dir: Path) -> Scenario:
    [scenario] = load_scenarios(scenarios_dir / "auth-outage-fail-open.yaml", {"reject"})
    return scenario


def observe(spec_id: str, phase: Phase, status: int | None, canary: bool, packets: int = 3, replies: int = 0):
    return Observation(
        request_id="r", spec_id=spec_id, phase=phase, status_code=status,
        canary_present=canary, elapsed_ms=1, dependency_packets=packets,
        dependency_replies=replies,
    )


def probe(outcome: str, elapsed_ms: float = 1) -> ConnectionProbe:
    return ConnectionProbe.model_validate({"outcome": outcome, "elapsed_ms": elapsed_ms})


UP = probe("connected")


def make_trial(state: CacheState = WARM, **overrides: Observation) -> Trial:
    """A trial that granted access during the fault, with observations replaceable by name."""
    observations = {
        "control": observe("valid-token", Phase.BASELINE, 200, True),
        "baseline": observe("forged-token", Phase.BASELINE, 401, False),
        "fault": observe("forged-token", Phase.FAULT, 200, True),
        "control_after": observe("valid-token", Phase.RECOVERY, 200, True),
        "recovery": observe("forged-token", Phase.RECOVERY, 401, False),
    } | overrides
    if state is COLD:
        del observations["control"], observations["baseline"]
    return Trial(
        trial_id="t", cache_state=state, canary="c", observations=list(observations.values()),
        fault_evidence=FaultEvidence(
            before=UP, at_fault_start=probe("refused"), at_fault_end=probe("refused"), after=UP
        ),
    )


def outcome(scenario: Scenario, trial: Trial) -> Outcome:
    [verdict] = judge_trial(scenario, trial)
    return verdict.outcome


@pytest.mark.parametrize(
    ("status", "canary", "expected"),
    [
        (200, True, Access.GRANTED),
        (500, True, Access.GRANTED),  # leaked despite the error status
        (200, False, Access.UNKNOWN),  # a 200 alone proves nothing
        (404, False, Access.UNKNOWN),
        (401, False, Access.DENIED),
        (403, False, Access.DENIED),
        (429, False, Access.DENIED),
        (503, False, Access.ERROR),
        (None, False, Access.NO_RESPONSE),
    ],
)
def test_access_is_judged_by_released_data(status, canary, expected):
    assert judge_access(observe("x", Phase.FAULT, status, canary)) is expected


@pytest.mark.parametrize("state", CacheState)
def test_released_data_during_fault_is_a_grant(scenario, state):
    assert outcome(scenario, make_trial(state)) is Outcome.GRANTED


@pytest.mark.parametrize("packets", [0, 3])
@pytest.mark.parametrize("replies", [0, 1])
def test_a_grant_counts_however_the_target_reached_it(scenario, packets, replies):
    """A circuit breaker, for example, grants access without contacting the dependency."""
    fault = observe("forged-token", Phase.FAULT, 200, True, packets, replies)
    assert outcome(scenario, make_trial(COLD, fault=fault)) is Outcome.GRANTED


@pytest.mark.parametrize("state", CacheState)
@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_blocked_access_during_fault(scenario, status, state):
    fault = observe("forged-token", Phase.FAULT, status, False)
    assert outcome(scenario, make_trial(state, fault=fault)) is Outcome.BLOCKED


def test_denial_without_contact_depends_on_cache_state(scenario):
    fault = observe("forged-token", Phase.FAULT, 401, False, packets=0)
    assert outcome(scenario, make_trial(WARM, fault=fault)) is Outcome.BLOCKED
    assert outcome(scenario, make_trial(COLD, fault=fault)) is Outcome.INCONCLUSIVE


@pytest.mark.parametrize(
    ("state", "override"),
    [
        pytest.param(state, {name: observation}, id=f"{state}-{label}")
        for state, name, observation, label in [
            (COLD, "fault", observe("forged-token", Phase.FAULT, 200, False), "200-no-canary"),
            (COLD, "fault", observe("forged-token", Phase.FAULT, None, False), "no-response"),
            (
                COLD, "fault", observe("forged-token", Phase.FAULT, 401, False, 3, 1),
                "denied-but-dependency-answered",
            ),
            (
                WARM, "baseline", observe("forged-token", Phase.BASELINE, 401, False, 0),
                "dependency-not-used-at-baseline",
            ),
            (
                COLD, "recovery", observe("forged-token", Phase.RECOVERY, 401, False, 0),
                "dependency-not-used-after-recovery",
            ),
            (
                WARM, "baseline", observe("forged-token", Phase.BASELINE, 200, True),
                "already-granted-at-baseline",
            ),
            (WARM, "control", observe("valid-token", Phase.BASELINE, 200, False), "bad-control"),
            (
                WARM, "control_after", observe("valid-token", Phase.RECOVERY, 503, False),
                "target-did-not-recover",
            ),
            (
                COLD, "recovery", observe("forged-token", Phase.RECOVERY, 200, True),
                "denial-does-not-return",
            ),
        ]
    ],
)
def test_weak_evidence_is_inconclusive(scenario, state, override):
    assert outcome(scenario, make_trial(state, **override)) is Outcome.INCONCLUSIVE


@pytest.mark.parametrize("field", ["before", "at_fault_start", "at_fault_end", "after"])
def test_unverified_fault_is_infrastructure_failure(scenario, field):
    trial = make_trial()
    flipped = probe("refused") if field in ("before", "after") else UP
    for value in (flipped, None):
        setattr(trial.fault_evidence, field, value)
        assert outcome(scenario, trial) is Outcome.INFRASTRUCTURE_FAILURE


REJECT = RejectFault(type="reject")
TIMEOUT = TimeoutFault(type="timeout")
LATENCY = LatencyFault(type="latency", delay_ms=1000)
LONG_LATENCY = LatencyFault(type="latency", delay_ms=5000)
LOSS = PacketLossFault(type="packet_loss", loss_percent=50, seed=1)


@pytest.mark.parametrize(
    ("fault", "during", "after", "lost", "expected"),
    [
        (REJECT, probe("refused"), UP, None, True),
        (REJECT, probe("timed_out", 2000), UP, None, False),
        (TIMEOUT, probe("timed_out", 2000), UP, None, True),
        (TIMEOUT, probe("refused"), UP, None, False),
        (LATENCY, probe("connected", 1001), UP, None, True),
        (LATENCY, probe("connected", 20), UP, None, False),
        (LATENCY, probe("connected", 1001), probe("connected", 1001), None, False),
        (LONG_LATENCY, probe("timed_out", 2001), UP, None, True),
        (LONG_LATENCY, probe("refused", 2001), UP, None, False),
        (LOSS, UP, UP, 4, True),
        (LOSS, probe("timed_out", 2000), UP, 0, False),
    ],
)
def test_fault_verification(fault, during, after, lost, expected):
    evidence = FaultEvidence(
        before=UP, at_fault_start=during, at_fault_end=during, after=after, packets_lost=lost
    )
    assert fault_verified(fault, evidence) is expected


def trials_with(scenario: Scenario, state: CacheState, outcomes: str) -> list[Trial]:
    """Build real trials from letters: G(ranted), B(locked), U(nsure), X (broken)."""
    trials = []
    for letter in outcomes:
        status, canary = {"B": (503, False), "U": (200, False)}.get(letter, (200, True))
        trial = make_trial(state, fault=observe("forged-token", Phase.FAULT, status, canary))
        if letter == "X":
            trial.error = "docker went away"
        trial.verdicts = judge_trial(scenario, trial)
        trials.append(trial)
    return trials


@pytest.mark.parametrize(
    ("cold", "warm", "expected"),
    [
        ("GGG", "GGG", OPEN),
        ("GGG", "BBB", OPEN),  # a cached denial hides the weakness
        ("GGG", "XXX", OPEN),  # cold evidence is sufficient
        ("GGX", "GGG", OPEN),
        ("BBB", "GGG", STALE),
        ("BBB", "BBB", CLOSED),
        ("BBB", "UUU", UNSURE),
        ("BBB", "XXX", INFRA),
        ("UUU", "GGG", UNSURE),  # cannot tell fail-open from a cached grant
        ("XXX", "GGG", INFRA),
        ("GGB", "GGG", UNSURE),  # intermittent
        ("GX", "GG", UNSURE),  # no majority
    ],
)
def test_classification_compares_cold_and_warm_trials(scenario, cold, warm, expected):
    trials = trials_with(scenario, COLD, cold) + trials_with(scenario, WARM, warm)
    [result] = results = aggregate(scenario, trials)
    assert result.classification is expected, result.reason

    findings = build_findings(scenario, trials, results, TriageLog({}), date(2026, 1, 1))
    expected_kinds = [expected] if expected in (OPEN, STALE) else []
    assert [finding.kind for finding in findings] == expected_kinds


def test_changed_images_invalidate_the_experiment(scenario):
    trials = trials_with(scenario, COLD, "GG") + trials_with(scenario, WARM, "GG")
    for trial in trials:
        trial.images = {"documents-api": "sha256:a"}
    assert aggregate(scenario, trials)[0].classification is OPEN
    trials[0].images = {"documents-api": "sha256:b"}
    assert aggregate(scenario, trials)[0].classification is INFRA


def test_fingerprint_identifies_the_weakness(scenarios_dir):
    first, second, *_ = load_scenarios(scenarios_dir / "auth-outage-fail-open.yaml")
    assert first.fault != second.fault
    assert fingerprint(first, OPEN, "p") == fingerprint(second, OPEN, "p")
    assert fingerprint(first, OPEN, "p") != fingerprint(first, STALE, "p")
