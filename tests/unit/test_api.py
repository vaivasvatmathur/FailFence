"""The API serves stored evidence and refuses requests from anyone but the local user."""

import importlib.util
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_oracle import trials_with

from failfence import api
from failfence.api import Settings, create_app
from failfence.findings import build_findings
from failfence.graph import ServiceGraph
from failfence.models import CacheState, Experiment
from failfence.oracle import aggregate
from failfence.paths import short_path
from failfence.scenario import load_scenarios
from failfence.store import Store
from failfence.targets import TargetError, load_targets
from failfence.triage import TriageLog

ROOT = Path(__file__).parents[2]


def make_experiment(scenarios_dir: Path, name: str, number: int, cold: str, warm: str):
    scenario = load_scenarios(scenarios_dir / f"{name}.yaml")[number]
    trials = trials_with(scenario, CacheState.COLD, cold)
    trials += trials_with(scenario, CacheState.WARM, warm)
    results = aggregate(scenario, trials)
    started_at = datetime(2026, 1, 1 + number, tzinfo=UTC)
    return Experiment(
        experiment_id=f"{name}-{number}", started_at=started_at,
        tool_version="test", docker_version="test", scenario=scenario, trials=trials,
        results=results,
        findings=build_findings(scenario, trials, results, TriageLog({}), started_at.date()),
    )


@pytest.fixture
def settings(tmp_path: Path, scenarios_dir: Path) -> Settings:
    settings = Settings(
        targets=load_targets([ROOT, ROOT / "evaluation" / "kong"]),
        triage_file=tmp_path / "triage.yaml",
        database=tmp_path / "history.db",
        dashboard_dir=tmp_path / "missing",
    )
    store = Store(settings.database)
    # Fault 0 is `reject`, where the scenario's fault evidence from the helper is valid.
    vulnerable = make_experiment(scenarios_dir, "auth-outage-fail-open", 0, "GG", "GG")
    assert store.save_experiment(vulnerable)
    assert not store.save_experiment(vulnerable)
    later = {"experiment_id": "later", "started_at": datetime(2026, 2, 1, tzinfo=UTC)}
    store.save_experiment(vulnerable.model_copy(update=later))
    return settings


@pytest.fixture
def client(settings: Settings):
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        yield client


def test_experiments_are_listed_newest_first(client):
    listed = client.get("/api/experiments").json()
    assert [e["experiment_id"] for e in listed] == ["later", "auth-outage-fail-open-0"]
    assert listed[0]["trials"] == {"warm": 2, "cold": 2}
    assert listed[0]["results"][0]["classification"] == "confirmed_fail_open"


def test_experiment_detail_and_report(client):
    detail = client.get("/api/experiments/later").json()
    assert len(detail["trials"]) == 4
    report = client.get("/api/experiments/later/report")
    assert "confirmed_fail_open" in report.text
    assert "scenarios/auth-outage-fail-open.yaml" in report.text
    assert client.get("/api/experiments/nope").status_code == 404


def test_rerun_command_names_the_target_and_the_scenario_file(client, scenarios_dir):
    experiment = client.get("/api/experiments/later").json()
    assert experiment["reproduce"].endswith("auth-outage-fail-open.yaml\" --fault reject --trials 2")
    assert "--compose-file" not in experiment["reproduce"]
    other = make_experiment(scenarios_dir, "auth-outage-fail-open", 0, "GG", "GG").model_copy(
        update={"compose_file": "evaluation/kong/compose.yml"}
    )
    assert '--compose-file "evaluation/kong/compose.yml" run' in other.reproduce


def test_rerun_command_has_no_full_paths(scenarios_dir, tmp_path):
    experiment = make_experiment(scenarios_dir, "auth-outage-fail-open", 0, "GG", "GG")
    source = scenarios_dir.resolve() / "auth-outage-fail-open.yaml"
    old = experiment.model_copy(
        update={
            "compose_file": (ROOT / "evaluation" / "kong" / "compose.yml").as_posix(),
            "scenario": experiment.scenario.model_copy(update={"source_file": source.as_posix()}),
        }
    )
    assert ROOT.as_posix() not in old.reproduce
    assert '"evaluation/kong/compose.yml" run "scenarios/auth-outage-fail-open.yaml"' in old.reproduce
    # Outside the project there is no short form that would still work.
    assert short_path(tmp_path) == tmp_path


def test_findings_group_experiments_and_follow_triage(client, settings):
    [entry] = client.get("/api/findings").json()
    assert entry["is_open"] and entry["finding"]["triage"] == "needs_triage"
    assert [e["experiment_id"] for e in entry["experiments"]][0] == "later"

    url = f"/api/findings/{entry['finding']['fingerprint']}/triage"
    decision = {"decision": "accepted_risk", "reason": "short outage", "reviewer": "sec"}
    missing_expiry = client.post(url, json=decision)
    assert missing_expiry.status_code == 422 and "expiry" in missing_expiry.json()["detail"]
    assert client.post(url, json=decision | {"reason": ""}).status_code == 422
    assert not settings.triage_file.exists()

    updated = client.post(url, json=decision | {"expires_on": "2999-01-01"}).json()
    assert not updated["is_open"] and updated["finding"]["triage"] == "accepted_risk"
    # The decision also shows on the experiments that were stored before it.
    [finding] = client.get("/api/experiments/later").json()["findings"]
    assert finding["triage"] == "accepted_risk"
    assert client.post("/api/findings/nope/triage", json=decision).status_code == 404


