import { useCallback, useEffect, useRef, useState } from "react";
import type { components } from "./api-types";

type Schemas = components["schemas"];
export type Edge = Schemas["Edge"];
export type EngineStatus = Schemas["EngineStatus"];
export type Experiment = Schemas["Experiment"];
export type ExperimentSummary = Schemas["ExperimentSummary"];
export type GraphSnapshot = Schemas["GraphSnapshot"];
export type Job = Schemas["Job"];
export type Observation = Schemas["Observation"];
export type RunRequest = Schemas["RunRequest"];
export type TargetService = Schemas["TargetService"];
export type TargetSummary = Schemas["TargetSummary"];
export type ScenarioFile = Schemas["ScenarioFile"];
export type TrackedFinding = Schemas["TrackedFinding"];
export type TriageRequest = Schemas["TriageRequest"];
export type Trial = Schemas["Trial"];
export type Classification = ExperimentSummary["results"][number]["classification"];
export type FaultType = RunRequest["faults"][number];

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, init);
  } catch {
    throw new Error("The FailFence server is not responding. Is `failfence serve` running?");
  }
  if (!response.ok) {
    const { detail } = await response.json().catch(() => ({ detail: response.statusText }));
    throw new Error(
      typeof detail === "string"
        ? detail
        : detail.map((problem: { msg: string }) => problem.msg).join("; "),
    );
  }
  return response.json();
}

export function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export interface Resource<T> {
  data: T | undefined;
  error: string | undefined;
  reload: () => void;
}

/** Load a resource, and load it again when `version` changes or `reload` is called. */
export function useResource<T>(path: string, version: unknown = 0): Resource<T> {
  const [state, setState] = useState<{ path: string; data?: T; error?: string }>({ path });
  const latest = useRef(0);
  const reload = useCallback(() => {
    const ticket = ++latest.current;
    request<T>(path).then(
      (data) => ticket === latest.current && setState({ path, data }),
      (error: Error) =>
        ticket === latest.current &&
        setState((old) => ({ path, data: old.path === path ? old.data : undefined, error: error.message })),
    );
  }, [path]);
  useEffect(reload, [reload, version]);
  const current = state.path === path ? state : undefined;
  return { data: current?.data, error: current?.error, reload };
}

export const isActive = (job: Job) => job.status === "queued" || job.status === "running";

/** Follow background jobs: often while one is active, rarely otherwise. */
export function useJobs() {
  const { data: jobs = [], reload } = useResource<Job[]>("/jobs");
  const busy = jobs.some(isActive);
  useEffect(() => {
    const timer = setInterval(reload, busy ? 1500 : 10_000);
    return () => clearInterval(timer);
  }, [reload, busy]);
  return { jobs, reload };
}
