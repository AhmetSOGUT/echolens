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
  return (
    <figure className="overflow-hidden rounded-lg border border-zinc-200 bg-black dark:border-zinc-800">
      <iframe
        // A new key reloads the player, so it starts at the new second.
        key={position.seek}
        src={youtubeEmbedUrl(position.videoId, position.seconds)}
        title={`YouTube player: ${position.title}`}
        allow="autoplay; encrypted-media; picture-in-picture"
        allowFullScreen
        className="aspect-video w-full"
      />
      <figcaption className="bg-white px-3 py-2 text-sm text-zinc-600 dark:bg-zinc-950 dark:text-zinc-400">
        {position.title} · from {formatTimestamp(position.seconds)}
      </figcaption>
    </figure>
  );
}
