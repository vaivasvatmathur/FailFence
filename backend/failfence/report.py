"""Writes the full evidence as JSON and a readable summary as Markdown."""

from pathlib import Path

from failfence.models import Experiment, Finding
from failfence.oracle import judge_access
from failfence.scenario import describe_fault


def write_report(experiment: Experiment, output: Path, scenario_path: Path) -> Path:
    directory = output / f"{experiment.scenario.id}-{experiment.experiment_id}"
    directory.mkdir(parents=True)
    (directory / "experiment.json").write_text(
        experiment.model_dump_json(indent=2), encoding="utf-8"
    )
    report = directory / "report.md"
    report.write_text(render_markdown(experiment, scenario_path), encoding="utf-8")
    return report


def render_markdown(experiment: Experiment, scenario_path: Path) -> str:
    scenario = experiment.scenario
    lines = [
        f"# {scenario.title}",
        "",
        f"- Experiment: `{experiment.experiment_id}` ({experiment.started_at.isoformat()})",
        f"- Scenario: `{scenario.id}`",
        f"- Fault: {describe_fault(scenario.fault)} on {scenario.dependency.service}",
        f"- Trials: {len(experiment.trials)}",
        "",
        "## Verdicts",
        "",
    ]
    lines += [f"- **{r.spec_id}: {r.classification}.** {r.reason}" for r in experiment.results]

    for finding in experiment.findings:
        lines += _render_finding(finding, scenario_path, experiment)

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
        if trial.error:
            lines.append(f"\nTrial {trial.trial_id} error: {trial.error}\n")
    return "\n".join(lines) + "\n"


def _render_finding(finding: Finding, scenario_path: Path, experiment: Experiment) -> list[str]:
    return [
        "",
        f"## Finding {finding.fingerprint}: {finding.title}",
        "",
        f"- Severity: **{finding.severity}**",
        f"- Affected service: `{finding.affected_service}`",
        f"- Failed dependency: `{finding.failed_dependency}`",
        f"- Fault: {finding.fault}",
        f"- Reproduced: {finding.reproduced}/{finding.trials} trials",
        f"- Intended policy: {finding.policy_rationale}",
        "",
        f"Evidence from trial `{finding.evidence_trial}`, request `{finding.probe}`:",
        "",
        f"1. Baseline: {finding.baseline_behaviour}",
        f"2. During the fault: {finding.fault_behaviour}",
        f"3. After recovery: {finding.recovery_behaviour}",
        "",
        "### Reproduce",
        "",
        "```",
        f'python -m failfence run "{scenario_path.as_posix()}" '
        f"--fault {experiment.scenario.fault.type} --trials {len(experiment.trials)}",
        "```",
        "",
        "### Remediation",
        "",
        finding.remediation,
    ]
