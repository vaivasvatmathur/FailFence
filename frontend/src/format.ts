import type { Classification, FaultType } from "./api";

export const FAULTS: { type: FaultType; label: string }[] = [
  { type: "reject", label: "Refused" },
  { type: "timeout", label: "Timeout" },
  { type: "latency", label: "Latency" },
  { type: "packet_loss", label: "Packet loss" },
];

export const faultLabel = (type: string) =>
  FAULTS.find((fault) => fault.type === type)?.label ?? type;

export const VERDICTS: Record<Classification, { label: string; color: string; meaning: string }> = {
  confirmed_fail_open: {
    label: "Fail-open", color: "text-open",
    meaning: "Granted access it denies when the dependency works",
  },
  confirmed_stale_grant: {
    label: "Stale grant", color: "text-stale",
    meaning: "Reused an outdated cached approval",
  },
  expected_fail_closed: {
    label: "Fail-closed", color: "text-closed",
    meaning: "Kept denying access",
  },
  inconclusive: {
    label: "Inconclusive", color: "text-unsure",
    meaning: "The evidence does not support a verdict",
  },
  infrastructure_failure: {
    label: "Test failed", color: "text-infra",
    meaning: "The environment or the fault did not work",
  },
};

export const TRIAGE: Record<string, string> = {
  needs_triage: "Needs triage",
  confirmed: "Confirmed",
  accepted_risk: "Risk accepted",
  false_positive: "False positive",
  allowed_by_policy: "Allowed by policy",
};

const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
export const formatTime = (value: string) => dateTime.format(new Date(value));

export const plural = (count: number, noun: string) => `${count} ${noun}${count === 1 ? "" : "s"}`;
