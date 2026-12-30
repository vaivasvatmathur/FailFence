import { useState } from "react";
import { type Classification, type ExperimentSummary, useResource } from "../api";
import { faultLabel, formatTime, VERDICTS } from "../format";
import { Loaded, Mono, Notice, Verdict } from "../ui";

export function HistoryPage({ version }: { version: number }) {
  const { data, error } = useResource<ExperimentSummary[]>("/experiments", version);
  const [filter, setFilter] = useState<Classification | "">("");
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1>Experiment history</h1>
        <label className="flex items-center gap-2">
          Verdict
          <select className="field" value={filter}
            onChange={(event) => setFilter(event.target.value as Classification | "")}>
            <option value="">All</option>
            {Object.entries(VERDICTS).map(([value, { label }]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
        </label>
      </div>
      <Loaded data={data} error={error}>
        {(experiments) => {
          const shown = experiments.filter(
            (e) => !filter || e.results.some((r) => r.classification === filter),
          );
          if (!shown.length) {
            return <Notice>{filter ? "No experiment has this verdict." : "No experiments yet. Run some from the board."}</Notice>;
          }
          return (
            <div className="panel overflow-x-auto">
              <table className="grid-table min-w-[50rem]">
                <thead>
                  <tr>
                    <th scope="col">Scenario</th><th scope="col">Target</th><th scope="col">Fault</th><th scope="col">Verdict</th>
                    <th scope="col">Trials</th><th scope="col">Started</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((e) => (
                    <tr key={e.experiment_id}>
                      <td><a href={`#/experiments/${e.experiment_id}`}><Mono>{e.source_id}</Mono></a></td>
                      <td>{e.target ?? "Not available"}</td>
                      <td>{faultLabel(e.fault)}</td>
                      <td>{e.results.map((r) => <Verdict key={r.spec_id} value={r.classification} />)}</td>
                      <td className="tabular-nums">{e.trials.warm} warm, {e.trials.cold} cold</td>
                      <td className="whitespace-nowrap tabular-nums">{formatTime(e.started_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }}
      </Loaded>
    </div>
  );
}
