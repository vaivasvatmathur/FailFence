import { useEffect, useState } from "react";
import { type EngineStatus, isActive, useJobs, useResource } from "./api";
import { JobStrip } from "./JobStrip";
import { BoardPage } from "./pages/BoardPage";
import { ExperimentPage } from "./pages/ExperimentPage";
import { FindingsPage } from "./pages/FindingsPage";
import { HistoryPage } from "./pages/HistoryPage";
import { MapPage } from "./pages/MapPage";

const TABS = [
  { path: "board", label: "Board" },
  { path: "findings", label: "Findings" },
  { path: "history", label: "History" },
  { path: "map", label: "Service map" },
];

function useRoute(): [string, string | undefined] {
  const read = () => window.location.hash.replace(/^#\/?/, "").split("/");
  const [parts, setParts] = useState(read);
  useEffect(() => {
    const update = () => {
      setParts(read());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return [parts[0] || "board", parts[1]];
}

export function App() {
  const [page, id] = useRoute();
  const { jobs, reload } = useJobs();
  const { data: engine } = useResource<EngineStatus>("/engine");
  // Finished jobs may have produced new results, so pages reload when this changes.
  const finished = jobs.filter((job) => !isActive(job)).length;
  const progress = jobs.reduce((sum, job) => sum + job.steps_done, finished);

  return (
    <div className="mx-auto max-w-6xl px-4 pb-16 sm:px-6">
      <header className="flex flex-wrap items-center gap-x-8 gap-y-2 border-b border-line py-4">
        <a href="#/board" className="text-lg font-semibold !text-ink">FailFence</a>
        <nav aria-label="Main" className="flex flex-wrap gap-x-6 gap-y-1">
          {TABS.map((tab) => {
            const current = tab.path === (page === "experiments" ? "history" : page);
            return (
              <a key={tab.path} href={`#/${tab.path}`} aria-current={current ? "page" : undefined}
                className={current ? "font-semibold !text-ink underline underline-offset-8 decoration-2" : ""}>
                {tab.label}
              </a>
            );
          })}
        </nav>
        {engine && (
          <p className={`ml-auto text-sm ${engine.available ? "text-muted" : "text-open"}`}
            title={engine.detail}>
            {engine.available ? engine.detail : "Docker is not available"}
          </p>
        )}
      </header>
      <JobStrip jobs={jobs} onChange={reload} />
      <main className="pt-8">
        {page === "board" && <BoardPage target={id} version={progress} jobs={jobs} onStarted={reload} />}
        {page === "findings" && <FindingsPage selected={id} version={finished} />}
        {page === "history" && <HistoryPage version={progress} />}
        {page === "experiments" && id && <ExperimentPage key={id} id={id} />}
        {page === "map" && <MapPage target={id} version={finished} jobs={jobs} onStarted={reload} />}
      </main>
    </div>
  );
}
