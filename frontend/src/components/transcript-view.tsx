"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { api, formatTimestamp, segmentAnchor, type Source, type Transcript } from "@/lib/api";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; source: Source; transcript: Transcript };

export function TranscriptView({ sourceId }: { sourceId: string }) {
  const [state, setState] = useState<State>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    Promise.all([api.getSource(sourceId), api.getTranscript(sourceId)])
      .then(([source, transcript]) => {
        if (!cancelled) setState({ kind: "loaded", source, transcript });
      })
      .catch((error: unknown) => {
        if (!cancelled)
          setState({
            kind: "error",
            message: error instanceof Error ? error.message : "Could not load transcript",
          });
      });
    return () => {
      cancelled = true;
    };
  }, [sourceId]);

  // A Citation links to `#t-<seconds>`; the segment only exists once the transcript loads.
  useEffect(() => {
    if (state.kind !== "loaded" || !window.location.hash) return;
    document.getElementById(window.location.hash.slice(1))?.scrollIntoView({ block: "center" });
  }, [state.kind]);

  return (
    <div className="w-full space-y-6">
      <Link href="/" className="text-sm text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100">
        ← All sources
      </Link>
      {state.kind === "loading" && <p className="text-zinc-500">Loading transcript…</p>}
      {state.kind === "error" && <p className="text-red-600">{state.message}</p>}
      {state.kind === "loaded" && (
        <>
          <header className="space-y-1">
            <h1 className="text-3xl font-semibold tracking-tight">{state.source.title}</h1>
            <p className="text-sm text-zinc-500">
              {state.transcript.segments.length} segments
              {state.transcript.language && ` · language: ${state.transcript.language}`}
            </p>
          </header>
          <ol className="space-y-3">
            {state.transcript.segments.map((segment, i) => (
              <li
                key={i}
                id={segmentAnchor(segment.start_seconds)}
                className="-mx-3 flex gap-4 rounded-md px-3 py-1 target:bg-amber-100 dark:target:bg-amber-950"
              >
                <span className="w-32 shrink-0 pt-0.5 text-right font-mono text-sm text-sky-700 dark:text-sky-400">
                  {formatTimestamp(segment.start_seconds)}–{formatTimestamp(segment.end_seconds)}
                </span>
                <p className="leading-7 text-zinc-800 dark:text-zinc-200">{segment.text}</p>
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  );
}
