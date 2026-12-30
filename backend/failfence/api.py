"""Local HTTP API and dashboard.

The API can start containers, so it must only obey the person at this computer. It
binds to loopback, checks the Host header (against DNS rebinding) and rejects
state-changing requests that another website made the browser send.
"""

import mimetypes
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from failfence.discovery import discover
from failfence.environment import (
    TargetEnvironmentError,
    compose_model,
    prepare_images,
    require_local_engine,
)
from failfence.graph import ServiceGraph, layers
from failfence.jobs import Job, JobControl, JobRunner
from failfence.models import CacheState, Classification, Experiment, Finding
from failfence.orchestrator import MAX_PARALLEL, RunMonitor, run_experiments
from failfence.report import render_markdown
from failfence.scenario import ScenarioFile, load_scenario_file, load_scenarios
from failfence.store import Store
from failfence.targets import TargetEnvironment
from failfence.triage import TriageDecision, TriageLog, load_triage, record_decision, triage_status

LOCAL_HOSTS = ["127.0.0.1", "localhost"]
FaultType = Literal["reject", "timeout", "latency", "packet_loss"]


@dataclass(frozen=True)
class Settings:
    targets: list[TargetEnvironment]
    triage_file: Path
    database: Path
    dashboard_dir: Path


class EngineStatus(BaseModel):
    available: bool
    detail: str


class TargetService(BaseModel):
    name: str
    image: str
    # Reachable from this computer while a trial runs; other services are internal.
    published: bool


class TargetSummary(BaseModel):
    name: str
    compose_file: str
    scenarios: list[ScenarioFile]


class ProbeSummary(BaseModel):
    spec_id: str
    classification: Classification


class ExperimentSummary(BaseModel):
    experiment_id: str
    # None if the target is not one this server offers.
    target: str | None
    reproduce: str
    started_at: datetime
    source_id: str
    title: str
    fault: str
    results: list[ProbeSummary]
    trials: dict[CacheState, int]
    duration_seconds: float


class TrackedFinding(BaseModel):
    """One weakness: its newest finding, and every experiment that showed it."""

    finding: Finding
    is_open: bool
    last_seen: datetime
    experiments: list[ExperimentSummary]


class GraphSnapshot(BaseModel):
    created_at: datetime
    graph: ServiceGraph
    # Services grouped by distance from the client, for drawing.
    columns: list[list[str]]


class RunRequest(BaseModel):
    scenarios: list[str] = Field(min_length=1)
    faults: list[FaultType] = Field(min_length=1)
    trials: int = Field(default=2, ge=1, le=10)
    parallel: int = Field(default=6, ge=1, le=MAX_PARALLEL)


class TriageRequest(BaseModel):
    decision: Literal["confirmed", "accepted_risk", "false_positive"]
    reason: str
    reviewer: str
    expires_on: date | None = None


def summarize(experiment: Experiment, targets: list[TargetEnvironment]) -> ExperimentSummary:
    states = [trial.cache_state for trial in experiment.trials]
    return ExperimentSummary(
        experiment_id=experiment.experiment_id,
        target=next(
            (t.name for t in targets if t.compose_file.as_posix() == experiment.compose_file), None
        ),
        reproduce=experiment.reproduce,
        started_at=experiment.started_at,
        source_id=experiment.scenario.source_id,
        title=experiment.scenario.title,
        fault=experiment.scenario.fault.type,
        results=[
            ProbeSummary(spec_id=r.spec_id, classification=r.classification)
            for r in experiment.results
        ],
        trials={state: states.count(state) for state in CacheState},
        duration_seconds=round(sum(trial.duration_seconds for trial in experiment.trials), 1),
    )


def with_current_triage(experiment: Experiment, triage: TriageLog) -> Experiment:
    """Stored findings carry the status from when they were found; refresh it."""
    findings = []
    for finding in experiment.findings:
        status, note = triage_status(
            finding.kind,
            experiment.scenario.policy,
            triage.root.get(finding.fingerprint),
            date.today(),
        )
        findings.append(finding.model_copy(update={"triage": status, "triage_note": note}))
    return experiment.model_copy(update={"findings": findings})


