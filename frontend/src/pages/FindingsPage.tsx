import { type FormEvent, useState } from "react";
import { post, type TrackedFinding, type TriageRequest, useResource } from "../api";
import { faultLabel, formatTime, plural, TRIAGE, VERDICTS } from "../format";
import { Loaded, Mono, Notice, Verdict } from "../ui";

const SEVERITIES = ["critical", "high", "medium", "low"];

export function FindingsPage({ selected, version }: { selected?: string; version: number }) {
  const { data, error, reload } = useResource<TrackedFinding[]>("/findings", version);
  return (
    <Loaded data={data} error={error}>
      {(findings) => {
        if (selected) {
          const entry = findings.find((f) => f.finding.fingerprint === selected);
          return entry
            ? <FindingDetail key={selected} entry={entry} onTriaged={reload} />
            : <Notice tone="error">There is no finding {selected}.</Notice>;
        }
        const sorted = findings.toSorted(
          (a, b) => SEVERITIES.indexOf(a.finding.severity) - SEVERITIES.indexOf(b.finding.severity),
        );
        const open = sorted.filter((f) => f.is_open);
        const reviewed = sorted.filter((f) => !f.is_open);
        return (
          <div className="space-y-8">
            <h1>Findings</h1>
            {findings.length === 0 && <Notice>No findings yet. Run scenarios from the board.</Notice>}
            {open.length > 0 && <FindingList title={`Open (${open.length})`} entries={open} />}
            {reviewed.length > 0 && <FindingList title={`Reviewed (${reviewed.length})`} entries={reviewed} />}
          </div>
        );
      }}
    </Loaded>
  );
}

