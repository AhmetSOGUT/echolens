"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { CollectionSelect, CollectionsPanel, useCollectionChoice } from "@/components/collections";
import { errorMessage, SMALL_BUTTON } from "@/components/ui";
import { api, IN_PROGRESS, isPlaylistUrl, type Collection, type JobStatus, type Source } from "@/lib/api";

const POLL_INTERVAL_MS = 2000;

const STATUS_STYLES: Record<JobStatus, string> = {
  queued: "bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300",
  downloading: "bg-amber-100 text-amber-700 dark:bg-amber-950 dark:text-amber-300",
  transcribing: "bg-sky-100 text-sky-700 dark:bg-sky-950 dark:text-sky-300",
  indexing: "bg-violet-100 text-violet-700 dark:bg-violet-950 dark:text-violet-300",
  ready: "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300",
  failed: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300",
};

const isInProgress = (s: Source) => IN_PROGRESS.has(s.status);

export function Library() {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Counts finished refreshes, so polling continues even when a refresh changes nothing
  // (e.g. the same error twice in a row).
  const [refreshes, setRefreshes] = useState(0);

  const refresh = useCallback(async () => {
    try {
      const [loadedSources, loadedCollections] = await Promise.all([
        api.listSources(),
        api.listCollections(),
      ]);
      setSources(loadedSources);
      setCollections(loadedCollections);
      setLoadError(null);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "Could not load sources");
    } finally {
      setRefreshes((n) => n + 1);
    }
  }, []);

  // Load immediately on mount, then poll while anything is still being ingested or the
  // last load failed. Each finished refresh schedules the next one.
  const inProgress = sources?.some(isInProgress) ?? false;
  const keepPolling = refreshes === 0 || inProgress || loadError !== null;
  useEffect(() => {
    if (!keepPolling) return;
    const timer = setTimeout(refresh, refreshes === 0 ? 0 : POLL_INTERVAL_MS);
    return () => clearTimeout(timer);
  }, [refreshes, keepPolling, refresh]);

  return (
    <div className="w-full space-y-6">
      <CollectionsPanel collections={collections} onChanged={refresh} />
      <YouTubeForm collections={collections} onAdded={refresh} />
      <UploadForm collections={collections} onUploaded={refresh} />
      <section className="w-full rounded-xl border border-zinc-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-950">
        <h2 className="text-sm font-medium uppercase tracking-wide text-zinc-500">Sources</h2>
        {loadError && <p className="mt-3 text-red-600">{loadError}</p>}
        {sources?.length === 0 && (
          <p className="mt-3 text-zinc-500">
            No sources yet. Add a YouTube video or upload an audio or video file.
          </p>
        )}
        <ul className="mt-3 divide-y divide-zinc-100 dark:divide-zinc-900" aria-live="polite">
          {sources?.map((source) => (
            <li key={source.id} className="flex items-start justify-between gap-4 py-3">
              <div className="min-w-0">
                {source.status === "ready" ? (
                  <Link
                    href={`/sources/${source.id}`}
                    className="font-medium text-zinc-900 underline-offset-4 hover:underline dark:text-zinc-100"
                  >
                    {source.title}
                  </Link>
                ) : (
                  <span className="font-medium text-zinc-900 dark:text-zinc-100">{source.title}</span>
                )}
                {source.video && (
                  <p className="mt-0.5 text-sm text-zinc-500">
                    YouTube · {source.video.channel} ·{" "}
                    <a
                      href={source.video.url}
                      target="_blank"
                      rel="noreferrer"
                      className="underline-offset-4 hover:underline"
                    >
                      watch
                    </a>
                  </p>
                )}
                {(source.hosts.length > 0 || source.guests.length > 0) && (
                  <p className="mt-0.5 text-sm text-zinc-500">
                    {[
                      source.hosts.length > 0 && `Host: ${source.hosts.join(", ")}`,
                      source.guests.length > 0 && `Guests: ${source.guests.join(", ")}`,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                )}
                {source.video?.license_warning && source.status !== "failed" && (
                  <p className="mt-1 text-sm text-amber-700 dark:text-amber-500" role="note">
                    {source.video.license_warning}
                  </p>
                )}
                {source.error && <p className="mt-1 text-sm text-red-600">{source.error}</p>}
                <SourceCollections source={source} collections={collections} onRemoved={refresh} />
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {source.status === "failed" && <RetryButton source={source} onRetried={refresh} />}
                <DeleteSourceButton source={source} onDeleted={refresh} />
                <span
                  className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_STYLES[source.status]}`}
                  data-testid="source-status"
                >
                  {source.status}
                </span>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

function RetryButton({ source, onRetried }: { source: Source; onRetried: () => void }) {
  const [retrying, setRetrying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function retry() {
    setRetrying(true);
    setError(null);
    try {
      await api.retrySource(source.id);
      onRetried();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not retry");
    } finally {
      setRetrying(false);
    }
  }

  return (
    <>
      {error && <span className="text-xs text-red-600">{error}</span>}
      <button
        type="button"
        onClick={retry}
        disabled={retrying}
        aria-label={`Retry ${source.title}`}
        className={SMALL_BUTTON}
      >
        {retrying ? "Retrying…" : "Retry"}
      </button>
    </>
  );
}

function DeleteSourceButton({ source, onDeleted }: { source: Source; onDeleted: () => void }) {
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    if (!window.confirm(`Delete “${source.title}”? Its transcript and search index are deleted too.`)) {
      return;
    }
    setDeleting(true);
    setError(null);
    try {
      await api.deleteSource(source.id);
      onDeleted();
    } catch (err) {
      setError(errorMessage(err, "Could not delete it"));
      setDeleting(false);
    }
  }

  return (
    <>
      {error && <span className="text-xs text-red-600">{error}</span>}
      <button
        type="button"
        onClick={remove}
        disabled={deleting}
        aria-label={`Delete ${source.title}`}
        className={SMALL_BUTTON}
      >
        {deleting ? "Deleting…" : "Delete"}
      </button>
    </>
  );
}

/** The Collections a Source is in, each with a button that takes it out. */
function SourceCollections({
  source,
  collections,
  onRemoved,
}: {
  source: Source;
  collections: Collection[];
  onRemoved: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const names = new Map(collections.map((c) => [c.id, c.name]));
  const memberships = source.collection_ids.filter((id) => names.has(id));
  if (memberships.length === 0) return null;

  async function remove(collectionId: string) {
    setError(null);
    try {
      await api.removeFromCollection(collectionId, source.id);
      onRemoved();
    } catch (err) {
      setError(errorMessage(err, "Could not remove it"));
    }
  }

  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
      {memberships.map((id) => (
        <span
          key={id}
          className="inline-flex items-center gap-1 rounded-full bg-zinc-100 py-0.5 pl-2.5 pr-1 text-xs text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
        >
          {names.get(id)}
          <button
            type="button"
            onClick={() => remove(id)}
            aria-label={`Remove ${source.title} from ${names.get(id)}`}
            className="rounded-full px-1 hover:bg-zinc-200 dark:hover:bg-zinc-700"
          >
            ×
          </button>
        </span>
      ))}
      {error && <span className="text-xs text-red-600">{error}</span>}
    </div>
  );
}

function playlistNotice(title: string, added: number, existing: number): string {
  const videos = (n: number) => `${n} video${n === 1 ? "" : "s"}`;
  const parts = [`Added ${videos(added)} from “${title}”.`];
  if (existing > 0) parts.push(`${videos(existing)} already in the archive.`);
  return parts.join(" ");
}

function YouTubeForm({ collections, onAdded }: { collections: Collection[]; onAdded: () => void }) {
  const [url, setUrl] = useState("");
  const collection = useCollectionChoice(collections);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const playlist = isPlaylistUrl(url.trim());

  async function add(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!url.trim()) return;
    setAdding(true);
    setError(null);
    setNotice(null);
    try {
      if (playlist) {
        const result = await api.addYouTubePlaylist(url.trim(), collection.chosen);
        setNotice(playlistNotice(result.title, result.added.length, result.existing.length));
      } else {
        const result = await api.addYouTubeVideo(url.trim(), collection.chosen);
        if (result.alreadyInArchive) {
          const failed = result.source.status === "failed" ? " Its ingestion failed: retry it below." : "";
          setNotice(`Already in the archive: ${result.source.title}.${failed}`);
        }
      }
      setUrl("");
      onAdded();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not add it");
    } finally {
      setAdding(false);
    }
  }

  return (
    <form
      onSubmit={add}
      className="w-full rounded-xl border border-zinc-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-950"
    >
      <label htmlFor="youtube-url" className="text-sm font-medium uppercase tracking-wide text-zinc-500">
        Add a YouTube video or playlist
      </label>
      <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
        <input
          id="youtube-url"
          type="text"
          inputMode="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://www.youtube.com/watch?v=… or /playlist?list=…"
          required
          className="flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-950"
        />
        <button
          type="submit"
          disabled={adding || !url.trim()}
          className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {adding ? "Adding…" : playlist ? "Add playlist" : "Add video"}
        </button>
      </div>
      {collections.length > 0 && (
        <div className="mt-3">
          <CollectionSelect
            id="youtube-collection"
            label="Into"
            noneLabel="No Collection"
            collections={collections}
            value={collection.value}
            onChange={collection.setValue}
          />
        </div>
      )}
      <p className="mt-2 text-xs text-zinc-500">
        Only the audio is downloaded, and it is deleted once transcribed. A playlist adds each
        of its videos; videos already in the archive are not added twice.
      </p>
      {notice && (
        <p className="mt-3 text-sm text-zinc-700 dark:text-zinc-300" role="status">
          {notice}
        </p>
      )}
      {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
    </form>
  );
}

function UploadForm({ collections, onUploaded }: { collections: Collection[]; onUploaded: () => void }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const collection = useCollectionChoice(collections);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function upload(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const file = inputRef.current?.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      await api.uploadSource(file, collection.chosen);
      if (inputRef.current) inputRef.current.value = "";
      onUploaded();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  return (
    <form
      onSubmit={upload}
      className="w-full rounded-xl border border-zinc-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-950"
    >
      <label htmlFor="media-file" className="text-sm font-medium uppercase tracking-wide text-zinc-500">
        Add a recording
      </label>
      <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
        <input
          ref={inputRef}
          id="media-file"
          name="file"
          type="file"
          accept="audio/*,video/*"
          required
          className="flex-1 text-sm file:mr-3 file:rounded-md file:border-0 file:bg-zinc-100 file:px-3 file:py-1.5 file:text-sm file:font-medium dark:file:bg-zinc-800"
        />
        <button
          type="submit"
          disabled={uploading}
          className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {uploading ? "Uploading…" : "Upload"}
        </button>
      </div>
      {collections.length > 0 && (
        <div className="mt-3">
          <CollectionSelect
            id="upload-collection"
            label="Into"
            noneLabel="No Collection"
            collections={collections}
            value={collection.value}
            onChange={collection.setValue}
          />
        </div>
      )}
      {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
    </form>
  );
}
