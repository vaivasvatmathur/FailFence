"""Real experiments against real containers. These fail, rather than skip, without Docker."""

import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest

from failfence.environment import TargetStack, build_images, docker, require_local_engine
from failfence.injector import FaultInjector
from failfence.models import Classification, Experiment, FaultEvidence, ProbeOutcome
from failfence.oracle import fault_verified
from failfence.orchestrator import run_experiments
from failfence.scenario import (
    Fault,
    LatencyFault,
    PacketLossFault,
    RejectFault,
    TimeoutFault,
    load_scenarios,
)

pytestmark = pytest.mark.integration

DEPENDENCIES = ("auth", "policy", "redis")


@pytest.fixture(scope="module")
def images(compose_file: Path) -> None:
    require_local_engine()
    build_images(compose_file)


@pytest.fixture(scope="module")
def experiments(images: None, compose_file: Path, scenarios_dir: Path) -> dict[str, Experiment]:
    """Every dependency and configuration, under the two deterministic outage faults."""
    scenarios = [
        scenario
        for path in sorted(scenarios_dir.glob("*.yaml"))
        for scenario in load_scenarios(path, {"reject", "timeout"})
    ]
    completed = run_experiments(scenarios, compose_file, trials=1, parallel=4)
    return {experiment.scenario.id: experiment for experiment in completed}


@pytest.mark.parametrize("fault", ["reject", "timeout"])
@pytest.mark.parametrize("dependency", DEPENDENCIES)
def test_vulnerable_configuration_is_confirmed(experiments, dependency, fault):
    experiment = experiments[f"{dependency}-outage-fail-open-{fault}"]
    [result] = experiment.results
    assert result.classification is Classification.FAIL_OPEN, result.reason
    assert len(experiment.findings) == 1


@pytest.mark.parametrize("fault", ["reject", "timeout"])
@pytest.mark.parametrize("dependency", DEPENDENCIES)
def test_secure_configuration_is_not_reported(experiments, dependency, fault):
    experiment = experiments[f"{dependency}-outage-fail-closed-{fault}"]
    [result] = experiment.results
    assert result.classification is Classification.FAIL_CLOSED, result.reason
    assert experiment.findings == []


def test_trials_leave_nothing_behind(experiments):
    containers = docker("ps", "--all", "--format", "{{.Names}}")
    networks = docker("network", "ls", "--format", "{{.Name}}")
    for experiment in experiments.values():
        assert f"failfence-{experiment.experiment_id}" not in containers + networks


@pytest.fixture(scope="module")
def stack(images: None, compose_file: Path) -> Iterator[TargetStack]:
    stack = TargetStack(compose_file, f"failfence-test-{secrets.token_hex(4)}", {})
    try:
        stack.up()
        yield stack
    finally:
        stack.down()


@pytest.fixture(scope="module")
def injector(stack: TargetStack) -> Iterator[FaultInjector]:
    target, dependency = stack.container("documents-api"), stack.container("auth-service")
    with FaultInjector(stack, target, dependency, 9000) as injector:
        yield injector


@pytest.mark.parametrize(
    "fault",
    [
        RejectFault(type="reject"),
        TimeoutFault(type="timeout"),
        LatencyFault(type="latency", delay_ms=500),
        PacketLossFault(type="packet_loss", loss_percent=90, seed=1),
    ],
    ids=lambda fault: fault.type,
)
def test_fault_is_repeatable_confined_and_reversible(
    stack: TargetStack, injector: FaultInjector, fault: Fault
):
    for _ in range(2):
        evidence = FaultEvidence(before=injector.probe())
        injector.inject(fault)
        try:
            evidence.at_fault_start = injector.probe()
            # The target still reaches its other dependencies at normal speed.
            _assert_policy_service_unaffected(stack)
            evidence.at_fault_end = injector.probe()
            if fault.type == "packet_loss":
                evidence.packets_lost = injector.packets_lost()
        finally:
            injector.remove()
        evidence.after = injector.probe()

        assert fault_verified(fault, evidence), evidence
        assert injector.active_faults() == ""


def _assert_policy_service_unaffected(stack: TargetStack) -> None:
    code = (
        "import time,urllib.request as u; s=time.monotonic(); "
        "u.urlopen('http://policy-service:9100/healthz', timeout=3); print(time.monotonic()-s)"
    )
    elapsed = docker("exec", stack.container("documents-api")["Id"], "python", "-c", code)
    assert float(elapsed) < 0.4


def test_latency_queue_can_be_emptied_while_active(injector: FaultInjector):
    injector.inject(LatencyFault(type="latency", delay_ms=3000))
    try:
        injector.discard_delayed_packets()
        assert injector.probe().outcome is ProbeOutcome.TIMED_OUT
    finally:
        injector.remove()
    assert injector.probe().outcome is ProbeOutcome.CONNECTED
