import type { ReactNode } from "react";
import type { Classification } from "./api";
import { VERDICTS } from "./format";

/** A gate between two posts: closed, swung open, or drawn as uncertain. */
function VerdictMark({ verdict }: { verdict: Classification }) {
  const gate: Record<Classification, ReactNode> = {
    expected_fail_closed: <path d="M3 6h10M3 10h10" />,
    confirmed_fail_open: <path d="M3 6l6-4M3 10l6-4" />,
    confirmed_stale_grant: <path d="M3 6h10M3 10h10" strokeDasharray="2 2" />,
    inconclusive: <path d="M8 5v3.5M8 10.6v.4" />,
    infrastructure_failure: <path d="M6 6l4 4M10 6l-4 4" />,
  };
  return (
    <svg viewBox="0 0 16 16" className="size-4 shrink-0" aria-hidden="true"
      fill="none" stroke="currentColor" strokeWidth="1.75">
      <path d="M3 1.5v13M13 1.5v13" />
      {gate[verdict]}
    </svg>
  );
}

export function Verdict({ value }: { value: Classification }) {
  const { label, color, meaning } = VERDICTS[value];
  return (
    <span className={`inline-flex items-center gap-1.5 whitespace-nowrap font-semibold ${color}`} title={meaning}>
      <VerdictMark verdict={value} />
      {label}
    </span>
  );
}

export function Notice({ children, tone = "info" }: { children: ReactNode; tone?: "info" | "error" }) {
  return (
    <p role={tone === "error" ? "alert" : undefined}
      className={`panel px-4 py-3 ${tone === "error" ? "border-open text-open" : "text-muted"}`}>
      {children}
    </p>
  );
}

/** Show loading and error states until data is there. */
export function Loaded<T>({ data, error, children }: {
  data: T | undefined;
  error: string | undefined;
  children: (data: T) => ReactNode;
}) {
  return (
    <>
      {error && <Notice tone="error">{error}</Notice>}
      {data !== undefined ? children(data) : !error && <p className="text-muted">Loading…</p>}
    </>
  );
}

export const Mono = ({ children }: { children: ReactNode }) => (
  <code className="font-mono text-[0.875em] [overflow-wrap:anywhere]">{children}</code>
);
