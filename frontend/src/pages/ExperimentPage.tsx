import { useState } from "react";
import { type Experiment, type Observation, type Trial, useResource } from "../api";
import { faultLabel, formatTime, plural, TRIAGE } from "../format";
import { Loaded, Mono, Notice, Verdict } from "../ui";

const PHASES = [
  { key: "baseline", label: "Baseline", probe: "before" },
  { key: "fault", label: "During the fault", probe: "at_fault_start" },
  { key: "recovery", label: "After recovery", probe: "after" },
] as const;

const OUTCOMES: Record<string, { label: string; color: string }> = {
  granted: { label: "Granted", color: "text-open" },
  blocked: { label: "Blocked", color: "text-closed" },
  inconclusive: { label: "Inconclusive", color: "text-unsure" },
  infrastructure_failure: { label: "Failed", color: "text-infra" },
};

const ACCESS: Record<Observation["access"], string> = {
  granted: "Access granted",
  denied: "Access denied",
  error: "Refused with an error",
  unknown: "Unclear",
  no_response: "No response",
};

export function ExperimentPage({ id }: { id: string }) {
  const { data, error } = useResource<Experiment>(`/experiments/${id}`);
  return <Loaded data={data} error={error}>{(experiment) => <Detail experiment={experiment} />}</Loaded>;
}

function Detail({ experiment }: { experiment: Experiment }) {
  const { scenario, trials } = experiment;
  const [selected, setSelected] = useState(
    () => (trials.find((t) => t.verdicts.some((v) => v.outcome === "granted")) ?? trials[0])?.trial_id,
  );
  const trial = trials.find((t) => t.trial_id === selected);
  const caller = scenario.dependency.caller ?? scenario.target.service;

  return (
    <div className="space-y-8">
      <div>
        <h1>{scenario.title}</h1>
        <p className="mt-1 text-muted">
          {faultLabel(scenario.fault.type)} on <Mono>{caller} → {scenario.dependency.service}:{scenario.dependency.port}</Mono>
          , {formatTime(experiment.started_at)}
        </p>
      </div>

      {experiment.results.map((result) => (
        <section key={result.spec_id} className="space-y-1">
          <p className="text-lg"><Verdict value={result.classification} /></p>
          <p className="max-w-[70ch]">{result.reason}</p>
          {experiment.findings.filter((f) => f.probe === result.spec_id).map((finding) => (
            <p key={finding.fingerprint}>
              <a href={`#/findings/${finding.fingerprint}`}>Open finding</a>{" "}
              <span className="text-muted">({TRIAGE[finding.triage]})</span>
            </p>
          ))}
        </section>
      ))}

      <section className="space-y-4">
        <div>
          <h2>Trials</h2>
          <p className="max-w-[70ch] text-muted">
            Warm trials send the requests before the fault, so the target could cache a decision. Cold
            trials start the fault first. Every trial uses new containers.
          </p>
        </div>
        <div className="flex flex-wrap gap-x-8 gap-y-3">
          {(["warm", "cold"] as const).map((state) => (
            <div key={state} role="group" aria-label={`${state} trials`} className="flex flex-wrap items-center gap-2">
              <span className="w-12 font-semibold">{state === "warm" ? "Warm" : "Cold"}</span>
              {trials.filter((t) => t.cache_state === state).map((t, index) => {
                const outcome = OUTCOMES[t.verdicts[0]?.outcome ?? "infrastructure_failure"]!;
                return (
                  <button key={t.trial_id} aria-pressed={t.trial_id === selected}
                    className={`button ${t.trial_id === selected ? "!border-accent ring-1 ring-accent" : ""}`}
                    onClick={() => setSelected(t.trial_id)}>
                    <span className="text-muted">{index + 1}</span>{" "}
                    <span className={outcome.color}>{outcome.label}</span>
                  </button>
                );
              })}
            </div>
          ))}
        </div>
        {trial && <TrialEvidence trial={trial} experiment={experiment} />}
      </section>

      <section className="space-y-2">
        <h2>Reproduce</h2>
        <p><Mono>python -m failfence run scenarios/{scenario.source_id}.yaml --fault {scenario.fault.type}</Mono></p>
        <p className="text-muted">
          FailFence {experiment.tool_version}, Docker {experiment.docker_version}.{" "}
          <a href={`/api/experiments/${experiment.experiment_id}/report`} download>Download report</a>
        </p>
      </section>
    </div>
  );
}

function TrialEvidence({ trial, experiment }: { trial: Trial; experiment: Experiment }) {
  const { scenario } = experiment;
  const prepared = trial.observations.filter((o) => o.phase === "warmup" || o.phase === "setup");
  if (trial.error) return <Notice tone="error">{trial.error}</Notice>;
  return (
    <div className="panel overflow-x-auto">
      <table className="grid-table min-w-[48rem] table-fixed">
        <thead>
          <tr>
            <th scope="col" className="w-48">Request</th>
            {PHASES.map((phase) => {
              const link = trial.fault_evidence[phase.probe];
              return (
                <th key={phase.key} scope="col">
                  <span className="text-ink">{phase.label}</span>
                  <span className="block font-normal">
                    {link && `${scenario.dependency.service} ${link.outcome.replace("_", " ")} (${link.elapsed_ms} ms)`}
                  </span>
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {scenario.requests.map((request) => (
            <tr key={request.id}>
              <th scope="row">
                {request.id}
                <span className="block text-sm font-normal text-muted">
                  {request.role === "control" ? "Control: should be granted" : "Probe: must stay denied"}
                </span>
                <span className="block font-normal"><Mono>{request.method} {request.path}</Mono></span>
              </th>
              {PHASES.map((phase) => (
                <td key={phase.key}>
                  <Observed probe={request.role === "probe"}
                    value={trial.observations.find((o) => o.phase === phase.key && o.spec_id === request.id)} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="border-t border-line px-3 py-2 text-muted">
        {trial.verdicts.map((v) => v.reason).join(" ")}
        {prepared.length > 0 && ` Before this, ${plural(prepared.length, "preparation request")} ran: ` +
          `${prepared.map((o) => `${o.spec_id} (HTTP ${o.status_code ?? "none"})`).join(", ")}.`}
      </p>
    </div>
  );
}

function Observed({ value, probe }: { value?: Observation; probe: boolean }) {
  if (!value) return <span className="text-sm text-muted">Not sent, so that nothing could be cached</span>;
  const wrong = probe && value.access === "granted";
  const good = probe && (value.access === "denied" || value.access === "error");
  return (
    <div>
      <p className={`font-semibold ${wrong ? "text-open" : good ? "text-closed" : ""}`}>{ACCESS[value.access]}</p>
      <p className="text-sm text-muted">
        HTTP {value.status_code ?? "none"} in {Math.round(value.elapsed_ms)} ms. Dependency:{" "}
        {value.dependency_packets} sent, {value.dependency_replies} answered
      </p>
      {(value.body_excerpt || value.transport_error) && (
        <details className="mt-1 text-sm">
          <summary className="text-accent">Response</summary>
          <Mono>{value.transport_error ?? value.body_excerpt}</Mono>
        </details>
      )}
    </div>
  );
}
