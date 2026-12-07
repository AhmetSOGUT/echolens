"use client";

import { useEffect, useState } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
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
    <section
      aria-live="polite"
      className="w-full rounded-xl border border-zinc-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-950"
    >
      <h2 className="text-sm font-medium uppercase tracking-wide text-zinc-500">System status</h2>
      <StatusBody state={state} />
    </section>
  );
}

function StatusBody({ state }: { state: State }) {
  if (state.kind === "loading") {
    return <p className="mt-3 text-zinc-500">Checking backend…</p>;
  }

  if (state.kind === "unreachable") {
    return (
      <p className="mt-3 font-medium text-red-600" data-testid="backend-status">
        Backend unreachable at {API_URL}
      </p>
    );
  }

  const { readiness } = state;
  const ready = readiness.status === "ready";

  return (
    <>
      <p
        className={`mt-3 text-lg font-semibold ${ready ? "text-emerald-600" : "text-amber-600"}`}
        data-testid="backend-status"
      >
        {ready ? "Backend connected and ready" : "Backend connected, dependencies not ready"}
      </p>
      <ul className="mt-4 space-y-2">
        {Object.entries(readiness.checks).map(([name, result]) => (
          <li key={name} className="flex items-center justify-between text-sm">
            <span className="text-zinc-700 dark:text-zinc-300">{CHECK_LABELS[name] ?? name}</span>
            <span className={result === "ok" ? "text-emerald-600" : "text-red-600"}>{result}</span>
          </li>
        ))}
      </ul>
    </>
  );
}