function FindingList({ title, entries }: { title: string; entries: TrackedFinding[] }) {
  return (
    <section className="space-y-3">
      <h2>{title}</h2>
      <ul className="panel divide-y divide-line">
        {entries.map(({ finding, experiments, last_seen }) => (
          <li key={finding.fingerprint} className="grid gap-x-6 gap-y-1 px-4 py-3 sm:grid-cols-[1fr_auto]">
            <div>
              <a href={`#/findings/${finding.fingerprint}`} className="font-semibold">{finding.title}</a>
              <p className="text-sm text-muted">
                {experiments[0]?.target && `${experiments[0].target}, `}<Mono>{experiments[0]?.source_id}</Mono>, shown by {plural(experiments.length, "experiment")}, last on{" "}
                {formatTime(last_seen)}
              </p>
            </div>
            <div className="sm:text-right">
              <Verdict value={finding.kind} />
              <p className="text-sm text-muted">{finding.severity} severity, {TRIAGE[finding.triage]?.toLowerCase()}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function FindingDetail({ entry, onTriaged }: { entry: TrackedFinding; onTriaged: () => void }) {
  const { finding, experiments } = entry;
  const latest = experiments[0];
  const facts: [string, string][] = [
    ["Severity", finding.severity],
    ["Affected service", finding.affected_service],
    ["Failed dependency", finding.failed_dependency],
    ["Fault", finding.fault],
    ["Warm trials", finding.reproduced.warm ?? "none"],
    ["Cold trials", finding.reproduced.cold ?? "none"],
    ["Intended policy", finding.policy_rationale],
  ];
  const phases = [["baseline", "Before"], ["fault", "During"], ["recovery", "After"]] as const;
  return (
    <div className="space-y-8">
      <div>
        <p><a href="#/findings">All findings</a></p>
        <h1 className="mt-2">{finding.title}</h1>
        <p className="mt-1"><Verdict value={finding.kind} /></p>
      </div>

      <div className="grid items-start gap-8 lg:grid-cols-[1fr_20rem]">
        <div className="min-w-0 space-y-8">
          <dl className="grid gap-x-6 gap-y-2 sm:grid-cols-[10rem_1fr]">
            {facts.map(([name, value]) => (
              <div key={name} className="contents">
                <dt className="text-muted">{name}</dt><dd>{value}</dd>
              </div>
            ))}
          </dl>

          <section className="space-y-2">
            <h2>Evidence</h2>
            <p className="text-muted">Request <Mono>{finding.probe}</Mono> in trial <Mono>{finding.evidence_trial}</Mono></p>
            <dl className="panel divide-y divide-line">
              {phases.map(([phase, label]) => finding.behaviour[phase] && (
                <div key={phase} className="grid gap-x-4 px-4 py-2 sm:grid-cols-[5rem_1fr]">
                  <dt className="font-semibold">{label}</dt>
                  <dd className={phase === "fault" ? "text-open" : ""}>{finding.behaviour[phase]}</dd>
                </div>
              ))}
            </dl>
          </section>

          {latest && (
            <section className="space-y-2">
              <h2>Steps to reproduce</h2>
              <ol className="list-decimal space-y-2 pl-5">
                <li>Start Docker, and open a terminal in the FailFence folder with its Python environment active.</li>
                <li>
                  Run this command. It starts new containers and applies the fault only there.
                  <pre className="panel mt-1 overflow-x-auto px-3 py-2 font-mono text-sm"><code>{latest.reproduce}</code></pre>
                </li>
                <li>
                  Check the verdict for <Mono>{finding.probe}</Mono>. It should be{" "}
                  <strong>{VERDICTS[finding.kind].label}</strong>: denied normally, but granted during the fault.
                </li>
              </ol>
            </section>
          )}

          <section className="space-y-2">
            <h2>Remediation</h2>
            <p className="max-w-[70ch]">{finding.remediation}</p>
          </section>

          <section className="space-y-2">
            <h2>Shown by</h2>
            <ul className="space-y-1">
              {experiments.map((e) => (
                <li key={e.experiment_id}>
                  <a href={`#/experiments/${e.experiment_id}`}>{faultLabel(e.fault)}</a>{" "}
                  <span className="text-muted">{formatTime(e.started_at)}</span>
                </li>
              ))}
            </ul>
          </section>
        </div>
        <TriagePanel entry={entry} onTriaged={onTriaged} />
      </div>
    </div>
  );
}

function TriagePanel({ entry, onTriaged }: { entry: TrackedFinding; onTriaged: () => void }) {
  const { finding } = entry;
  const [decision, setDecision] = useState<TriageRequest["decision"]>("confirmed");
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const values = new FormData(form);
    const request: TriageRequest = {
      decision,
      reason: String(values.get("reason")),
      reviewer: String(values.get("reviewer")),
      expires_on: decision === "accepted_risk" ? String(values.get("expires_on")) : null,
    };
    setError(undefined);
    setSaving(true);
    post(`/findings/${finding.fingerprint}/triage`, request)
      .then(() => { form.reset(); onTriaged(); }, (problem: Error) => setError(problem.message))
      .finally(() => setSaving(false));
  };

  return (
    <aside className="panel space-y-4 p-4">
      <div>
        <h2>{TRIAGE[finding.triage]}</h2>
        <p className="text-muted">{finding.triage_note}</p>
      </div>
      {finding.triage !== "allowed_by_policy" && (
        <form onSubmit={submit} className="space-y-3 border-t border-line pt-4">
          <label className="block">
            Decision
            <select className="field mt-1 w-full" value={decision}
              onChange={(event) => setDecision(event.target.value as TriageRequest["decision"])}>
              <option value="confirmed">Confirm as a vulnerability</option>
              <option value="accepted_risk">Accept the risk for now</option>
              <option value="false_positive">Mark as false positive</option>
            </select>
          </label>
          {decision === "accepted_risk" && (
            <label className="block">
              Accepted until
              <input type="date" name="expires_on" required className="field mt-1 w-full" />
            </label>
          )}
          <label className="block">
            Reason
            <textarea name="reason" required rows={3} className="field mt-1 w-full" />
          </label>
          <label className="block">
            Reviewer
            <input name="reviewer" required autoComplete="name" className="field mt-1 w-full" />
          </label>
          {error && <p role="alert" className="text-open">{error}</p>}
          <button className="button button-primary w-full" disabled={saving}>Save decision</button>
          <p className="text-sm text-muted">Saved to triage.yaml, which you can review in version control.</p>
        </form>
      )}
    </aside>
  );
}
