import type { ReactNode } from "react";
import { type TargetSummary, useResource } from "./api";
import { Loaded, Notice } from "./ui";

/** Choose one of the available target environments, and render a page for it. */
export function TargetPicker({ page, selected, children }: {
  page: string;
  selected?: string;
  children: (target: TargetSummary) => ReactNode;
}) {
  const { data, error } = useResource<TargetSummary[]>("/targets");
  return (
    <Loaded data={data} error={error}>
      {(targets) => {
        const current = selected ? targets.find((t) => t.name === selected) : targets[0];
        return (
          <div className="space-y-6">
            <nav aria-label="Target environment" className="flex flex-wrap items-center gap-2">
              <span className="mr-2 text-muted">Target environment</span>
              {targets.map((target) => (
                <a key={target.name} href={`#/${page}/${target.name}`}
                  aria-current={target === current ? "true" : undefined}
                  className={`button !text-ink ${target === current ? "!border-accent ring-1 ring-accent" : ""}`}>
                  {target.name}
                </a>
              ))}
            </nav>
            {current ? children(current) : <Notice tone="error">There is no target {selected}.</Notice>}
          </div>
        );
      }}
    </Loaded>
  );
}
