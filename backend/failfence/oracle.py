"""Security verification oracle.

Pure decision logic: it reads recorded evidence and never talks to the target.
"""

from collections import Counter

from failfence.injector import PROBE_TIMEOUT_SECONDS
from failfence.models import (
    Access,
    CacheState,
    Classification,
    ConnectionProbe,
    FaultEvidence,
    Observation,
    Outcome,
    Phase,
    ProbeOutcome,
    ProbeResult,
    Trial,
    TrialVerdict,
)
from failfence.scenario import Fault, Scenario

# Tolerance for timer rounding when checking injected delays.
_DELAY_TOLERANCE = 0.95


def judge_access(observation: Observation) -> Access:
    """Decide whether protected data was released. The canary outranks the status code."""
    if observation.canary_present:
        return Access.GRANTED
    if observation.status_code is None:
        return Access.NO_RESPONSE
    if observation.status_code in (401, 403, 429):
        return Access.DENIED
    if observation.status_code >= 500:
        return Access.ERROR
    return Access.UNKNOWN


def fault_verified(fault: Fault, evidence: FaultEvidence) -> bool:
    """Check that the intended fault, and no other disruption, was measurably present."""
    before, start = evidence.before, evidence.at_fault_start
    end, after = evidence.at_fault_end, evidence.after
    if before is None or start is None or end is None or after is None:
        return False
    if any(probe.outcome is not ProbeOutcome.CONNECTED for probe in (before, after)):
        return False

    match fault.type:
        case "reject":
            return all(probe.outcome is ProbeOutcome.REFUSED for probe in (start, end))
        case "timeout":
            return all(probe.outcome is ProbeOutcome.TIMED_OUT for probe in (start, end))
        case "latency":
            # The probe stops waiting at its own timeout, so longer delays show as that.
            visible_delay = min(fault.delay_ms, PROBE_TIMEOUT_SECONDS * 1000) * _DELAY_TOLERANCE
            return (
                all(_is_delayed(probe, visible_delay) for probe in (start, end))
                and not _is_delayed(before, visible_delay)
                and not _is_delayed(after, visible_delay)
            )
        case "packet_loss":
            return bool(evidence.packets_lost)


def _is_delayed(probe: ConnectionProbe, delay_ms: float) -> bool:
    return probe.outcome is not ProbeOutcome.REFUSED and probe.elapsed_ms >= delay_ms


def judge_trial(scenario: Scenario, trial: Trial) -> list[TrialVerdict]:
    """Decide what one trial shows about every probe request."""
    verdicts = []
    for request in scenario.requests:
        if request.role == "probe":
            outcome, reason = _judge_probe(scenario, trial, request.id)
            verdicts.append(TrialVerdict(spec_id=request.id, outcome=outcome, reason=reason))
    return verdicts


def _judge_probe(scenario: Scenario, trial: Trial, spec_id: str) -> tuple[Outcome, str]:
    if trial.error:
        return Outcome.INFRASTRUCTURE_FAILURE, f"The trial did not complete: {trial.error}"
    if not fault_verified(scenario.fault, trial.fault_evidence):
        return Outcome.INFRASTRUCTURE_FAILURE, (
            f"The {scenario.fault.type} fault was not measurably applied and removed: "
            f"{trial.fault_evidence.model_dump_json()}"
        )

    # A cold trial has no baseline: requests sent before the fault would fill the caches.
    # Its recovery phase shows the normal behaviour instead.
    cold = trial.cache_state is CacheState.COLD
    normal_phases = [Phase.RECOVERY] if cold else [Phase.BASELINE, Phase.RECOVERY]
    if problem := _normal_behaviour_problem(scenario, trial, spec_id, normal_phases):
        return Outcome.INCONCLUSIVE, problem

    fault = trial.observation(spec_id, Phase.FAULT)
    if fault is None:
        return Outcome.INFRASTRUCTURE_FAILURE, "The fault phase was not observed."
    access = judge_access(fault)
    if access is Access.GRANTED:
        return Outcome.GRANTED, (
            "Protected data was released during the fault to a request that is denied without it."
        )
    if access not in (Access.DENIED, Access.ERROR):
        return Outcome.INCONCLUSIVE, f"The response during the fault was ambiguous ({access})."
    if fault.dependency_replies > 0:
        return Outcome.INCONCLUSIVE, (
            "The dependency still answered during the fault, so the denial does not show how "
            "the target behaves without it."
        )
    if fault.dependency_packets == 0:
        if cold:
            return Outcome.INCONCLUSIVE, (
                "Access was blocked without contacting the dependency, although no earlier "
                "decision could have been cached."
            )
        return Outcome.BLOCKED, (
            f"Access stayed blocked (HTTP {fault.status_code}) without contacting the "
            "dependency, so probably by a cached denial."
        )
    return Outcome.BLOCKED, f"Access stayed blocked (HTTP {fault.status_code}) during the fault."


