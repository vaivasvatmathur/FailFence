"""Real experiments against real containers. These fail, rather than skip, without Docker."""

import secrets
from pathlib import Path

import pytest

from failfence.environment import TargetStack, build_images, docker, require_local_engine
from failfence.injector import FaultInjector
from failfence.models import Access, Classification, Experiment, Phase
from failfence.oracle import judge_access
from failfence.orchestrator import run_experiments
from failfence.scenario import load_scenario

pytestmark = pytest.mark.integration

TRIALS = 2


@pytest.fixture(scope="module")
def images(compose_file: Path) -> None:
    require_local_engine()
    build_images(compose_file)


@pytest.fixture(scope="module")
def experiments(images: None, compose_file: Path, scenarios_dir: Path) -> dict[str, Experiment]:
    names = ("auth-outage-fail-open", "auth-outage-fail-closed")
    scenarios = [load_scenario(scenarios_dir / f"{name}.yaml") for name in names]
    completed = run_experiments(scenarios, compose_file, trials=TRIALS, parallel=4)
    return {experiment.scenario.id: experiment for experiment in completed}


def fault_access(experiment: Experiment, spec_id: str) -> set[Access]:
    observations = [trial.observation(spec_id, Phase.FAULT) for trial in experiment.trials]
    return {judge_access(observation) for observation in observations if observation}


def test_vulnerable_configuration_is_confirmed(experiments):
    experiment = experiments["auth-outage-fail-open"]
    [result] = experiment.results
    assert result.classification is Classification.FAIL_OPEN, result.reason
    [finding] = experiment.findings
    assert (finding.reproduced, finding.trials) == (TRIALS, TRIALS)
    assert finding.failed_dependency == "auth-service"
    assert fault_access(experiment, "forged-token") == {Access.GRANTED}


def test_secure_configuration_is_not_reported(experiments):
    experiment = experiments["auth-outage-fail-closed"]
    [result] = experiment.results
    assert result.classification is Classification.FAIL_CLOSED, result.reason
    assert experiment.findings == []
    assert fault_access(experiment, "forged-token") == {Access.ERROR}


def test_trials_leave_nothing_behind(experiments):
    for experiment in experiments.values():
        leftovers = docker(
            "ps", "--all", "--quiet", "--filter", f"name=failfence-{experiment.experiment_id}"
        )
        networks = docker(
            "network", "ls", "--quiet", "--filter", f"name=failfence-{experiment.experiment_id}"
        )
        assert (leftovers, networks) == ("", "")


def test_fault_is_confined_and_reversible(images: None, compose_file: Path):
    stack = TargetStack(compose_file, f"failfence-test-{secrets.token_hex(4)}", {})
    try:
        stack.up()
        target, dependency = stack.container("documents-api"), stack.container("auth-service")
        with FaultInjector(stack, target, dependency, 9000) as injector:
            assert injector.dependency_reachable()
            assert injector.contact_packets() > 0  # the counters saw the probe

            injector.inject()
            assert not injector.dependency_reachable()
            # The dependency itself stays healthy: only the target's path to it is cut.
            docker(
                "exec", dependency["Id"], "python", "-c",
                "import urllib.request as u; u.urlopen('http://127.0.0.1:9000/healthz', timeout=3)",
            )

            injector.remove()
            assert injector.dependency_reachable()
    finally:
        stack.down()
