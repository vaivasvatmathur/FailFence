"""Real experiments against real containers. These fail, rather than skip, without Docker."""

import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest

from failfence.environment import TargetStack, prepare_images, docker, require_local_engine
from failfence.injector import FaultInjector
from failfence.models import Classification, FaultEvidence, ProbeOutcome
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
from failfence.triage import TriageLog

pytestmark = pytest.mark.integration

EXPECTED = {
    "auth-outage-fail-open": Classification.FAIL_OPEN,
    "auth-outage-fail-closed": Classification.FAIL_CLOSED,
    "policy-outage-fail-open": Classification.FAIL_OPEN,
    "policy-outage-fail-closed": Classification.FAIL_CLOSED,
    "redis-outage-fail-open": Classification.FAIL_OPEN,
    "redis-outage-fail-closed": Classification.FAIL_CLOSED,
    "revocation-outage-fail-open": Classification.FAIL_OPEN,
    "revocation-outage-fail-closed": Classification.FAIL_CLOSED,
    "auth-cache-stale-grant": Classification.STALE_GRANT,
    "auth-cache-evicted": Classification.FAIL_CLOSED,
    "auth-cache-masks-fail-open": Classification.FAIL_OPEN,
}


@pytest.fixture(scope="module")
def images(compose_file: Path) -> None:
    require_local_engine()
    prepare_images(compose_file)


@pytest.mark.parametrize("name", EXPECTED)
def test_scenario_is_classified_correctly(images: None, compose_file, scenarios_dir, name):
    """One warm and one cold trial, for each of the two deterministic outage faults."""
    scenarios = load_scenarios(scenarios_dir / f"{name}.yaml", {"reject", "timeout"})
    experiments = list(
        run_experiments(scenarios, compose_file, trials=1, parallel=4, triage=TriageLog({}))
    )
    assert len(experiments) == 2
    for experiment in experiments:
        [result] = experiment.results
        assert result.classification is EXPECTED[name], result.reason
        has_finding = EXPECTED[name] is not Classification.FAIL_CLOSED
        assert len(experiment.findings) == has_finding
        assert f"failfence-{experiment.experiment_id}" not in _docker_resources()


def _docker_resources() -> str:
    containers = docker("ps", "--all", "--format", "{{.Names}}")
    return containers + docker("network", "ls", "--format", "{{.Name}}")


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
