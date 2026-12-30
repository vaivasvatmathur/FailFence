"""Serves the built dashboard and the real API with a small, known history.

Only the step that starts containers is replaced. tests/integration covers that one.
"""

import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import Page
from test_api import make_experiment
from test_oracle import trials_with

from failfence import api, orchestrator
from failfence.api import Settings, create_app
from failfence.graph import Edge, Hop, RequestTrace, ServiceGraph
from failfence.store import Store
from failfence.targets import load_targets

ROOT = Path(__file__).parents[2]
DASHBOARD = ROOT / "frontend" / "dist"


def save_history(store: Store, scenarios_dir: Path) -> None:
    for name, outcome in (("auth-outage-fail-open", "GG"), ("auth-outage-fail-closed", "BB")):
        experiment = make_experiment(scenarios_dir, name, 0, outcome, outcome)
        for number, trial in enumerate(experiment.trials):
            trial.trial_id = f"{name}-{number}"
        store.save_experiment(experiment)


def sample_graph() -> ServiceGraph:
    hops = [Hop(caller="documents-api", service="auth-service", port=9000, offset_ms=1)]
    trace = RequestTrace(
        scenario_id="auth-outage-fail-open", request_id="valid-token", role="control",
        method="GET", path="/documents/payroll-2026", status_code=200, hops=hops,
    )
    return ServiceGraph(
        entry_points=["documents-api"],
        services=["documents-api", "auth-service", "redis"],
        edges=[
            Edge(caller="documents-api", service="auth-service", port=9000,
                 observed_in=["valid-token"], tested_by=["auth-outage-fail-open"]),
            Edge(caller="documents-api", service="redis", port=6379, observed_in=["valid-token"]),
        ],
        traces=[trace],
    )


@dataclass
class Dashboard:
    url: str
    settings: Settings
    # Fake trials wait for this, so that a test can look at a run in progress.
    finish_trials: threading.Event = field(default_factory=threading.Event)

    def open(self, page: Page, path: str) -> None:
        page.goto(f"{self.url}/#/{path}")


@pytest.fixture
def dashboard(tmp_path: Path, scenarios_dir: Path, monkeypatch) -> Iterator[Dashboard]:
    if not (DASHBOARD / "index.html").is_file():
        pytest.fail("build the dashboard first: npm --prefix frontend run build")
    settings = Settings(
        targets=load_targets([ROOT, ROOT / "evaluation" / "kong"]),
        triage_file=tmp_path / "triage.yaml",
        database=tmp_path / "history.db",
        dashboard_dir=DASHBOARD,
    )
    store = Store(settings.database)
    save_history(store, scenarios_dir)
    store.save_graph(sample_graph(), settings.targets[0].compose_file)
    result = Dashboard("", settings)

    def fake_trial(scenario, compose_file, experiment_id, state, number):
        assert result.finish_trials.wait(30)
        [trial] = trials_with(scenario, state, "G")
        trial.trial_id = f"{experiment_id}-{state}{number}"
        trial.started_at = datetime.now(UTC)
        return trial

    monkeypatch.setattr(orchestrator, "run_trial", fake_trial)
    monkeypatch.setattr(orchestrator, "require_local_engine", lambda: "test")
    monkeypatch.setattr(api, "require_local_engine", lambda: "test")
    monkeypatch.setattr(api, "prepare_images", lambda compose_file: None)

    config = uvicorn.Config(
        create_app(settings), host="127.0.0.1", port=0, log_level="warning",
        timeout_graceful_shutdown=1,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        assert thread.is_alive(), "the server did not start"
        thread.join(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    result.url = f"http://127.0.0.1:{port}"
    yield result
    result.finish_trials.set()
    server.should_exit = True
    thread.join(10)


@pytest.fixture
def page(page: Page) -> Iterator[Page]:
    """The normal page, but a test fails if the dashboard logs an error."""
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.set_default_timeout(10_000)
    yield page
    assert errors == []
