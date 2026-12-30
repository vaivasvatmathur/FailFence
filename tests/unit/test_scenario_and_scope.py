"""Scenario validation and the guards that keep faults inside the test environment."""

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from failfence import environment
from failfence.environment import (
    TargetEnvironmentError,
    TargetStack,
    assert_in_scope,
    require_local_engine,
    shared_network_address,
)
from failfence.injector import parse_contact_packets
from failfence.scenario import Scenario, load_scenario


@pytest.fixture
def raw(scenarios_dir: Path) -> dict:
    return yaml.safe_load((scenarios_dir / "auth-outage-fail-open.yaml").read_text("utf-8"))


def test_all_shipped_scenarios_load(scenarios_dir):
    paths = list(scenarios_dir.glob("*.yaml"))
    assert len(paths) >= 2
    for path in paths:
        assert load_scenario(path).id == path.stem


def test_scenario_requires_a_control(raw):
    raw["requests"] = [r for r in raw["requests"] if r["role"] == "probe"]
    with pytest.raises(ValidationError, match="at least one control"):
        Scenario.model_validate(raw)


def test_scenario_rejects_unknown_fault(raw):
    raw["fault"]["type"] = "meteor"
    with pytest.raises(ValidationError):
        Scenario.model_validate(raw)


def container(project: str, label: str | None, networks: dict[str, str]) -> dict:
    labels = {"com.docker.compose.project": project}
    if label:
        labels["com.failfence.target"] = label
    return {
        "Id": "abc123",
        "Config": {"Labels": labels},
        "NetworkSettings": {"Networks": {k: {"IPAddress": v} for k, v in networks.items()}},
    }


def test_scope_guard():
    assert_in_scope(container("failfence-a", "true", {}), "failfence-a")
    for outsider in (container("failfence-a", None, {}), container("other", "true", {})):
        with pytest.raises(TargetEnvironmentError):
            assert_in_scope(outsider, "failfence-a")


def test_stack_refuses_foreign_project_name():
    with pytest.raises(ValueError):
        TargetStack(Path("docker-compose.yml"), "production", {})


def test_remote_docker_engine_is_refused(monkeypatch):
    monkeypatch.setenv("DOCKER_HOST", "tcp://10.0.0.5:2375")
    monkeypatch.setattr(environment, "docker", lambda *a, **k: pytest.fail("contacted Docker"))
    with pytest.raises(TargetEnvironmentError, match="non-local"):
        require_local_engine()


def test_shared_network_address():
    target = container("p", "true", {"edge": "172.20.0.2", "backend": "172.21.0.3"})
    dependency = container("p", "true", {"backend": "172.21.0.2"})
    assert shared_network_address(target, dependency) == "172.21.0.2"
    with pytest.raises(TargetEnvironmentError):
        shared_network_address(target, container("p", "true", {"elsewhere": "172.22.0.2"}))


def test_packet_counter_parsing():
    rules = (
        "-N FAILFENCE -c 0 0\n"
        "-A FAILFENCE -d 172.21.0.2/32 -p tcp -m tcp --dport 9000 "
        "--tcp-flags FIN,SYN,RST,ACK SYN -c 2 120\n"
        "-A FAILFENCE -d 172.21.0.2/32 -p tcp -m tcp --dport 9000 "
        "--tcp-flags PSH PSH -c 3 700\n"
        "-A FAILFENCE -d 172.21.0.2/32 -p tcp -m tcp --dport 9000 -c 9 900 "
        "-j REJECT --reject-with tcp-reset\n"
    )
    assert parse_contact_packets(rules) == 5
    with pytest.raises(TargetEnvironmentError):
        parse_contact_packets("-N FAILFENCE\n")
