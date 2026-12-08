"use client";

import { useEffect, useRef } from "react";

import { PlayIcon } from "@/components/ui";
import { formatTimestamp, youtubeEmbedUrl } from "@/lib/api";

/** Where the embedded player should be: a video, the second to start at, and a counter that
 * changes on every seek so seeking to the same second twice still restarts it there. */
export type PlayerPosition = {
  videoId: string;
  title: string;
  seconds: number;
  seek: number;
};

/** The embedded YouTube player. EchoLens never hosts video: it only points YouTube's player
 * at the right second. */
export function YouTubePlayer({ position }: { position: PlayerPosition }) {
  const figure = useRef<HTMLElement>(null);
  // A Timestamp far down the Citations starts the player above them, maybe off screen.
  useEffect(() => {
    figure.current?.scrollIntoView({ block: "nearest" });
  }, [position.seek]);

  return (
    // Black behind the video, as any video player: the one color outside the tokens.
    <figure ref={figure} className="overflow-hidden rounded-xl border border-border bg-black shadow-sm">
      <iframe
        // A new key reloads the player, so it starts at the new second.
        key={position.seek}
        src={youtubeEmbedUrl(position.videoId, position.seconds)}
        title={`YouTube player: ${position.title}`}
        allow="autoplay; encrypted-media; picture-in-picture"
        allowFullScreen
        className="aspect-video w-full"
      />
      <figcaption className="flex items-center gap-2 bg-surface px-3 py-2 text-sm text-fg-muted">
        <PlayIcon className="size-3 shrink-0 text-accent" />
        <span className="min-w-0 truncate">{position.title}</span>
        <span className="shrink-0 font-mono text-xs text-accent">from {formatTimestamp(position.seconds)}</span>
      </figcaption>
    </figure>
  );
}
