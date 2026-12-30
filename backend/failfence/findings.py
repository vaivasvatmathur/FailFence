"""Turns confirmed security behaviour into findings."""

import hashlib
from datetime import date

from failfence.models import (
    CacheState,
    Classification,
    Finding,
    Outcome,
    Phase,
    ProbeResult,
    Trial,
)
from failfence.oracle import judge_access
from failfence.scenario import Scenario, describe_fault
from failfence.triage import TriageLog, triage_status

_TITLES = {
    Classification.FAIL_OPEN: "{service} grants access when {dependency} fails",
    Classification.STALE_GRANT: "{service} reuses outdated approvals when {dependency} fails",
}


def build_findings(
    scenario: Scenario,
    trials: list[Trial],
    results: list[ProbeResult],
    triage: TriageLog,
    today: date,
) -> list[Finding]:
    return [
        _build(scenario, trials, result, triage, today)
        for result in results
        if result.classification in _TITLES
    ]


def fingerprint(scenario: Scenario, kind: Classification, probe: str) -> str:
    """Identify a weakness across runs and faults.

    The kind is included, so accepting a stale grant never covers a later fail-open.
    """
    identity = (
        scenario.source_id, scenario.caller, scenario.dependency.service, kind, probe
    )
    return hashlib.sha256("|".join(identity).encode()).hexdigest()[:12]


def _build(
    scenario: Scenario,
    trials: list[Trial],
    result: ProbeResult,
    triage: TriageLog,
    today: date,
) -> Finding:
    kind = result.classification
    # A cold trial proves a fail-open. Only warm trials can show a stale grant.
    evidence_state = CacheState.COLD if kind is Classification.FAIL_OPEN else CacheState.WARM
    evidence = next(
        trial
        for trial in trials
        if trial.cache_state is evidence_state
        for verdict in trial.verdicts
        if verdict.spec_id == result.spec_id and verdict.outcome is Outcome.GRANTED
    )
    service, dependency = scenario.target.service, scenario.dependency.service
    title = _TITLES[kind].format(service=service, dependency=dependency)
    if scenario.caller != service:
        title += f" for {scenario.caller}"
    identifier = fingerprint(scenario, kind, result.spec_id)
    status, note = triage_status(kind, scenario.policy, triage.root.get(identifier), today)
    return Finding(
        fingerprint=identifier,
        kind=kind,
        title=title,
        severity=scenario.policy.severity,
        triage=status,
        triage_note=note,
        affected_service=scenario.caller,
        failed_dependency=dependency,
        fault=(
            f"{describe_fault(scenario.fault)} on "
            f"{scenario.caller} -> {dependency}:{scenario.dependency.port}"
        ),
        probe=result.spec_id,
        behaviour={
            phase: text
            for phase in (Phase.BASELINE, Phase.FAULT, Phase.RECOVERY)
            if (text := _describe(evidence, result.spec_id, phase))
        },
        policy_rationale=scenario.policy.rationale,
        reproduced={
            state: f"granted in {outcomes.get(Outcome.GRANTED, 0)} of {sum(outcomes.values())}"
            for state, outcomes in result.outcomes.items()
        },
        evidence_trial=evidence.trial_id,
        remediation=scenario.remediation.strip(),
    )


def _describe(trial: Trial, spec_id: str, phase: Phase) -> str | None:
    observation = trial.observation(spec_id, phase)
    if observation is None:
        return None
    canary = "present" if observation.canary_present else "absent"
    return (
        f"HTTP {observation.status_code}, access {judge_access(observation)}, canary {canary}, "
        f"{observation.dependency_packets} packets sent to dependency, "
        f"{observation.dependency_replies} replies"
    )
