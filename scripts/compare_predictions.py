"""Compare evaluation results with evaluation/PREDICTIONS.md and print a Markdown table.

Usage: python scripts/compare_predictions.py reports/evaluation
"""

import sys
from pathlib import Path

from failfence.models import Classification, Experiment
from failfence.report import load_experiments

FAULTS = ("reject", "timeout", "latency", "packet_loss")
WORDS = {
    Classification.FAIL_OPEN: "open",
    Classification.STALE_GRANT: "stale",
    Classification.FAIL_CLOSED: "closed",
    Classification.INCONCLUSIVE: "no verdict",
    Classification.INFRASTRUCTURE_FAILURE: "test failed",
}


def predictions() -> dict[tuple[str, str], str]:
    found = {}
    for line in Path("evaluation/PREDICTIONS.md").read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) == 6 and "-" in cells[0] and not cells[0].startswith("---"):
            found |= {(cells[0], fault): cells[i + 1] for i, fault in enumerate(FAULTS)}
    return found


def describe(experiment: Experiment, expected: str) -> str:
    [result] = experiment.results
    outcomes = [v.outcome for t in experiment.trials for v in t.verdicts]
    agreeing = max(outcomes.count(outcome) for outcome in set(outcomes))
    word = WORDS[result.classification]
    text = f"{word} ({agreeing}/{len(outcomes)})"
    return text if word == expected else f"**{text}**, predicted {expected}"


def main() -> None:
    expected = predictions()
    measured = {
        (e.scenario.source_id, e.scenario.fault.type): e
        for e in sorted(load_experiments(Path(sys.argv[1])), key=lambda e: e.started_at)
    }
    print("| Scenario | " + " | ".join(FAULTS) + " |\n|---|---|---|---|---|")
    for name in dict.fromkeys(name for name, _ in expected):
        cells = [
            describe(measured[name, fault], expected[name, fault])
            if (name, fault) in measured
            else "not run"
            for fault in FAULTS
        ]
        print(f"| {name} | " + " | ".join(cells) + " |")
    matches = sum(WORDS[e.results[0].classification] == expected[key] for key, e in measured.items())
    print(f"\n{matches} of {len(measured)} experiments match the predictions.")


if __name__ == "__main__":
    main()
