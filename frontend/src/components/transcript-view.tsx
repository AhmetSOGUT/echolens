"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { ArrowLeftIcon, EmptyState, ErrorMessage, FileTextIcon, PlayIcon, Skeleton } from "@/components/ui";
import { YouTubePlayer, type PlayerPosition } from "@/components/youtube-player";
import { api, describeLicense, formatTimestamp, segmentAnchor, type Source, type Transcript } from "@/lib/api";

type State =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "loaded"; source: Source; transcript: Transcript };

export function TranscriptView({ sourceId }: { sourceId: string }) {
  const [state, setState] = useState<State>({ kind: "loading" });
  /** The embedded player, once a Timestamp (or "Play the video") started it. */
  const [player, setPlayer] = useState<PlayerPosition | null>(null);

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

  function play(seconds: number) {
    if (state.kind !== "loaded" || !state.source.video) return;
    const { video_id: videoId } = state.source.video;
    const title = state.source.title;
    setPlayer((previous) => ({ videoId, title, seconds, seek: (previous?.seek ?? 0) + 1 }));
  }

  return (
    <div className="w-full space-y-6">
      <Link href="/" className="inline-flex items-center gap-1.5 rounded-md text-sm text-fg-muted hover:text-fg">
        <ArrowLeftIcon />
        All sources
      </Link>
      {state.kind === "loading" && <TranscriptSkeleton />}
      {state.kind === "error" && <ErrorMessage>{state.message}</ErrorMessage>}
      {state.kind === "loaded" && (
        // On a wide screen the recording's details (and its player) stay beside the transcript.
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,26rem)_minmax(0,1fr)] lg:gap-8 2xl:grid-cols-[minmax(0,30rem)_minmax(0,1fr)]">
          <header className="space-y-4 lg:sticky lg:top-20">
            <div className="space-y-1">
              <h1 className="text-2xl font-semibold tracking-tight text-balance break-words sm:text-3xl">
                {state.source.title}
              </h1>
              <p className="text-sm text-fg-muted">
                {state.transcript.segments.length} segments
                {state.transcript.language && ` · language: ${state.transcript.language}`}
              </p>
            </div>
            {state.source.video && <Attribution video={state.source.video} />}
            {state.source.video &&
              (player ? (
                <YouTubePlayer position={player} />
              ) : (
                <button
                  type="button"
                  onClick={() => play(0)}
                  className="flex aspect-video w-full cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-border bg-surface-muted text-sm font-medium text-fg transition-colors hover:border-accent"
                >
                  <span className="flex size-12 items-center justify-center rounded-full bg-accent-soft text-accent">
                    <PlayIcon className="size-5" />
                  </span>
                  Play the video
                </button>
              ))}
            {state.source.video && (
              <p className="text-xs text-fg-muted">Click a segment&apos;s Timestamp to play the video from there.</p>
            )}
          </header>
          {state.transcript.segments.length === 0 ? (
            <EmptyState icon={<FileTextIcon className="size-5" />} title="Nothing was said">
              The transcript has no speech in it.
            </EmptyState>
          ) : (
            <ol className="max-w-4xl rounded-2xl border border-border bg-surface p-2 shadow-sm sm:p-3">
              {state.transcript.segments.map((segment, i) => {
                const span = `${formatTimestamp(segment.start_seconds)}–${formatTimestamp(segment.end_seconds)}`;
                return (
                  <li
                    key={i}
                    id={segmentAnchor(segment.start_seconds)}
                    className="flex scroll-mt-20 flex-col gap-1 rounded-lg px-3 py-2 target:bg-highlight sm:flex-row sm:gap-4"
                  >
                    {state.source.video ? (
                      <button
                        type="button"
                        onClick={() => play(segment.start_seconds)}
                        aria-label={`Play from ${formatTimestamp(segment.start_seconds)}`}
                        className="inline-flex shrink-0 cursor-pointer items-center gap-1 self-start rounded-full px-2 py-0.5 font-mono text-xs text-accent transition-colors hover:bg-accent-soft sm:w-32 sm:justify-end sm:text-sm"
                      >
                        <PlayIcon className="size-2.5" />
                        {span}
                      </button>
                    ) : (
                      <span className="shrink-0 pt-0.5 font-mono text-xs text-accent sm:w-32 sm:text-right sm:text-sm">
                        {span}
                      </span>
                    )}
                    <p className="leading-7 text-fg">{segment.text}</p>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
      )}
    </div>
  );
}

/** Who made the recording, its license, and where the original is. */
function Attribution({ video }: { video: NonNullable<Source["video"]> }) {
  return (
    <p data-testid="attribution" className="text-sm text-fg-muted">
      By {video.channel} · {describeLicense(video.license)} ·{" "}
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
