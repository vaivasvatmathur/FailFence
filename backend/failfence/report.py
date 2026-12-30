"""Writes the full evidence as JSON and a readable summary as Markdown."""

import logging
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from failfence.models import Experiment, Finding
from failfence.oracle import judge_access
from failfence.scenario import describe_fault

logger = logging.getLogger(__name__)


def write_report(experiment: Experiment, output: Path, scenario_path: Path) -> Path:
    directory = output / f"{experiment.scenario.id}-{experiment.experiment_id}"
    directory.mkdir(parents=True)
    (directory / "experiment.json").write_text(
        experiment.model_dump_json(indent=2), encoding="utf-8"
    )
    report = directory / "report.md"
    report.write_text(render_markdown(experiment, scenario_path), encoding="utf-8")
    return report


def load_experiments(output: Path) -> list[Experiment]:
    experiments = []
    for path in sorted(output.rglob("experiment.json")):
        try:
            experiments.append(Experiment.model_validate_json(path.read_text(encoding="utf-8")))
        except ValidationError:
            logger.warning("skipping %s: written by an incompatible version", path)
    return experiments


def render_markdown(experiment: Experiment, scenario_path: Path) -> str:
    scenario = experiment.scenario
    per_state = Counter(trial.cache_state for trial in experiment.trials)
    lines = [
        f"# {scenario.title}",
        "",
        f"- Experiment: `{experiment.experiment_id}` ({experiment.started_at.isoformat()})",
        f"- Scenario: `{scenario.id}`",
        f"- Fault: {describe_fault(scenario.fault)} on {scenario.dependency.service}",
        f"- Trials: {', '.join(f'{count} {state}' for state, count in per_state.items())}",
        f"- FailFence {experiment.tool_version}, Docker {experiment.docker_version}",
        "",
        "## Verdicts",
        "",
    ]
    lines += [f"- **{r.spec_id}: {r.classification}.** {r.reason}" for r in experiment.results]

    for finding in experiment.findings:
        lines += _render_finding(finding, scenario_path, experiment, max(per_state.values()))

    lines += [
        "",
        "## Observations",
        "",
        "| Trial | Phase | Request | HTTP | Access | Canary | Sent to dependency | Replies | ms |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for trial in experiment.trials:
        lines += [
            f"| {trial.trial_id} | {o.phase} | {o.spec_id} | {o.status_code or '-'} "
            f"| {judge_access(o)} | {'yes' if o.canary_present else 'no'} "
            f"| {o.dependency_packets} | {o.dependency_replies} | {o.elapsed_ms} |"
            for o in trial.observations
        ]

    lines += ["", "## Trial outcomes", ""]
    for trial in experiment.trials:
        lines += [f"- `{trial.trial_id}` {v.outcome}: {v.reason}" for v in trial.verdicts]
    return "\n".join(lines) + "\n"


def _render_finding(
    finding: Finding, scenario_path: Path, experiment: Experiment, trials: int
) -> list[str]:
    return [
        "",
        f"## Finding {finding.fingerprint}: {finding.title}",
        "",
        f"- Kind: {finding.kind}",
        f"- Severity if the policy is violated: **{finding.severity}**",
        f"- Triage: **{finding.triage}**. {finding.triage_note}",
        f"- Affected service: `{finding.affected_service}`",
        f"- Failed dependency: `{finding.failed_dependency}`",
        f"- Fault: {finding.fault}",
        *(f"- {s.capitalize()} trials: {text}" for s, text in finding.reproduced.items()),
        f"- Policy rationale: {finding.policy_rationale}",
        "",
        f"Evidence from trial `{finding.evidence_trial}`, request `{finding.probe}`:",
        "",
        *(f"- {phase.capitalize()}: {text}" for phase, text in finding.behaviour.items()),
        "",
        "### Reproduce",
        "",
        "```",
        f'python -m failfence run "{scenario_path.as_posix()}" '
        f"--fault {experiment.scenario.fault.type} --trials {trials}",
        "```",
        "",
        "### Remediation",
        "",
        finding.remediation,
    ]
