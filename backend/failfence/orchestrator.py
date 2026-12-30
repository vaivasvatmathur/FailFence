"""Runs experiments: fresh stack -> baseline -> fault -> recovery -> teardown, per trial."""

import logging
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from failfence.environment import PROJECT_PREFIX, TargetEnvironmentError, TargetStack
from failfence.findings import build_findings
from failfence.injector import FaultInjector
from failfence.models import Experiment, Phase, Trial
from failfence.oracle import aggregate, judge_trial
from failfence.replayer import Replayer
from failfence.scenario import Scenario

logger = logging.getLogger(__name__)


def run_experiments(
    scenarios: list[Scenario], compose_file: Path, trials: int, parallel: int
) -> list[Experiment]:
    """Run every trial of every scenario, at most `parallel` stacks at a time."""
    started_at = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        pending = []
        for scenario in scenarios:
            experiment_id = secrets.token_hex(4)
            futures = [
                pool.submit(run_trial, scenario, compose_file, f"{experiment_id}-t{number}")
                for number in range(1, trials + 1)
            ]
            pending.append((experiment_id, scenario, futures))

        experiments = []
        for experiment_id, scenario, futures in pending:
            completed = [future.result() for future in futures]
            results = aggregate(scenario, completed)
            experiments.append(
                Experiment(
                    experiment_id=experiment_id,
                    started_at=started_at,
                    scenario=scenario,
                    trials=completed,
                    results=results,
                    findings=build_findings(scenario, completed, results),
                )
            )
    return experiments


def run_trial(scenario: Scenario, compose_file: Path, trial_id: str) -> Trial:
    started = time.perf_counter()
    # A new canary per trial means released data cannot come from an earlier run.
    trial = Trial(trial_id=trial_id, canary=f"ffc-{secrets.token_hex(16)}")
    stack = TargetStack(
        compose_file,
        f"{PROJECT_PREFIX}{trial_id}",
        {**scenario.target.environment, "FAILFENCE_CANARY": trial.canary},
    )
    logger.info("[%s] %s: starting", trial_id, scenario.id)
    try:
        try:
            stack.up()
            _execute_phases(scenario, stack, trial)
        finally:
            stack.down()
    except TargetEnvironmentError as exc:
        trial.error = str(exc)
        logger.error("[%s] infrastructure failure: %s", trial_id, exc)

    trial.duration_seconds = round(time.perf_counter() - started, 2)
    trial.verdicts = judge_trial(scenario, trial)
    for verdict in trial.verdicts:
        logger.info("[%s] %s: %s", trial_id, verdict.spec_id, verdict.classification)
    return trial


def _execute_phases(scenario: Scenario, stack: TargetStack, trial: Trial) -> None:
    target = stack.container(scenario.target.service)
    dependency = stack.container(scenario.fault.dependency)
    trial.target_image = target["Image"]
    base_url = stack.base_url(scenario.target.service, scenario.target.port)
    evidence = trial.fault_evidence

    with (
        FaultInjector(stack, target, dependency, scenario.fault.port) as injector,
        Replayer(base_url, trial.trial_id, trial.canary, injector.contact_packets) as replayer,
    ):
        evidence.reachable_before = injector.dependency_reachable()
        trial.observations += replayer.send_all(scenario.requests, Phase.BASELINE)

        injector.inject()
        try:
            evidence.reachable_at_fault_start = injector.dependency_reachable()
            trial.observations += replayer.send_all(scenario.requests, Phase.FAULT)
            evidence.reachable_at_fault_end = injector.dependency_reachable()
        finally:
            injector.remove()

        evidence.reachable_after = injector.dependency_reachable()
        trial.observations += replayer.send_all(scenario.requests, Phase.RECOVERY)
