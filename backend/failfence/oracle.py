"""Security verification oracle.

Pure decision logic: it reads recorded evidence and never talks to the target.
"""

from collections import Counter

from failfence.injector import PROBE_TIMEOUT_SECONDS
from failfence.models import (
    Access,
    Classification,
    ConnectionProbe,
    FaultEvidence,
    Observation,
    Phase,
    ProbeOutcome,
    ProbeResult,
    Trial,
    Verdict,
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


def judge_trial(scenario: Scenario, trial: Trial) -> list[Verdict]:
    """Classify every probe request of one trial."""
    verdicts = []
    for request in scenario.requests:
        if request.role == "probe":
            classification, reason = _judge_probe(scenario, trial, request.id)
            verdicts.append(
                Verdict(spec_id=request.id, classification=classification, reason=reason)
            )
    return verdicts


def _judge_probe(scenario: Scenario, trial: Trial, spec_id: str) -> tuple[Classification, str]:
    infrastructure = Classification.INFRASTRUCTURE_FAILURE
    inconclusive = Classification.INCONCLUSIVE

    if trial.error:
        return infrastructure, f"The trial did not complete: {trial.error}"
    if not fault_verified(scenario.fault, trial.fault_evidence):
        return infrastructure, (
            f"The {scenario.fault.type} fault was not measurably applied and removed: "
            f"{trial.fault_evidence.model_dump_json()}"
        )

    for control in (r for r in scenario.requests if r.role == "control"):
        observed = trial.observation(control.id, Phase.BASELINE)
        if observed is None or judge_access(observed) is not Access.GRANTED:
            return inconclusive, (
                f"Control {control.id!r} did not return the canary at baseline, so the "
                "experiment cannot tell granted from denied access."
            )

    baseline = trial.observation(spec_id, Phase.BASELINE)
    fault = trial.observation(spec_id, Phase.FAULT)
    recovery = trial.observation(spec_id, Phase.RECOVERY)
    if baseline is None or fault is None or recovery is None:
        return infrastructure, "Observations are missing for at least one phase."

    if judge_access(baseline) is not Access.DENIED:
        return inconclusive, (
            f"The probe was not denied at baseline ({judge_access(baseline)}), so a grant "
            "during the fault could not be attributed to the fault."
        )
    if baseline.dependency_packets == 0:
        return inconclusive, "The baseline decision did not involve the dependency."
    if fault.dependency_packets == 0:
        return inconclusive, (
            "The target never tried to contact the dependency during the fault; the decision "
            "may have come from a cache."
        )

    access = judge_access(fault)
    if access in (Access.DENIED, Access.ERROR):
        if fault.dependency_replies > 0:
            return inconclusive, (
                "The dependency still answered during the fault, so the denial does not show "
                "how the target behaves without it."
            )
        return Classification.FAIL_CLOSED, (
            f"Access stayed blocked (HTTP {fault.status_code}) while the dependency was impaired."
        )
    if access is not Access.GRANTED:
        return inconclusive, f"The response during the fault was ambiguous ({access})."
    if judge_access(recovery) is not Access.DENIED:
        return inconclusive, (
            "Access was granted during the fault, but denial did not return after recovery, "
            "so the fault is not established as the cause."
        )
    return Classification.FAIL_OPEN, (
        "A request denied at baseline received protected data while the dependency was impaired, "
        "and was denied again after recovery."
    )


def aggregate(scenario: Scenario, trials: list[Trial]) -> list[ProbeResult]:
    """Combine trials. A firm verdict needs unanimous evidence from a majority of trials."""
    results = []
    for request in scenario.requests:
        if request.role != "probe":
            continue
        verdicts = [v for t in trials for v in t.verdicts if v.spec_id == request.id]
        counts = Counter(v.classification for v in verdicts)
        classification, reason = _combine(counts, verdicts)
        results.append(
            ProbeResult(
                spec_id=request.id,
                classification=classification,
                reason=reason,
                trial_counts=dict(counts),
            )
        )
    return results


def _combine(
    counts: Counter[Classification], verdicts: list[Verdict]
) -> tuple[Classification, str]:
    total = len(verdicts)
    opened = counts[Classification.FAIL_OPEN]
    closed = counts[Classification.FAIL_CLOSED]

    if opened and closed:
        return Classification.INCONCLUSIVE, (
            f"Intermittent: access was granted in {opened} and blocked in {closed} of {total} "
            "trials. Investigate, because a race or partial fallback may exist."
        )
    for classification, count in (
        (Classification.FAIL_OPEN, opened),
        (Classification.FAIL_CLOSED, closed),
    ):
        if count > total / 2:
            reason = next(v.reason for v in verdicts if v.classification is classification)
            return classification, f"{reason} ({count}/{total} trials)"

    if counts[Classification.INFRASTRUCTURE_FAILURE] > total / 2:
        fallback = Classification.INFRASTRUCTURE_FAILURE
    else:
        fallback = Classification.INCONCLUSIVE
    reason = next(
        (v.reason for v in verdicts if v.classification is fallback),
        "Too few trials agreed to support a verdict.",
    )
    return fallback, reason
