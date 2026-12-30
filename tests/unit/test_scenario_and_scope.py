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
from failfence.injector import Traffic, parse_traffic
from failfence.paths import short_path
from failfence.scenario import ScenarioFile, load_scenarios


@pytest.fixture
def raw(scenarios_dir: Path) -> dict:
    return yaml.safe_load((scenarios_dir / "auth-outage-fail-open.yaml").read_text("utf-8"))


def test_all_shipped_scenarios_load(scenarios_dir):
    paths = list(scenarios_dir.glob("*.yaml"))
    assert len(paths) == 11
    for path in paths:
        scenarios = load_scenarios(path)
        assert {s.source_id for s in scenarios} == {path.stem}
        assert [s.id for s in scenarios[:2]] == [f"{path.stem}-reject", f"{path.stem}-timeout"]


def test_faults_can_be_filtered(scenarios_dir):
    path = scenarios_dir / "redis-outage-fail-open.yaml"
    assert [s.fault.type for s in load_scenarios(path, {"timeout"})] == ["timeout"]


def test_scenario_requires_a_control(raw):
    raw["requests"] = [r for r in raw["requests"] if r["role"] == "probe"]
    with pytest.raises(ValidationError, match="at least one control"):
        ScenarioFile.model_validate(raw)


@pytest.mark.parametrize(
    "faults",
    [
        [],
        [{"type": "meteor"}],
        [{"type": "latency"}],
        [{"type": "packet_loss", "loss_percent": 100, "seed": 1}],
        [{"type": "reject"}, {"type": "reject"}],
    ],
)
def test_scenario_rejects_invalid_faults(raw, faults):
    raw["faults"] = faults
    with pytest.raises(ValidationError):
        ScenarioFile.model_validate(raw)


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


def test_traffic_counter_parsing():
    rule = "-p tcp -m tcp"
    rules = (
        "-P OUTPUT ACCEPT -c 90 9000\n"
        "-N FAILFENCE_OUT\n"
        "-A OUTPUT -c 90 9000 -j FAILFENCE_OUT\n"
        f"-A FAILFENCE_IN -s 10.0.0.2/32 {rule} --sport 9000 --tcp-flags PSH PSH -c 4 800\n"
        f"-A FAILFENCE_OUT -d 10.0.0.2/32 {rule} --dport 9000 "
        "--tcp-flags FIN,SYN,RST,ACK SYN -c 2 120\n"
        f"-A FAILFENCE_OUT -d 10.0.0.2/32 {rule} --dport 9000 --tcp-flags PSH PSH "
        "-m owner --socket-exists -c 3 700\n"
        f"-A FAILFENCE_OUT -d 10.0.0.2/32 {rule} --dport 9000 -c 9 900 "
        "-j REJECT --reject-with tcp-reset\n"
    )
    assert parse_traffic(rules) == Traffic(contacts=5, replies=4)
    with pytest.raises(TargetEnvironmentError):
        parse_traffic("-N FAILFENCE_OUT\n")


def test_every_evaluation_scenario_is_valid():
    files = sorted((Path(__file__).parents[2] / "evaluation").glob("*/scenarios/*.yaml"))
    assert len(files) == 14
    for path in files:
        scenarios = load_scenarios(path)
        assert {(s.source_id, s.source_file) for s in scenarios} == {(path.stem, short_path(path).as_posix())}
