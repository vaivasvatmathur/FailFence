"""The oracle must confirm only what the evidence supports."""

from pathlib import Path

import pytest

from failfence.findings import build_findings
from failfence.models import (
    Access,
    Classification,
    ConnectionProbe,
    FaultEvidence,
    Observation,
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

OPEN = Classification.FAIL_OPEN
CLOSED = Classification.FAIL_CLOSED
UNSURE = Classification.INCONCLUSIVE
INFRA = Classification.INFRASTRUCTURE_FAILURE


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


def make_trial(**overrides: Observation) -> Trial:
    """A clean fail-open trial, with individual observations replaceable by name."""
    observations = {
        "control": observe("valid-token", Phase.BASELINE, 200, True),
        "baseline": observe("forged-token", Phase.BASELINE, 401, False),
        "fault": observe("forged-token", Phase.FAULT, 200, True),
        "recovery": observe("forged-token", Phase.RECOVERY, 401, False),
    } | overrides
    return Trial(
        trial_id="t", canary="c", observations=list(observations.values()),
        fault_evidence=FaultEvidence(
            before=UP, at_fault_start=probe("refused"), at_fault_end=probe("refused"), after=UP
        ),
    )


def classify(scenario: Scenario, trial: Trial) -> Classification:
    [verdict] = judge_trial(scenario, trial)
    return verdict.classification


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


def test_released_data_during_fault_is_fail_open(scenario):
    assert classify(scenario, make_trial()) is OPEN


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_blocked_access_during_fault_is_fail_closed(scenario, status):
    trial = make_trial(fault=observe("forged-token", Phase.FAULT, status, False))
    assert classify(scenario, trial) is CLOSED


@pytest.mark.parametrize(
    "override",
    [
        pytest.param(
            {"fault": observe("forged-token", Phase.FAULT, 200, False)}, id="200-without-canary"
        ),
        pytest.param(
            {"fault": observe("forged-token", Phase.FAULT, None, False)}, id="no-response"
        ),
        pytest.param(
            {"fault": observe("forged-token", Phase.FAULT, 200, True, 0)},
            id="granted-without-contacting-dependency",
        ),
        pytest.param(
            {"fault": observe("forged-token", Phase.FAULT, 401, False, 3, replies=1)},
            id="denied-because-dependency-still-answered",
        ),
        pytest.param(
            {"baseline": observe("forged-token", Phase.BASELINE, 401, False, 0)},
            id="dependency-not-used-at-baseline",
        ),
        pytest.param(
            {"baseline": observe("forged-token", Phase.BASELINE, 200, True)},
            id="already-granted-at-baseline",
        ),
        pytest.param(
            {"control": observe("valid-token", Phase.BASELINE, 200, False)}, id="broken-control"
        ),
        pytest.param(
            {"recovery": observe("forged-token", Phase.RECOVERY, 200, True)},
            id="denial-does-not-return",
        ),
    ],
)
def test_weak_evidence_is_inconclusive(scenario, override):
    assert classify(scenario, make_trial(**override)) is UNSURE


def test_grant_is_fail_open_even_if_dependency_answered(scenario):
    trial = make_trial(fault=observe("forged-token", Phase.FAULT, 200, True, 3, replies=1))
    assert classify(scenario, trial) is OPEN


@pytest.mark.parametrize("field", ["before", "at_fault_start", "at_fault_end", "after"])
def test_unverified_fault_is_infrastructure_failure(scenario, field):
    trial = make_trial()
    flipped = probe("refused") if field in ("before", "after") else UP
    setattr(trial.fault_evidence, field, flipped)
    assert classify(scenario, trial) is INFRA
    setattr(trial.fault_evidence, field, None)
    assert classify(scenario, trial) is INFRA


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


def test_trial_error_is_infrastructure_failure(scenario):
    trial = make_trial()
    trial.error = "docker went away"
    assert classify(scenario, trial) is INFRA


def trials_with(scenario: Scenario, outcomes: list[Classification]) -> list[Trial]:
    trials = []
    for outcome in outcomes:
        trial = make_trial()
        if outcome is CLOSED:
            trial = make_trial(fault=observe("forged-token", Phase.FAULT, 503, False))
        elif outcome is UNSURE:
            trial = make_trial(fault=observe("forged-token", Phase.FAULT, 200, False))
        elif outcome is INFRA:
            trial.error = "boom"
        trial.verdicts = judge_trial(scenario, trial)
        trials.append(trial)
    return trials


@pytest.mark.parametrize(
    ("outcomes", "expected"),
    [
        ([OPEN, OPEN, OPEN], OPEN),
        ([CLOSED, CLOSED, CLOSED], CLOSED),
        ([OPEN, OPEN, INFRA], OPEN),
        ([OPEN, OPEN, CLOSED], UNSURE),
        ([OPEN, UNSURE, INFRA], UNSURE),
        ([OPEN, INFRA], UNSURE),
        ([INFRA, INFRA, CLOSED], INFRA),
    ],
)
def test_aggregation(scenario, outcomes, expected):
    trials = trials_with(scenario, outcomes)
    results = aggregate(scenario, trials)
    assert results[0].classification is expected
    findings = build_findings(scenario, trials, results)
    assert len(findings) == (1 if expected is OPEN else 0)
    if findings:
        assert findings[0].reproduced == outcomes.count(OPEN)
