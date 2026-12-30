import { useState } from "react";
import { isActive, type Job, post } from "./api";
import { plural } from "./format";

/** The jobs that need attention: active ones, or else the last one if it went wrong. */
export function JobStrip({ jobs, onChange }: { jobs: Job[]; onChange: () => void }) {
  const [stopping, setStopping] = useState<string[]>([]);
  const active = jobs.filter(isActive).reverse();
  const shown = active.length ? active : jobs.slice(0, 1).filter((job) => job.status === "failed");

  const stop = (job: Job) => {
    setStopping((ids) => [...ids, job.job_id]);
    post(`/jobs/${job.job_id}/cancel`).finally(onChange);
  };

  return (
    <div aria-live="polite">
      {shown.map((job) => (
        <div key={job.job_id} className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line py-3">
          <span className="font-semibold">{job.title}</span>
          {job.status === "failed" ? (
            <span className="text-open [overflow-wrap:anywhere]">Failed: {job.error}</span>
          ) : (
            <>
              <div role="progressbar" aria-label={`Progress of ${job.title}`} aria-valuemin={0}
                aria-valuemax={job.steps_total} aria-valuenow={job.steps_done}
                className="h-2 min-w-32 flex-1 overflow-hidden rounded-full border border-line">
                <div className="h-full bg-accent" style={{ width: `${(100 * job.steps_done) / job.steps_total}%` }} />
              </div>
              <span className="tabular-nums text-muted">
                {job.status === "queued" ? "Waiting" : `${job.steps_done} of ${plural(job.steps_total, "step")}`}
              </span>
              {job.cancellable && (
                <button className="button" disabled={stopping.includes(job.job_id)} onClick={() => stop(job)}>
                  {stopping.includes(job.job_id) ? "Stopping after current trials" : "Stop"}
                </button>
              )}
            </>
          )}
        </div>
      ))}
    </div>
  );
}
