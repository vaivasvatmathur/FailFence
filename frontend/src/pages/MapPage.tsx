import { useState } from "react";
import { type Edge, type GraphSnapshot, isActive, type Job, post, useResource } from "../api";
import { formatTime, plural } from "../format";
import { TargetPicker } from "../TargetPicker";
import { Loaded, Mono, Notice } from "../ui";

const BOX = { width: 160, height: 46 };
const GAP = { x: 130, y: 48 };
const MARGIN = 16;
const SIDE_REACH = 80;

const edgeName = (edge: { caller: string; service: string; port: number }) =>
  `${edge.caller} → ${edge.service}:${edge.port}`;

const STATES = {
  tested: { color: "var(--closed)", dash: undefined, label: "Used and fault-tested" },
  untested: { color: "var(--open)", dash: undefined, label: "Used but not tested" },
  unobserved: { color: "var(--infra)", dash: "6 5", label: "Configured but not seen" },
};
const stateOf = (edge: Edge): keyof typeof STATES =>
  !edge.observed_in?.length ? "unobserved" : edge.tested_by?.length ? "tested" : "untested";

interface MapProps { version: number; jobs: Job[]; onStarted: () => void }

export function MapPage({ target, ...props }: MapProps & { target?: string }) {
  return (
    <TargetPicker page="map" selected={target}>
      {(current) => <TargetMap key={current.name} target={current.name} {...props} />}
    </TargetPicker>
  );
}

function TargetMap({ target, version, jobs, onStarted }: MapProps & { target: string }) {
  const { data, error } = useResource<GraphSnapshot | null>(`/targets/${target}/graph`, version);
  const [problem, setProblem] = useState<string>();
  const discover = () => {
    setProblem(undefined);
    post(`/targets/${target}/graph`).then(onStarted, (failure: Error) => setProblem(failure.message));
  };
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1>Service map</h1>
          <p className="mt-1 text-muted">
            {data ? `Discovered ${formatTime(data.created_at)} from ${plural(data.graph.traces.length, "request")}`
              : "Which services take part in each request"}
          </p>
        </div>
        <button className="button" onClick={discover} disabled={jobs.some(isActive)}>
          {data ? "Discover again" : "Discover dependencies"}
        </button>
      </div>
      {problem && <Notice tone="error">{problem}</Notice>}
      <Loaded data={data} error={error}>
        {(snapshot) => snapshot ? <Graph snapshot={snapshot} />
          : <Notice>Nothing discovered yet. Discovery replays every scenario without faults and watches the network.</Notice>}
      </Loaded>
    </div>
  );
}