def test_targets_are_listed_with_their_scenarios(client, scenarios_dir):
    sample, kong = client.get("/api/targets").json()
    assert {s["id"] for s in sample["scenarios"]} == {p.stem for p in scenarios_dir.glob("*.yaml")}
    assert kong["name"] == "kong" and len(kong["scenarios"]) == 2


def test_targets_must_be_complete_and_unambiguous(tmp_path):
    with pytest.raises(TargetError, match="needs a compose.yml"):
        load_targets([tmp_path])
    kong = ROOT / "evaluation" / "kong"
    with pytest.raises(TargetError, match="more than once"):
        load_targets([kong, kong])


def test_graphs_are_kept_per_target(client, settings):
    kong = settings.targets[1]
    graph = ServiceGraph(services=["kong"], entry_points=["kong"], edges=[], traces=[])
    Store(settings.database).save_graph(graph, kong.compose_file)
    assert client.get("/api/targets/kong/graph").json()["graph"]["entry_points"] == ["kong"]
    assert client.get(f"/api/targets/{settings.targets[0].name}/graph").json() is None
    assert client.get("/api/targets/nope/graph").status_code == 404


def test_old_databases_are_upgraded(tmp_path):
    path = tmp_path / "old.db"
    graph = ServiceGraph(services=["api"], entry_points=["api"], edges=[], traces=[])
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("CREATE TABLE graphs (id INTEGER PRIMARY KEY, created_at TEXT, document TEXT)")
        connection.execute(
            "INSERT INTO graphs (created_at, document) VALUES (?, ?)",
            ("2026-01-01T00:00:00+00:00", graph.model_dump_json()),
        )
    connection.close()
    Store(path)
    latest = Store(path).latest_graph(Path("docker-compose.yml"))
    assert latest is not None and latest[1] == graph


def test_a_run_uses_the_compose_file_of_each_target(client, settings, monkeypatch):
    calls = []

    def fake_run(scenarios, compose_file, *_):
        calls.append((compose_file, [s.id for s in scenarios]))
        return iter([])

    monkeypatch.setattr(api, "require_local_engine", lambda: "test")
    monkeypatch.setattr(api, "prepare_images", lambda compose_file: None)
    monkeypatch.setattr(api, "run_experiments", fake_run)
    names = ["kong-rate-limit-strict", "auth-outage-fail-open"]
    response = client.post("/api/runs", json={"scenarios": names, "faults": ["reject"]})
    assert response.status_code == 202 and response.json()["steps_total"] == 8
    while client.get("/api/jobs").json()[0]["status"] in ("queued", "running"):
        time.sleep(0.01)
    sample, kong = settings.targets
    assert calls == [
        (sample.compose_file, ["auth-outage-fail-open-reject"]),
        (kong.compose_file, ["kong-rate-limit-strict-reject"]),
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"scenarios": ["../../etc/passwd"]},
        {"scenarios": []},
        {"faults": ["meteor"]},
        {"scenarios": ["auth-cache-evicted"], "faults": ["latency"]},
        {"parallel": 11},
        {"trials": 0},
    ],
)
def test_invalid_runs_are_refused(client, change):
    request = {"scenarios": ["auth-outage-fail-open"], "faults": ["reject"]} | change
    assert client.post("/api/runs", json=request).status_code == 422
    assert client.get("/api/jobs").json() == []


def test_other_websites_cannot_use_the_api(client):
    run = {"scenarios": ["auth-outage-fail-open"], "faults": ["reject"]}
    foreign = {"Origin": "https://evil.example"}
    assert client.post("/api/runs", json=run, headers=foreign).status_code == 403
    assert client.post("/api/targets/kong/graph", headers=foreign).status_code == 403
    assert client.post("/api/targets/kong/graph", headers={"Origin": "null"}).status_code == 403
    # DNS rebinding: the browser reaches this server under the attacker's host name.
    assert client.get("/api/findings", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/jobs").json() == []


def test_local_origins_are_accepted(client):
    for origin in ("http://127.0.0.1:8700", "http://localhost:5173"):
        response = client.post("/api/jobs/nope/cancel", headers={"Origin": origin})
        assert response.status_code == 404


def test_the_dashboard_types_match_the_api():
    path = ROOT / "scripts" / "export_openapi.py"
    spec = importlib.util.spec_from_file_location("export_openapi", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    current = module.OUTPUT.read_text(encoding="utf-8")
    assert module.describe_api() == current, "run scripts/export_openapi.py and `npm run types`"
