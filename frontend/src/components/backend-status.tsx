"use client";

import { useEffect, useState } from "react";

import { Panel, Spinner } from "@/components/ui";
import { API_URL } from "@/lib/api";

const POLL_INTERVAL_MS = 5000;

type Readiness = {
  status: "ready" | "not_ready";
  checks: Record<string, string>;
};

type State =
  | { kind: "loading" }
  | { kind: "unreachable" }
  | { kind: "reported"; readiness: Readiness };

const CHECK_LABELS: Record<string, string> = {
  database: "Database (PostgreSQL)",
  vector_store: "Vector store (Qdrant)",
  queue: "Queue (Redis)",
};

export function BackendStatus() {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    // Chained timeouts (not setInterval) so a slow response never overlaps the next poll.
    async function poll() {
      try {
        const response = await fetch(`${API_URL}/ready`, { cache: "no-store" });
        const readiness = (await response.json()) as Readiness;
        if (!cancelled) setState({ kind: "reported", readiness });
      } catch {
        if (!cancelled) setState({ kind: "unreachable" });
      }
      if (!cancelled) timer = setTimeout(poll, POLL_INTERVAL_MS);
    }

    poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, []);

  return (
    <Panel title="System status" aria-live="polite">
      <StatusBody state={state} />
    </Panel>
  );
}

/** A colored dot beside a status. Decorative: the status is said in text. */
function Dot({ tone }: { tone: "ok" | "warn" | "bad" | "idle" }) {
  const color = { ok: "bg-success", warn: "bg-warning", bad: "bg-danger", idle: "bg-fg-muted" }[tone];
  return <span aria-hidden className={`inline-block size-2 shrink-0 rounded-full ${color}`} />;
}

function StatusBody({ state }: { state: State }) {
  if (state.kind === "loading") {
    return (
      <p className="mt-3 flex items-center gap-2 text-sm text-fg-muted">
        <Spinner />
        Checking backend…
      </p>
    );
  }

  if (state.kind === "unreachable") {
    return (
      <p className="mt-3 flex items-center gap-2 text-sm font-medium text-danger">
        <Dot tone="bad" />
        <span data-testid="backend-status">Backend unreachable at {API_URL}</span>
      </p>
    );
  }

  const { readiness } = state;
  const ready = readiness.status === "ready";

  return (
    <>
      <p className={`mt-3 flex items-center gap-2 text-sm font-medium ${ready ? "text-success" : "text-warning"}`}>
        <Dot tone={ready ? "ok" : "warn"} />
        <span data-testid="backend-status">
          {ready ? "Backend connected and ready" : "Backend connected, dependencies not ready"}
        </span>
      </p>
      <ul className="mt-3 space-y-1.5">
        {Object.entries(readiness.checks).map(([name, result]) => (
          <li key={name} className="flex items-center justify-between gap-3 text-sm">
            <span className="text-fg-muted">{CHECK_LABELS[name] ?? name}</span>
            <span className={`flex items-center gap-1.5 ${result === "ok" ? "text-success" : "text-danger"}`}>
              <Dot tone={result === "ok" ? "ok" : "bad"} />
              {result}
            </span>
          </li>
        ))}
      </ul>
    </>
  );
}