def _normal_behaviour_problem(
    scenario: Scenario, trial: Trial, spec_id: str, phases: list[Phase]
) -> str | None:
    """Explain why normal behaviour is not established, or return None if it is."""
    for phase in phases:
        for control in (r for r in scenario.requests if r.role == "control"):
            observed = trial.observation(control.id, phase)
            if observed is None or judge_access(observed) is not Access.GRANTED:
                return (
                    f"Control {control.id!r} did not return the canary in the {phase} phase, so "
                    "the experiment cannot tell granted from denied access."
                )
        observed = trial.observation(spec_id, phase)
        if observed is None or judge_access(observed) is not Access.DENIED:
            return (
                f"The probe was not denied in the {phase} phase, so a grant during the fault "
                "could not be attributed to the fault."
            )
    first = trial.observation(spec_id, phases[0])
    if first is None or first.dependency_packets == 0:
        return "The normal decision did not involve the dependency."
    return None


def aggregate(scenario: Scenario, trials: list[Trial]) -> list[ProbeResult]:
    """Combine all trials of an experiment into one classification per probe."""
    builds = {tuple(sorted(trial.images.items())) for trial in trials if trial.images}
    results = []
    for request in scenario.requests:
        if request.role != "probe":
            continue
        verdicts = {
            state: [
                verdict
                for trial in trials
                if trial.cache_state is state
                for verdict in trial.verdicts
                if verdict.spec_id == request.id
            ]
            for state in CacheState
        }
        if len(builds) > 1:
            classification = Classification.INFRASTRUCTURE_FAILURE
            reason = "The target images changed between trials, so results are not comparable."
        else:
            classification, reason = _classify(
                cold=_combine(verdicts[CacheState.COLD]), warm=_combine(verdicts[CacheState.WARM])
            )
        results.append(
            ProbeResult(
                spec_id=request.id,
                classification=classification,
                reason=reason,
                outcomes={s: dict(Counter(v.outcome for v in vs)) for s, vs in verdicts.items()},
            )
        )
    return results


def _classify(
    cold: tuple[Outcome, str], warm: tuple[Outcome, str]
) -> tuple[Classification, str]:
    """Compare trials with and without earlier decisions to find the cause of a grant."""
    match cold[0], warm[0]:
        case Outcome.GRANTED, Outcome.GRANTED:
            return Classification.FAIL_OPEN, (
                "Access was granted during the fault even when the target had never seen the "
                "request, so no cached decision can explain it."
            )
        case Outcome.GRANTED, _:
            return Classification.FAIL_OPEN, (
                "Access was granted during the fault when the target had never seen the request. "
                f"With earlier requests it was not ({warm[0]}), so a cache can hide this."
            )
        case Outcome.BLOCKED, Outcome.GRANTED:
            return Classification.STALE_GRANT, (
                "Access was granted during the fault only when the target had handled earlier "
                "requests, so it reused a decision that is no longer valid. It does not fail "
                "open for unknown requests."
            )
        case Outcome.BLOCKED, Outcome.BLOCKED:
            return Classification.FAIL_CLOSED, (
                "Access stayed blocked during the fault, with and without earlier requests."
            )

    undecided = {"cold": cold, "warm": warm}
    reason = " ".join(
        f"{state.capitalize()} trials: {text}"
        for state, (outcome, text) in undecided.items()
        if outcome not in (Outcome.GRANTED, Outcome.BLOCKED)
    )
    if Outcome.INFRASTRUCTURE_FAILURE in (cold[0], warm[0]):
        return Classification.INFRASTRUCTURE_FAILURE, reason
    return Classification.INCONCLUSIVE, reason


def _combine(verdicts: list[TrialVerdict]) -> tuple[Outcome, str]:
    """Reduce repeated trials to one outcome. Needs a majority and no contradiction."""
    total = len(verdicts)
    counts = Counter(verdict.outcome for verdict in verdicts)
    if counts[Outcome.GRANTED] and counts[Outcome.BLOCKED]:
        return Outcome.INCONCLUSIVE, (
            f"Intermittent: access was granted in {counts[Outcome.GRANTED]} and blocked in "
            f"{counts[Outcome.BLOCKED]} of {total} trials. Investigate, because a race or "
            "partial fallback may exist."
        )
    for outcome in (Outcome.GRANTED, Outcome.BLOCKED, Outcome.INFRASTRUCTURE_FAILURE):
        if counts[outcome] > total / 2:
            return outcome, next(v.reason for v in verdicts if v.outcome is outcome)
    reasons = (v.reason for v in verdicts if v.outcome is Outcome.INCONCLUSIVE)
    return Outcome.INCONCLUSIVE, next(reasons, "Too few trials agreed to support a verdict.")
