"""Turns confirmed fail-open results into findings."""

import hashlib

from failfence.models import Classification, Finding, Phase, ProbeResult, Trial
from failfence.oracle import judge_access
from failfence.scenario import Scenario, describe_fault


def build_findings(
    scenario: Scenario, trials: list[Trial], results: list[ProbeResult]
) -> list[Finding]:
    return [
        _build(scenario, trials, result)
        for result in results
        if result.classification is Classification.FAIL_OPEN
    ]


def _build(scenario: Scenario, trials: list[Trial], result: ProbeResult) -> Finding:
    evidence = next(
        trial
        for trial in trials
        for verdict in trial.verdicts
        if verdict.spec_id == result.spec_id
        and verdict.classification is Classification.FAIL_OPEN
    )
    service, dependency = scenario.target.service, scenario.dependency.service
    # Stable across runs, so the same weakness can be tracked over time.
    identity = "|".join((scenario.id, service, dependency, scenario.fault.type, result.spec_id))
    return Finding(
        fingerprint=hashlib.sha256(identity.encode()).hexdigest()[:12],
        title=f"{service} grants access when {dependency} fails ({scenario.fault.type})",
        severity=scenario.policy.severity,
        affected_service=service,
        failed_dependency=dependency,
        fault=(
            f"{describe_fault(scenario.fault)} on "
            f"{service} -> {dependency}:{scenario.dependency.port}"
        ),
        probe=result.spec_id,
        baseline_behaviour=_describe(evidence, result.spec_id, Phase.BASELINE),
        fault_behaviour=_describe(evidence, result.spec_id, Phase.FAULT),
        recovery_behaviour=_describe(evidence, result.spec_id, Phase.RECOVERY),
        policy_rationale=scenario.policy.rationale,
        reproduced=result.trial_counts[Classification.FAIL_OPEN],
        trials=len(trials),
        evidence_trial=evidence.trial_id,
        remediation=scenario.remediation.strip(),
    )


def _describe(trial: Trial, spec_id: str, phase: Phase) -> str:
    observation = trial.observation(spec_id, phase)
    if observation is None:
        return "not observed"
    canary = "present" if observation.canary_present else "absent"
    return (
        f"HTTP {observation.status_code}, access {judge_access(observation)}, canary {canary}, "
        f"{observation.dependency_packets} packets sent to dependency, "
        f"{observation.dependency_replies} replies"
    )
