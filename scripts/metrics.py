"""Calculate the evaluation metrics from recorded experiments and print them as Markdown.

Usage: python scripts/metrics.py [report folder, default: reports]

Uses the newest experiment for each scenario and fault. Experiments with a scenario that
is not in evaluation/planted.yaml count as third-party software, where the correct verdict is
not known in advance, so recall and false positives are only given for the sample application.
"""

import sys
from collections import Counter
from collections.abc import Iterable
from itertools import combinations
from pathlib import Path

import yaml

from failfence.models import DEFAULT_COMPOSE_FILE, Classification, Experiment
from failfence.report import load_experiments

FAULTS = ("reject", "timeout", "latency", "packet_loss")
WEAK = (Classification.FAIL_OPEN, Classification.STALE_GRANT)
UNDECIDED = (Classification.INCONCLUSIVE, Classification.INFRASTRUCTURE_FAILURE)


def verdict(experiment: Experiment) -> Classification:
    [result] = experiment.results
    return result.classification


def newest(experiments: Iterable[Experiment]) -> list[Experiment]:
    ordered = sorted(experiments, key=lambda e: e.started_at)
    return list({(e.scenario.source_id, e.scenario.fault.type): e for e in ordered}.values())


def reproduces(experiment: Experiment) -> bool:
    """Every warm trial agrees with the others, and so does every cold trial."""
    outcomes = {(t.cache_state, v.outcome) for t in experiment.trials for v in t.verdicts}
    return len(outcomes) == len({state for state, _ in outcomes})


def weaknesses(experiments: Iterable[Experiment]) -> set[str]:
    return {e.scenario.source_id for e in experiments if verdict(e) in WEAK}


def smallest_selection(experiments: list[Experiment]) -> tuple[tuple[str, ...], list[Experiment]]:
    """Find the fewest experiments, chosen by fault type, that still show every weakness."""
    everything = weaknesses(experiments)
    options = []
    for size in range(1, len(FAULTS) + 1):
        for faults in combinations(FAULTS, size):
            selected = [e for e in experiments if e.scenario.fault.type in faults]
            if weaknesses(selected) == everything:
                options.append((faults, selected))
    return min(options, key=lambda option: len(option[1]))


def share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "none"


def describe(title: str, experiments: list[Experiment], planted: dict[str, str]) -> list[str]:
    trials = [trial for e in experiments for trial in e.trials]
    found = [e for e in experiments if verdict(e) in WEAK]
    faults, selected = smallest_selection(experiments)
    rows = [("Experiments / trials", f"{len(experiments)} / {len(trials)}")]
    if planted:
        weak = [e for e in experiments if planted[e.scenario.source_id] in WEAK]
        secure = [e for e in experiments if planted[e.scenario.source_id] not in WEAK]
        correct = sum(verdict(e) == planted[e.scenario.source_id] for e in weak)
        rows += [
            ("Recall on planted weaknesses", share(correct, len(weak))),
            ("False positives", share(sum(verdict(e) in WEAK for e in secure), len(secure))),
        ]
    else:
        rows.append(("Scenarios with a confirmed weakness", str(len(weaknesses(experiments)))))
    selected_trials = sum(len(e.trials) for e in selected)
    rows += [
        ("Findings where all trials agree", share(sum(map(reproduces, found)), len(found))),
        (
            "Experiments without a verdict",
            share(sum(verdict(e) in UNDECIDED for e in experiments), len(experiments)),
        ),
        ("Mean time per trial", f"{sum(t.duration_seconds for t in trials) / len(trials):.0f} s"),
        (
            f"Experiments needed to show every weakness (only {', '.join(faults)})",
            f"{share(len(selected), len(experiments))}, {selected_trials} trials",
        ),
    ]
    return [f"### {title}", "", "| Metric | Result |", "|---|---|"] + [
        f"| {name} | {value} |" for name, value in rows
    ]


def main() -> None:
    planted = yaml.safe_load(Path("evaluation/planted.yaml").read_text(encoding="utf-8"))
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("reports")
    groups: dict[str, list[Experiment]] = {}
    for experiment in newest(load_experiments(folder)):
        group = "Sample application"
        if experiment.compose_file != DEFAULT_COMPOSE_FILE:
            group = Path(experiment.compose_file).parent.name
        groups.setdefault(group, []).append(experiment)
    for title, experiments in groups.items():
        known = planted if title == "Sample application" else {}
        print("\n".join(describe(title, experiments, known)), end="\n\n")
    versions = Counter(e.tool_version for group in groups.values() for e in group)
    print(f"FailFence versions: {', '.join(versions)}")


if __name__ == "__main__":
    main()
