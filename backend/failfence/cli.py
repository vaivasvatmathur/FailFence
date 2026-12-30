"""Command-line interface."""

import argparse
import logging
import sys
from pathlib import Path

from pydantic import ValidationError
from yaml import YAMLError

from failfence.environment import (
    TargetEnvironmentError,
    build_images,
    cleanup_leftovers,
    require_local_engine,
)
from failfence.models import Classification, Experiment
from failfence.orchestrator import run_experiments
from failfence.report import write_report
from failfence.scenario import load_scenarios

EXIT_FAIL_CLOSED = 0
EXIT_FAIL_OPEN = 1
EXIT_NO_VERDICT = 2
EXIT_SETUP_ERROR = 3


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="failfence", description=__doc__)
    parser.add_argument("--compose-file", type=Path, default=Path("docker-compose.yml"))
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="run one or more scenarios")
    run.add_argument("scenarios", type=Path, nargs="+")
    run.add_argument(
        "--fault",
        action="append",
        choices=("reject", "timeout", "latency", "packet_loss"),
        help="run only this fault type; repeat to select several (default: all in the file)",
    )
    run.add_argument("--trials", type=_positive, default=3, help="trials per experiment")
    run.add_argument("--parallel", type=_positive, default=3, help="stacks running at once")
    run.add_argument("--output", type=Path, default=Path("reports"))

    commands.add_parser("cleanup", help="remove stacks left by an interrupted run")
    return parser


def exit_code(experiments: list[Experiment]) -> int:
    outcomes = {result.classification for e in experiments for result in e.results}
    if Classification.FAIL_OPEN in outcomes:
        return EXIT_FAIL_OPEN
    if outcomes == {Classification.FAIL_CLOSED}:
        return EXIT_FAIL_CLOSED
    return EXIT_NO_VERDICT


def main() -> int:
    args = _parser().parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        if args.command == "cleanup":
            require_local_engine()
            print(f"Removed {len(cleanup_leftovers(args.compose_file))} leftover stack(s).")
            return 0

        faults = set(args.fault) if args.fault else None
        planned = [(s, path) for path in args.scenarios for s in load_scenarios(path, faults)]
        if not planned:
            print("error: no scenario contains the selected faults", file=sys.stderr)
            return EXIT_SETUP_ERROR
        require_local_engine()
        build_images(args.compose_file)
        experiments = run_experiments(
            [scenario for scenario, _ in planned], args.compose_file, args.trials, args.parallel
        )
        for experiment, (_, path) in zip(experiments, planned, strict=True):
            report = write_report(experiment, args.output, path)
            print(f"\n{experiment.scenario.id}")
            for result in experiment.results:
                print(f"  {result.spec_id}: {result.classification.upper()}")
                print(f"    {result.reason}")
            for finding in experiment.findings:
                print(f"  finding {finding.fingerprint} [{finding.severity}] {finding.title}")
            print(f"  report: {report}")
        return exit_code(experiments)
    except (TargetEnvironmentError, OSError, ValidationError, YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_SETUP_ERROR
