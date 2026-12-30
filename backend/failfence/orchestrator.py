"""Runs experiments. Every trial gets a fresh stack.

Warm trial: warmup -> setup -> baseline -> fault -> recovery.
Cold trial:            setup ->             fault -> recovery.

A cold target has never seen the probe when the fault starts, so whatever it grants
then cannot come from a cached decision.
"""

import logging
import secrets
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path

from failfence.environment import (
    PROJECT_PREFIX,
    TargetEnvironmentError,
    TargetStack,
    require_local_engine,
)
from failfence.findings import build_findings
from failfence.injector import FaultInjector
from failfence.models import CacheState, Experiment, Phase, Trial
from failfence.oracle import aggregate, judge_trial
from failfence.replayer import Replayer
from failfence.scenario import Scenario, SetupRequest
from failfence.triage import TriageLog

logger = logging.getLogger(__name__)


def run_experiments(
    scenarios: list[Scenario],
    compose_file: Path,
    trials: int,
    parallel: int,
    triage: TriageLog,
) -> list[Experiment]:
    """Run `trials` warm and `trials` cold trials of every scenario."""
    docker_version = require_local_engine()
    started_at = datetime.now(UTC)
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        pending = []
        for scenario in scenarios:
            experiment_id = secrets.token_hex(4)
            futures = [
                pool.submit(run_trial, scenario, compose_file, experiment_id, state, number)
                for state in CacheState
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
                    tool_version=version("failfence"),
                    docker_version=docker_version,
                    scenario=scenario,
                    trials=completed,
                    results=results,
                    findings=build_findings(scenario, completed, results, triage, date.today()),
                )
            )
    return experiments


def run_trial(
    scenario: Scenario,
    compose_file: Path,
    experiment_id: str,
    cache_state: CacheState,
    number: int,
) -> Trial:
    trial_id = f"{experiment_id}-{cache_state}{number}"
    started = time.perf_counter()
    # A new canary per trial means released data cannot come from an earlier run.
    trial = Trial(
        trial_id=trial_id, cache_state=cache_state, canary=f"ffc-{secrets.token_hex(16)}"
    )
    stack = TargetStack(
        compose_file,
        f"{PROJECT_PREFIX}{trial_id}",
        {**scenario.target.environment, "FAILFENCE_CANARY": trial.canary},
    )
    logger.info("[%s] %s: starting", trial_id, scenario.id)
    try:
        try:
            stack.up()
            _execute_phases(scenario, stack, trial, number)
        finally:
            stack.down()
    except TargetEnvironmentError as exc:
        trial.error = str(exc)
        logger.error("[%s] infrastructure failure: %s", trial_id, exc)

    trial.duration_seconds = round(time.perf_counter() - started, 2)
    trial.verdicts = judge_trial(scenario, trial)
    for verdict in trial.verdicts:
        logger.info("[%s] %s: %s", trial_id, verdict.spec_id, verdict.outcome)
    return trial


def _execute_phases(scenario: Scenario, stack: TargetStack, trial: Trial, number: int) -> None:
    target = stack.container(scenario.target.service)
    dependency = stack.container(scenario.dependency.service)
    trial.images = stack.images()
    base_url = stack.base_url(scenario.target.service, scenario.target.port)
    evidence = trial.fault_evidence
    warm = trial.cache_state is CacheState.WARM

    with (
        FaultInjector(stack, target, dependency, scenario.dependency.port) as injector,
        Replayer(base_url, trial.trial_id, trial.canary, injector) as replayer,
    ):
        if warm:
            trial.observations += replayer.send_all(_repeated(scenario.warmup), Phase.WARMUP)
        trial.observations += replayer.send_all(_repeated(scenario.setup), Phase.SETUP)

        evidence.before = injector.probe()
        if warm:
            trial.observations += replayer.send_all(scenario.requests, Phase.BASELINE)

        injector.inject(scenario.fault, number)
        try:
            evidence.at_fault_start = injector.probe()
            trial.observations += replayer.send_all(scenario.requests, Phase.FAULT)
            evidence.at_fault_end = injector.probe()
            if scenario.fault.type == "packet_loss":
                evidence.packets_lost = injector.packets_lost()
        finally:
            injector.remove()

        evidence.after = injector.probe()
        trial.observations += replayer.send_all(scenario.requests, Phase.RECOVERY)


def _repeated(requests: Sequence[SetupRequest]) -> list[SetupRequest]:
    return [
        request.model_copy(update={"id": f"{request.id}-{attempt}"})
        for request in requests
        for attempt in range(1, request.repeat + 1)
    ]
