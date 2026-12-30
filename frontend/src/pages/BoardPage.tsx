import { useMemo, useState } from "react";
import {
  type ExperimentSummary, type FaultType, isActive, type Job, post, type RunRequest,
  type ScenarioFile, type TargetService, type TargetSummary, useResource,
} from "../api";
import { FAULTS, plural } from "../format";
import { TargetPicker } from "../TargetPicker";
import { Loaded, Mono, Notice, Verdict } from "../ui";

const connection = ({ dependency, target }: ScenarioFile) =>
  `${dependency.caller ?? target.service} → ${dependency.service}:${dependency.port}`;

export function BoardPage({ target, version, jobs, onStarted }: {
  target?: string;
  version: number;
  jobs: Job[];
  onStarted: () => void;
}) {
  const experiments = useResource<ExperimentSummary[]>("/experiments", version);
  return (
    <TargetPicker page="board" selected={target}>
      {(current) => (
        <Loaded data={experiments.data} error={experiments.error}>
          {(history) => (
            <Board key={current.name} target={current} busy={jobs.some(isActive)} onStarted={onStarted}
              history={history.filter((experiment) => experiment.target === current.name)} />
          )}
        </Loaded>
      )}
    </TargetPicker>
  );
}

/** The services that every trial starts for this target. */
function Services({ target }: { target: TargetSummary }) {
  const { data, error } = useResource<TargetService[]>(`/targets/${target.name}/services`);
  return (
    <details className="panel px-4 py-3">
      <summary>
        Services of <strong>{target.name}</strong>{" "}
        <span className="text-muted">({data ? plural(data.length, "container") + " per trial" : target.compose_file})</span>
      </summary>
      <div className="mt-3">
        <Loaded data={data} error={error}>
          {(services) => (
            <>
              <dl className="grid gap-x-6 gap-y-1 sm:grid-cols-[12rem_1fr]">
                {services.map((service) => (
                  <div key={service.name} className="contents">
                    <dt className="font-semibold">{service.name}</dt>
                    <dd><Mono>{service.image}</Mono> {service.published && <span className="text-muted">receives the requests</span>}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-2 text-muted">Defined in <Mono>{target.compose_file}</Mono></p>
            </>
          )}
        </Loaded>
      </div>
    </details>
  );
}

function Board({ target, history, busy, onStarted }: {
  target: TargetSummary;
  history: ExperimentSummary[];
  busy: boolean;
  onStarted: () => void;
}) {
  const files = target.scenarios;
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [faults, setFaults] = useState<Set<FaultType>>(new Set(["reject", "timeout"]));
  const [trials, setTrials] = useState(2);
  const [error, setError] = useState<string>();

  // The history is sorted newest first, so the first match is the latest result.
  const latest = useMemo(() => {
    const found = new Map<string, ExperimentSummary>();
    for (const experiment of history) {
      const key = `${experiment.source_id}/${experiment.fault}`;
      if (!found.has(key)) found.set(key, experiment);
    }
    return found;
  }, [history]);

  const groups = useMemo(() => {
    const byConnection = new Map<string, ScenarioFile[]>();
    for (const file of files) {
      byConnection.set(connection(file), [...(byConnection.get(connection(file)) ?? []), file]);
    }
    return [...byConnection];
  }, [files]);

  const toggle = <T,>(set: Set<T>, value: T) => {
    const next = new Set(set);
    if (!next.delete(value)) next.add(value);
    return next;
  };

  const planned = files
    .filter((file) => chosen.has(file.id))
    .flatMap((file) => file.faults.filter((fault) => faults.has(fault.type))).length;

  const run = () => {
    const request: RunRequest = { scenarios: [...chosen], faults: [...faults], trials, parallel: 6 };
    setError(undefined);
    post("/runs", request).then(
      () => { setChosen(new Set()); onStarted(); },
      (problem: Error) => setError(problem.message),
    );
  };

  const verdicts = [...latest.values()].flatMap((experiment) => experiment.results);
  const count = (...kinds: string[]) => verdicts.filter((v) => kinds.includes(v.classification)).length;

  return (
    <div className="space-y-6">
      <div>
        <h1>What happens when a security dependency fails?</h1>
        <p className="mt-1 text-muted">
          {verdicts.length === 0
            ? "No results yet. Select scenarios below and run them."
            : `Latest results: ${count("confirmed_fail_open", "confirmed_stale_grant")} show a weakness, ` +
              `${count("expected_fail_closed")} stayed closed, ` +
              `${count("inconclusive", "infrastructure_failure")} gave no verdict.`}
        </p>
      </div>

      <Services target={target} />

      <div className="panel overflow-x-auto">
        <table className="grid-table min-w-[52rem]">
          <thead>
            <tr>
              <th scope="col">
                <label className="inline-flex items-center gap-3">
                  <input type="checkbox" checked={chosen.size === files.length}
                    ref={(box) => { if (box) box.indeterminate = chosen.size > 0 && chosen.size < files.length; }}
                    onChange={() => setChosen(chosen.size === files.length ? new Set() : new Set(files.map((f) => f.id)))} />
                  Scenario
                </label>
              </th>
              {FAULTS.map((fault) => (
                <th key={fault.type} scope="col" className="w-36">
                  <label className="inline-flex items-center gap-2">
                    <input type="checkbox" checked={faults.has(fault.type)}
                      onChange={() => setFaults(toggle(faults, fault.type))} />
                    {fault.label}
                  </label>
                </th>
              ))}
            </tr>
          </thead>
          {groups.map(([name, members]) => (
            <tbody key={name}>
              <tr>
                <th scope="rowgroup" colSpan={5} className="bg-page !py-2"><Mono>{name}</Mono></th>
              </tr>
              {members.map((file) => (
                <tr key={file.id}>
                  <th scope="row" className="!font-normal">
                    <label className="flex gap-3">
                      <input type="checkbox" className="mt-1 shrink-0" checked={chosen.has(file.id)}
                        onChange={() => setChosen(toggle(chosen, file.id))} />
                      <span>
                        {file.title}
                        <span className="block text-sm text-muted"><Mono>{file.id}</Mono></span>
                      </span>
                    </label>
                  </th>
                  {FAULTS.map(({ type }) => (
                    <td key={type}>
                      <Cell offered={file.faults.some((f) => f.type === type)} result={latest.get(`${file.id}/${type}`)} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          ))}
        </table>
      </div>

      <div className="panel sticky bottom-4 flex flex-wrap items-center gap-x-6 gap-y-3 px-4 py-3 shadow-sm">
        <label className="flex items-center gap-2">
          Trials per cache state
          <input type="number" min={1} max={10} value={trials} className="field w-16"
            onChange={(event) => setTrials(Math.min(10, Math.max(1, event.target.valueAsNumber || 1)))} />
        </label>
        <p className="text-muted">
          {planned
            ? `${plural(planned, "experiment")}, ${plural(planned * trials * 2, "trial")} in new containers`
            : "Select at least one scenario and a fault it supports"}
        </p>
        <button className="button button-primary ml-auto" disabled={!planned} onClick={run}>
          {busy ? "Add to queue" : "Run experiments"}
        </button>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
    </div>
  );
}

function Cell({ offered, result }: { offered: boolean; result?: ExperimentSummary }) {
  if (!result) return <span className="text-sm text-muted">{offered ? "Not run" : "Not in scenario"}</span>;
  return (
    <a href={`#/experiments/${result.experiment_id}`} className="block">
      {result.results.map((probe) => <Verdict key={probe.spec_id} value={probe.classification} />)}
    </a>
  );
}
