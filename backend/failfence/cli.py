"""Command-line interface."""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

import uvicorn
from pydantic import ValidationError
from yaml import YAMLError

from failfence.api import Settings, create_app
from failfence.discovery import discover
from failfence.environment import (
    TargetEnvironmentError,
    prepare_images,
    cleanup_leftovers,
    require_local_engine,
)
from failfence.graph_report import edge_state, write_graph
from failfence.models import DEFAULT_COMPOSE_FILE, Classification, Experiment
from failfence.orchestrator import MAX_PARALLEL, run_experiments
from failfence.report import load_experiments, write_report
from failfence.scenario import load_scenarios
from failfence.store import Store
from failfence.targets import TargetError, default_folders, load_targets
from failfence.triage import TriageDecision, load_triage, record_decision

EXIT_OK = 0
EXIT_OPEN_FINDING = 1
EXIT_NO_VERDICT = 2
EXIT_SETUP_ERROR = 3


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _parallelism(value: str) -> int:
    number = _positive(value)
    if number > MAX_PARALLEL:
        raise argparse.ArgumentTypeError(f"must be at most {MAX_PARALLEL}")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="failfence", description=__doc__)
    parser.add_argument("--compose-file", type=Path, default=Path(DEFAULT_COMPOSE_FILE))
    parser.add_argument("--output", type=Path, default=Path("reports"), help="report folder")
    parser.add_argument("--triage-file", type=Path, default=Path("triage.yaml"))
    parser.add_argument(
        "--database", type=Path, default=Path("reports/failfence.db"), help="experiment history"
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run one or more scenarios")
    run.add_argument("scenarios", type=Path, nargs="+")
    run.add_argument(
        "--fault",
        action="append",
        choices=("reject", "timeout", "latency", "packet_loss"),
        help="run only this fault type; repeat to select several (default: all in the file)",
    )
    run.add_argument("--trials", type=_positive, default=3, help="warm trials, and as many cold trials, per experiment")
    run.add_argument("--parallel", type=_parallelism, default=3, help="stacks running at once")

    triage = commands.add_parser("triage", help="record a review decision about a finding")
    triage.add_argument("fingerprint")
    triage.add_argument(
        "--decision", required=True, choices=("confirmed", "accepted_risk", "false_positive")
    )
    triage.add_argument("--reason", required=True)
    triage.add_argument("--reviewer", required=True)
    triage.add_argument(
        "--expires", type=date.fromisoformat, help="YYYY-MM-DD; required for accepted_risk"
    )

    discover_parser = commands.add_parser(
        "discover", help="observe the requests of scenarios and draw the service graph"
    )
    discover_parser.add_argument("scenarios", type=Path, nargs="+")
    discover_parser.add_argument("--parallel", type=_parallelism, default=3)

    serve = commands.add_parser("serve", help="start the local dashboard")
    serve.add_argument("--port", type=int, default=8700)
    serve.add_argument(
        "--target",
        type=Path,
        action="append",
        metavar="FOLDER",
        help="folder with a Compose file and a scenarios folder; repeat for several "
        "(default: the sample application and everything in evaluation/)",
    )

    commands.add_parser("import", help="add the reports in the report folder to the history")

    commands.add_parser("cleanup", help="remove stacks left by an interrupted run")
    return parser


def exit_code(experiments: list[Experiment]) -> int:
    if any(finding.is_open for e in experiments for finding in e.findings):
        return EXIT_OPEN_FINDING
    undecided = (Classification.INCONCLUSIVE, Classification.INFRASTRUCTURE_FAILURE)
    if any(result.classification in undecided for e in experiments for result in e.results):
        return EXIT_NO_VERDICT
    return EXIT_OK


def main() -> int:
    args = _parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    commands = {
        "run": _run,
        "triage": _triage,
        "discover": _discover,
        "serve": _serve,
        "import": _import,
        "cleanup": _cleanup,
    }
    try:
        return commands[args.command](args)
    except (TargetEnvironmentError, TargetError, OSError, ValidationError, YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_SETUP_ERROR


def _run(args: argparse.Namespace) -> int:
    faults = set(args.fault) if args.fault else None
    scenarios = [s for path in args.scenarios for s in load_scenarios(path, faults)]
    if not scenarios:
        print("error: no scenario contains the selected faults", file=sys.stderr)
        return EXIT_SETUP_ERROR
    triage = load_triage(args.triage_file)
    require_local_engine()
    prepare_images(args.compose_file)
    store = Store(args.database)
    experiments = []
    for experiment in run_experiments(
        scenarios, args.compose_file, args.trials, args.parallel, triage
    ):
        experiments.append(experiment)
        store.save_experiment(experiment)
        report = write_report(experiment, args.output)
        print(f"\n{experiment.scenario.id}")
        for result in experiment.results:
            print(f"  {result.spec_id}: {result.classification.upper()}")
            print(f"    {result.reason}")
        for finding in experiment.findings:
            print(f"  finding {finding.fingerprint} [{finding.severity}] {finding.title}")
            print(f"    triage: {finding.triage}. {finding.triage_note}")
        print(f"  report: {report}")
    return exit_code(experiments)


def _triage(args: argparse.Namespace) -> int:
    known = {f.fingerprint: f for e in load_experiments(args.output) for f in e.findings}
    finding = known.get(args.fingerprint)
    if finding is None:
        print(f"error: no report in {args.output} has {args.fingerprint}", file=sys.stderr)
        return EXIT_SETUP_ERROR
    decision = TriageDecision(
        decision=args.decision,
        reason=args.reason,
        reviewer=args.reviewer,
        decided_on=date.today(),
        expires_on=args.expires,
    )
    record_decision(args.triage_file, args.fingerprint, decision)
    print(f"Recorded {args.decision} for {args.fingerprint}: {finding.title}")
    return EXIT_OK


def _discover(args: argparse.Namespace) -> int:
    scenarios = [s for path in args.scenarios for s in load_scenarios(path)]
    require_local_engine()
    prepare_images(args.compose_file)
    graph = discover(scenarios, args.compose_file, args.parallel)
    Store(args.database).save_graph(graph, args.compose_file)
    report = write_graph(graph, args.output / "graph")
    for edge in graph.edges:
        print(f"  {edge.caller} -> {edge.service}:{edge.port} [{edge_state(edge)}]")
    for edge in graph.untested():
        print(f"warning: no scenario tests {edge.caller} -> {edge.service}:{edge.port}")
    print(f"report: {report}")
    return EXIT_OK


def _serve(args: argparse.Namespace) -> int:
    dashboard = Path("frontend/dist")
    if not dashboard.is_dir():
        print("note: no dashboard build found; run `npm run build` in frontend/", file=sys.stderr)
    settings = Settings(
        targets=load_targets(args.target or default_folders()),
        triage_file=args.triage_file,
        database=args.database,
        dashboard_dir=dashboard,
    )
    print(f"FailFence dashboard: http://127.0.0.1:{args.port}")
    uvicorn.run(create_app(settings), host="127.0.0.1", port=args.port, log_level="warning")
    return EXIT_OK


def _import(args: argparse.Namespace) -> int:
    store = Store(args.database)
    added = sum(store.save_experiment(experiment) for experiment in load_experiments(args.output))
    print(f"Added {added} experiment(s) from {args.output}.")
    return EXIT_OK


def _cleanup(args: argparse.Namespace) -> int:
    require_local_engine()
    print(f"Removed {len(cleanup_leftovers(args.compose_file))} leftover stack(s).")
    return EXIT_OK
