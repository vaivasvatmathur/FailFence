"""Runs experiments. Every trial gets a fresh stack.

Warm trial: warmup -> setup -> baseline -> fault -> recovery.
Cold trial:            setup ->             fault -> recovery.

A cold target has never seen the probe when the fault starts, so whatever it grants
then cannot come from a cached decision.
"""

import logging
import secrets
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any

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
from failfence.paths import short_path
from failfence.replayer import Replayer
from failfence.scenario import Scenario, repeated
from failfence.triage import TriageLog

logger = logging.getLogger(__name__)

# Each stack uses two networks, and Docker's default address pools hold about 30, which other
# projects on the machine need too.
MAX_PARALLEL = 10


class RunCancelled(Exception):
    """The run was stopped on request before it finished."""


@dataclass
class RunMonitor:
    """Lets a caller follow a run and stop it. Trials that already started still clean up."""

    on_trial: Callable[[Trial], None] = lambda trial: None
    cancelled: threading.Event = field(default_factory=threading.Event)


def run_experiments(
    scenarios: list[Scenario],
    compose_file: Path,
    trials: int,
    parallel: int,
    triage: TriageLog,
    monitor: RunMonitor | None = None,
) -> Iterator[Experiment]:
    """Run `trials` warm and `trials` cold trials per scenario, yielding finished experiments."""
    monitor = monitor or RunMonitor()
    docker_version = require_local_engine()

    def monitored_trial(*arguments: Any) -> Trial:
        if monitor.cancelled.is_set():
            raise RunCancelled
        trial = run_trial(*arguments)
        monitor.on_trial(trial)
        return trial

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        pending = []
        for scenario in scenarios:
            experiment_id = secrets.token_hex(4)
            futures = [
                pool.submit(monitored_trial, scenario, compose_file, experiment_id, state, number)
                for state in CacheState
                for number in range(1, trials + 1)
            ]
            pending.append((experiment_id, scenario, futures))

        for experiment_id, scenario, futures in pending:
            completed = [future.result() for future in futures]
            results = aggregate(scenario, completed)
            yield Experiment(
                experiment_id=experiment_id,
                started_at=min(trial.started_at for trial in completed),
                tool_version=version("failfence"),
                docker_version=docker_version,
                scenario=scenario,
                trials=completed,
                results=results,
                compose_file=short_path(compose_file).as_posix(),
                findings=build_findings(scenario, completed, results, triage, date.today()),
            )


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
        trial_id=trial_id,
        cache_state=cache_state,
        started_at=datetime.now(UTC),
        canary=f"ffc-{secrets.token_hex(16)}",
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
    caller = stack.container(scenario.caller)
    dependency = stack.container(scenario.dependency.service)
    trial.images = stack.images()
    base_url = stack.base_url(scenario.target.service, scenario.target.port)
    evidence = trial.fault_evidence
    warm = trial.cache_state is CacheState.WARM

    with (
        FaultInjector(stack, caller, dependency, scenario.dependency.port) as injector,
        Replayer(
            base_url,
            scenario.target.response_timeout_seconds,
            trial.trial_id,
            trial.canary,
            injector,
        ) as replayer,
    ):
        if warm:
            trial.observations += replayer.send_all(repeated(scenario.warmup), Phase.WARMUP)
        trial.observations += replayer.send_all(repeated(scenario.setup), Phase.SETUP)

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
