"use client";

import { createContext, useContext, useEffect, useState } from "react";

import { Spinner } from "@/components/ui";
import { api, API_URL, type Deployment } from "@/lib/api";

/** How long the first check may take before the screen says the backend is waking up. */
const PATIENCE_MS = 1500;
const POLL_INTERVAL_MS = 3000;
/** A cold free backend may hold a request for a long time while it starts. */
const CHECK_TIMEOUT_MS = 10_000;

type State =
  | { kind: "checking" }
  | { kind: "waking"; since: number }
  | { kind: "ready"; deployment: Deployment };

const DeploymentContext = createContext<Deployment | null>(null);

/** What this EchoLens offers. The screens only show once the backend has said, so it is
 * always known inside BackendGate. */
export function useDeployment(): Deployment {
  const deployment = useContext(DeploymentContext);
  if (deployment === null) throw new Error("useDeployment is used outside BackendGate");
  return deployment;
}

/** Whether the archive can be changed: not on the public demo, which is read-only. */
export function useCanEdit(): boolean {
  return !useDeployment().read_only;
}

/** Shows the screens once the backend answers, and a waking-up screen until then: a free
 * backend sleeps when idle and takes a while to start. A running backend answers in a moment,
 * so the waking-up screen only shows when it hasn't within PATIENCE_MS; until then the page
 * stays empty rather than showing screens that may be swapped out from under the visitor.
 * It waits for the API itself, not its dependencies: a readiness check that times out under
 * load would hide a working app. Once the API has answered, the screens stay, and a later
 * outage shows in their own errors and in the system status. */
export function BackendGate({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<State>({ kind: "checking" });

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const since = Date.now();
    const waking = () => {
      if (!cancelled) setState({ kind: "waking", since });
    };
    const impatience = setTimeout(waking, PATIENCE_MS);

    // Chained timeouts (not setInterval) so a slow check never overlaps the next one.
    async function poll() {
      const deployment = await api.getDeployment(AbortSignal.timeout(CHECK_TIMEOUT_MS)).catch(() => null);
      if (cancelled) return;
      if (deployment) {
        clearTimeout(impatience);
        setState({ kind: "ready", deployment });
        return;
      }
      clearTimeout(impatience);
      waking();
      timer = setTimeout(poll, POLL_INTERVAL_MS);
    }

    poll();
    return () => {
      cancelled = true;
      clearTimeout(impatience);
      clearTimeout(timer);
    };
  }, []);

  if (state.kind === "checking") return <main id="content" tabIndex={-1} aria-busy className="flex-1 outline-none" />;
  if (state.kind === "waking") return <WakingUp since={state.since} />;
  return <DeploymentContext.Provider value={state.deployment}>{children}</DeploymentContext.Provider>;
}

function WakingUp({ since }: { since: number }) {
  const seconds = useSecondsSince(since);
  return (
    <main
      id="content"
      tabIndex={-1}
      className="mx-auto flex w-full max-w-xl flex-1 flex-col items-center justify-center px-4 py-16 text-center outline-none sm:px-6"
    >
      <span className="flex size-14 items-center justify-center rounded-full bg-surface-muted text-fg-muted">
        <Spinner className="size-6" />
      </span>
      <h1 className="mt-6 text-2xl font-semibold tracking-tight text-balance sm:text-3xl">
        EchoLens is waking up
      </h1>
      <p className="mt-3 text-base text-pretty text-fg-muted">
        Its backend isn&apos;t answering yet. On free hosting, as the public demo&apos;s, it sleeps
        when nobody has used it for a while and takes up to a minute or two to start again. This
        page carries on by itself as soon as it answers.
      </p>
      <p className="mt-6 text-sm text-fg-muted" role="status">
        Waiting for the backend at {API_URL}…
      </p>
      <p className="mt-1 font-mono text-xs text-fg-muted" aria-hidden>
        {seconds}s
      </p>
    </main>
  );
}

function useSecondsSince(since: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return Math.max(0, Math.floor((now - since) / 1000));
}