def create_app(settings: Settings) -> FastAPI:
    store = Store(settings.database)
    jobs = JobRunner()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        jobs.shutdown()

    app = FastAPI(title="FailFence", lifespan=lifespan)

    @app.middleware("http")
    async def reject_foreign_origins(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        origin = request.headers.get("origin")
        if (
            request.method not in ("GET", "HEAD")
            and origin is not None
            and urlsplit(origin).hostname not in LOCAL_HOSTS
        ):
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
        return await call_next(request)

    # Added last, so it runs first.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    router = APIRouter(prefix="/api")

    def scenario_paths() -> dict[str, Path]:
        """Map scenario ids to files. Clients can only name ids, never paths."""
        return {
            scenario_id: path
            for target in settings.targets
            for scenario_id, path in target.scenario_paths().items()
        }

    def find_target(name: str) -> TargetEnvironment:
        for target in settings.targets:
            if target.name == name:
                return target
        raise HTTPException(404, "Unknown target")

    def find_experiment(experiment_id: str) -> Experiment:
        experiment = store.experiment(experiment_id)
        if experiment is None:
            raise HTTPException(404, "Unknown experiment")
        return with_current_triage(experiment, load_triage(settings.triage_file))

    def tracked_findings() -> list[TrackedFinding]:
        triage = load_triage(settings.triage_file)
        tracked: dict[str, TrackedFinding] = {}
        for experiment in store.experiments():  # newest first
            for finding in with_current_triage(experiment, triage).findings:
                entry = tracked.setdefault(
                    finding.fingerprint,
                    TrackedFinding(
                        finding=finding,
                        is_open=finding.is_open,
                        last_seen=experiment.started_at,
                        experiments=[],
                    ),
                )
                entry.experiments.append(summarize(experiment, settings.targets))
        return list(tracked.values())

    @router.get("/engine")
    def engine_status() -> EngineStatus:
        try:
            return EngineStatus(available=True, detail=f"Docker {require_local_engine()}")
        except TargetEnvironmentError as exc:
            return EngineStatus(available=False, detail=str(exc))

    @router.get("/targets")
    def list_targets() -> list[TargetSummary]:
        return [
            TargetSummary(
                name=target.name,
                compose_file=target.compose_file.as_posix(),
                scenarios=[load_scenario_file(p) for p in target.scenario_paths().values()],
            )
            for target in settings.targets
        ]

    @router.get("/targets/{name}/services")
    def list_services(name: str) -> list[TargetService]:
        try:
            services = compose_model(find_target(name).compose_file)["services"]
        except TargetEnvironmentError as exc:
            raise HTTPException(503, str(exc)) from exc
        return [
            TargetService(
                name=service,
                # The digest is in the Compose file; the tag is what people recognise.
                image=details["image"].split("@")[0],
                published=bool(details.get("ports")),
            )
            for service, details in services.items()
        ]

    @router.get("/experiments")
    def list_experiments() -> list[ExperimentSummary]:
        return [summarize(experiment, settings.targets) for experiment in store.experiments()]

    @router.get("/experiments/{experiment_id}")
    def get_experiment(experiment_id: str) -> Experiment:
        return find_experiment(experiment_id)

    @router.get("/experiments/{experiment_id}/report", response_class=PlainTextResponse)
    def get_report(experiment_id: str) -> PlainTextResponse:
        experiment = find_experiment(experiment_id)
        return PlainTextResponse(
            render_markdown(experiment),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{experiment_id}.md"'},
        )

    @router.get("/findings")
    def list_findings() -> list[TrackedFinding]:
        return tracked_findings()

    @router.post("/findings/{fingerprint}/triage")
    def triage_finding(fingerprint: str, request: TriageRequest) -> TrackedFinding:
        if all(entry.finding.fingerprint != fingerprint for entry in tracked_findings()):
            raise HTTPException(404, "Unknown finding")
        try:
            decision = TriageDecision(**request.model_dump(), decided_on=date.today())
        except ValidationError as exc:
            problems = "; ".join(error["msg"] for error in exc.errors())
            raise HTTPException(422, problems) from exc
        record_decision(settings.triage_file, fingerprint, decision)
        return next(e for e in tracked_findings() if e.finding.fingerprint == fingerprint)

    @router.get("/targets/{name}/graph")
    def latest_graph(name: str) -> GraphSnapshot | None:
        latest = store.latest_graph(find_target(name).compose_file)
        if latest is None:
            return None
        created_at, graph = latest
        return GraphSnapshot(created_at=created_at, graph=graph, columns=layers(graph))

    @router.get("/jobs")
    def list_jobs() -> list[Job]:
        return jobs.jobs()

    @router.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> Job:
        job = jobs.cancel(job_id)
        if job is None:
            raise HTTPException(404, "Unknown job")
        return job

    @router.post("/runs", status_code=202)
    def start_run(request: RunRequest) -> Job:
        paths = scenario_paths()
        if unknown := [name for name in request.scenarios if name not in paths]:
            raise HTTPException(422, f"Unknown scenarios: {', '.join(unknown)}")
        # A stack belongs to one Compose file, so the targets of a run take turns.
        selected = {
            target.compose_file: [
                scenario
                for name, path in target.scenario_paths().items()
                if name in request.scenarios
                for scenario in load_scenarios(path, set(request.faults))
            ]
            for target in settings.targets
        }
        count = sum(len(scenarios) for scenarios in selected.values())
        if not count:
            raise HTTPException(422, "None of these scenarios uses the selected faults")

        def work(control: JobControl) -> None:
            require_local_engine()
            monitor = RunMonitor(lambda trial: control.step(), control.cancelled)
            for compose_file, scenarios in selected.items():
                if not scenarios:
                    continue
                prepare_images(compose_file)
                for experiment in run_experiments(
                    scenarios,
                    compose_file,
                    request.trials,
                    request.parallel,
                    load_triage(settings.triage_file),
                    monitor,
                ):
                    store.save_experiment(experiment)

        title = f"{count} experiment{'s' if count != 1 else ''}"
        return jobs.submit(title, count * request.trials * 2, work, cancellable=True)

    @router.post("/targets/{name}/graph", status_code=202)
    def start_discovery(name: str) -> Job:
        target = find_target(name)
        paths = target.scenario_paths().values()
        scenarios = [scenario for path in paths for scenario in load_scenarios(path)]

        def work(control: JobControl) -> None:
            require_local_engine()
            prepare_images(target.compose_file)
            graph = discover(scenarios, target.compose_file, 6, control.step)
            store.save_graph(graph, target.compose_file)

        return jobs.submit(f"Dependency discovery for {target.name}", len(paths), work, cancellable=False)

    app.include_router(router)
    if settings.dashboard_dir.is_dir():
        # Windows can have another type registered for .js, and browsers would refuse to run it.
        mimetypes.add_type("text/javascript", ".js")
        app.mount("/", StaticFiles(directory=settings.dashboard_dir, html=True))
    return app