function Graph({ snapshot }: { snapshot: GraphSnapshot }) {
  const { graph } = snapshot;
  const [chosen, setChosen] = useState("");
  const trace = graph.traces.find((t) => `${t.scenario_id}/${t.request_id}` === chosen);
  const steps = new Map(trace?.hops.map((hop, index) => [edgeName(hop), index + 1]));

  const columns = [["client"], ...snapshot.columns];
  const tallest = Math.max(...columns.map((column) => column.length));
  const bodyHeight = tallest * BOX.height + (tallest - 1) * GAP.y;
  const place = new Map(columns.flatMap((column, x) => column.map((service, y) => {
    const height = column.length * BOX.height + (column.length - 1) * GAP.y;
    return [service, {
      x: MARGIN + x * (BOX.width + GAP.x),
      y: MARGIN + (bodyHeight - height) / 2 + y * (BOX.height + GAP.y),
    }] as const;
  })));
  const width = 2 * MARGIN + columns.length * BOX.width + (columns.length - 1) * GAP.x + SIDE_REACH;
  const height = 2 * MARGIN + bodyHeight;

  const lines = [
    ...graph.entry_points.map((entry) => ({ from: "client", to: entry, label: "HTTP", state: undefined, step: undefined as number | undefined })),
    ...graph.edges.map((edge) => ({
      from: edge.caller, to: edge.service, label: String(edge.port), state: stateOf(edge), step: steps.get(edgeName(edge)),
    })),
  ];

  return (
    <div className="space-y-6">
      <label className="flex flex-wrap items-center gap-2">
        Follow a request
        <select className="field max-w-full" value={chosen} onChange={(event) => setChosen(event.target.value)}>
          <option value="">Show all connections</option>
          {[...new Set(graph.traces.map((t) => t.scenario_id))].map((scenario) => (
            <optgroup key={scenario} label={scenario}>
              {graph.traces.filter((t) => t.scenario_id === scenario).map((t) => (
                <option key={t.request_id} value={`${scenario}/${t.request_id}`}>
                  {t.request_id} ({t.method} {t.path}, HTTP {t.status_code ?? "none"})
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </label>

      <div className="panel overflow-x-auto p-4">
        <svg viewBox={`0 0 ${width} ${height}`} className="min-w-[40rem]" role="img"
          aria-label={trace ? `Path of ${trace.request_id}` : "Service graph; the table below lists all connections"}>
          <defs>
            {[...Object.entries(STATES).map(([name, s]) => [name, s.color] as const), ["plain", "var(--muted)"] as const].map(([name, color]) => (
              <marker key={name} id={`arrow-${name}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0 0L10 5L0 10z" fill={color} />
              </marker>
            ))}
          </defs>
          {lines.map((line) => {
            const from = place.get(line.from), to = place.get(line.to);
            if (!from || !to) return null;
            const { path, x, y } = connect(from, to);
            const style = line.state && STATES[line.state];
            const faded = trace && line.state && !line.step;
            return (
              <g key={`${line.from}-${line.to}-${line.label}`} opacity={faded ? 0.18 : 1}>
                <path d={path} fill="none" stroke={style?.color ?? "var(--muted)"} strokeWidth={line.step ? 3 : 2}
                  strokeDasharray={style?.dash} markerEnd={`url(#arrow-${line.state ?? "plain"})`} />
                <text x={x} y={y} textAnchor="middle" fontSize="12" fill="var(--ink)" stroke="var(--panel)"
                  strokeWidth="6" paintOrder="stroke">
                  {line.step ? `step ${line.step}` : line.label}
                </text>
              </g>
            );
          })}
          {[...place].map(([service, { x, y }]) => (
            <g key={service}>
              <rect x={x} y={y} width={BOX.width} height={BOX.height} rx="5" fill="var(--page)"
                stroke={graph.entry_points.includes(service) ? "var(--accent)" : "var(--muted)"} strokeWidth="1.5" />
              <text x={x + BOX.width / 2} y={y + BOX.height / 2 + 5} textAnchor="middle" fontSize="14"
                fontWeight="600" fill="var(--ink)">{service}</text>
            </g>
          ))}
        </svg>
        <ul className="mt-4 flex flex-wrap gap-x-6 gap-y-1 text-sm">
          {Object.entries(STATES).map(([name, state]) => (
            <li key={name} className="flex items-center gap-2">
              <svg width="28" height="4" aria-hidden="true">
                <path d="M0 2h28" stroke={state.color} strokeWidth="2" strokeDasharray={state.dash} />
              </svg>
              {state.label}
            </li>
          ))}
        </ul>
      </div>

      <div className="panel overflow-x-auto">
        <table className="grid-table min-w-[44rem]">
          <thead>
            <tr>
              <th scope="col">Connection</th><th scope="col">Configured by</th>
              <th scope="col">Used by</th><th scope="col">Tested by</th>
            </tr>
          </thead>
          <tbody>
            {graph.edges.map((edge) => (
              <tr key={edgeName(edge)}>
                <td><Mono>{edgeName(edge)}</Mono></td>
                <td>{edge.configured_by?.length ? <Mono>{edge.configured_by.join(", ")}</Mono> : "Not found in configuration"}</td>
                <td>{edge.observed_in?.length ? plural(edge.observed_in.length, "request") : "Never seen"}{edge.background && ", also while idle"}</td>
                <td>{edge.tested_by?.length ? edge.tested_by.join(", ") : <strong className="text-open">Nothing</strong>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

interface Point { x: number; y: number }

/** A curve between two boxes, and where to put its label. */
function connect(from: Point, to: Point): { path: string; x: number; y: number } {
  const middle = BOX.height / 2;
  if (from.x < to.x) {
    const [x1, y1, x2, y2] = [from.x + BOX.width, from.y + middle, to.x, to.y + middle];
    const bend = (x1 + x2) / 2;
    return { path: `M${x1} ${y1}C${bend} ${y1} ${bend} ${y2} ${x2} ${y2}`, x: bend, y: (y1 + y2) / 2 + 4 };
  }
  if (from.x === to.x) {
    const [edge, y1, y2] = [from.x + BOX.width, from.y + middle, to.y + middle];
    const reach = edge + SIDE_REACH;
    return { path: `M${edge} ${y1}C${reach} ${y1} ${reach} ${y2} ${edge} ${y2}`, x: edge + SIDE_REACH * 0.75, y: (y1 + y2) / 2 + 4 };
  }
  const [x1, y1, x2, y2] = [from.x + middle, from.y + BOX.height, to.x + BOX.width - middle, to.y + BOX.height];
  const low = Math.max(y1, y2) + GAP.y * 0.6;
  return { path: `M${x1} ${y1}C${x1} ${low} ${x2} ${low} ${x2} ${y2}`, x: (x1 + x2) / 2, y: low - 6 };
}
