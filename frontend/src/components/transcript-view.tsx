"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ArrowLeftIcon, EmptyState, ErrorMessage, FileTextIcon, Skeleton } from "@/components/ui";
import { api, describeLicense, formatTimestamp, segmentAnchor, type Source, type Transcript } from "@/lib/api";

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
      <Link href="/" className="inline-flex items-center gap-1.5 rounded-md text-sm text-fg-muted hover:text-fg">
        <ArrowLeftIcon />
        All sources
      </Link>
      {state.kind === "loading" && <TranscriptSkeleton />}
      {state.kind === "error" && <ErrorMessage>{state.message}</ErrorMessage>}
      {state.kind === "loaded" && (
        <>
          <header className="space-y-1">
            <h1 className="text-2xl font-semibold tracking-tight text-balance break-words sm:text-3xl">
              {state.source.title}
            </h1>
            <p className="text-sm text-fg-muted">
              {state.transcript.segments.length} segments
              {state.transcript.language && ` · language: ${state.transcript.language}`}
            </p>
            {state.source.video && <Attribution video={state.source.video} />}
          </header>
          {state.transcript.segments.length === 0 ? (
            <EmptyState icon={<FileTextIcon className="size-5" />} title="Nothing was said">
              The transcript has no speech in it.
            </EmptyState>
          ) : (
            <ol className="rounded-2xl border border-border bg-surface p-2 shadow-sm sm:p-3">
              {state.transcript.segments.map((segment, i) => (
                <li
                  key={i}
                  id={segmentAnchor(segment.start_seconds)}
                  className="flex flex-col gap-1 rounded-lg px-3 py-2 target:bg-highlight sm:flex-row sm:gap-4"
                >
                  <span className="shrink-0 pt-0.5 font-mono text-xs text-accent sm:w-28 sm:text-right sm:text-sm">
                    {formatTimestamp(segment.start_seconds)}–{formatTimestamp(segment.end_seconds)}
                  </span>
                  <p className="leading-7 text-fg">{segment.text}</p>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </div>
  );
}

/** Who made the recording, its license, and where the original is. */
function Attribution({ video }: { video: NonNullable<Source["video"]> }) {
  return (
    <p data-testid="attribution" className="text-sm text-fg-muted">
      By {video.channel} · License: {describeLicense(video.license)} ·{" "}
      <a href={video.url} target="_blank" rel="noreferrer" className="underline underline-offset-4 hover:text-fg">
        Watch the original on YouTube<span className="sr-only"> (opens in a new tab)</span>
      </a>
    </p>
  );
}

function TranscriptSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true">
      <p className="sr-only">Loading transcript…</p>
      <Skeleton className="h-8 w-2/3" />
      <Skeleton className="h-4 w-40" />
      {[0, 1, 2, 3, 4].map((i) => (
        <div key={i} className="flex gap-4">
          <Skeleton className="h-4 w-20 shrink-0" />
          <Skeleton className="h-4 flex-1" />
        </div>
      ))}
    </div>
  );
}
