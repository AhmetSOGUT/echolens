"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

import { useCanEdit, useDeployment } from "@/components/backend-gate";
import { CollectionSelect, CollectionsPanel, useCollectionChoice } from "@/components/collections";
import {
  AlertIcon,
  buttonClass,
  CheckIcon,
  EmptyState,
  ErrorMessage,
  errorMessage,
  EYEBROW,
  FIELD,
  FileTextIcon,
  LibraryIcon,
  LinkIcon,
  PANEL,
  Panel,
  Skeleton,
  Spinner,
  UploadIcon,
  XIcon,
} from "@/components/ui";
import {
  api,
  describeLicense,
  IN_PROGRESS,
  isPlaylistUrl,
  type Collection,
  type JobStatus,
  type Source,
} from "@/lib/api";

const POLL_INTERVAL_MS = 2000;

const IN_PROGRESS_BADGE = "bg-info-soft text-info";

const STATUS_STYLES: Record<JobStatus, string> = {
  queued: "bg-surface-muted text-fg-muted",
  downloading: IN_PROGRESS_BADGE,
  transcribing: IN_PROGRESS_BADGE,
  indexing: IN_PROGRESS_BADGE,
  ready: "bg-success-soft text-success",
  failed: "bg-danger-soft text-danger",
};

/** A Source's ingestion status: its word, and an icon that says whether it is still going. */
function StatusBadge({ status }: { status: JobStatus }) {
  const icon =
    status === "ready" ? (
      <CheckIcon className="size-3.5" />
    ) : status === "failed" ? (
      <AlertIcon className="size-3.5" />
    ) : status === "queued" ? (
      <span aria-hidden className="size-1.5 rounded-full bg-current" />
    ) : (
      <Spinner className="size-3.5" />
    );
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium capitalize ${STATUS_STYLES[status]}`}
      data-testid="source-status"
    >
      {icon}
      {status}
    </span>
  );
}

const isInProgress = (s: Source) => IN_PROGRESS.has(s.status);

/** The library: forms that add to it and its Collections on one side, its Sources on the
 * other. `aside` goes under the forms. */
export function Library({ aside }: { aside?: React.ReactNode }) {
  const [sources, setSources] = useState<Source[] | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  // Counts finished refreshes, so polling continues even when a refresh changes nothing
  // (e.g. the same error twice in a row).
  const [refreshes, setRefreshes] = useState(0);
  const canEdit = useCanEdit();
  const readOnly = useDeployment()?.read_only ?? false;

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
    // On a wide screen the forms and `aside` share the left column and the Sources fill the
    // right; on a narrow one the Sources come between them, before the system status.
    <div className="grid items-start gap-6 lg:grid-cols-[22rem_minmax(0,1fr)]">
      <div className="space-y-6">
        {readOnly && <ReadOnlyNotice />}
        {canEdit && <YouTubeForm collections={collections} onAdded={refresh} />}
        {canEdit && <UploadForm collections={collections} onUploaded={refresh} />}
        {(canEdit || collections.length > 0) && (
          <CollectionsPanel collections={collections} canEdit={canEdit} onChanged={refresh} />
        )}
      </div>
      <Panel
        title="Sources"
        className="lg:row-span-2"
        action={
          sources && sources.length > 0 ? (
            <span className="text-sm text-fg-muted">
              {sources.length} {sources.length === 1 ? "recording" : "recordings"}
            </span>
          ) : null
        }
      >
        {loadError && (
          <ErrorMessage className="mt-3">
            {loadError} · retrying…
          </ErrorMessage>
        )}
        {sources === null && !loadError && <SourcesSkeleton />}
        {sources?.length === 0 && (
          <div className="mt-4">
            <EmptyState icon={<LibraryIcon className="size-5" />} title="No sources yet">
              {readOnly
                ? "Nothing has been added to this archive yet."
                : "Add a YouTube video or playlist, or upload an audio or video file. Each one is transcribed and indexed so you can ask about it."}
            </EmptyState>
          </div>
        )}
        <ul className="mt-2 divide-y divide-border" aria-live="polite">
          {sources?.map((source) => (
            <SourceRow
              key={source.id}
              source={source}
              collections={collections}
              canEdit={canEdit}
              onChanged={refresh}
            />
          ))}
        </ul>
      </Panel>
      {aside && <div className="lg:col-start-1">{aside}</div>}
    </div>
  );
}

function ReadOnlyNotice() {
  return (
    <Panel title="Public demo">
      <p className="mt-2 text-sm leading-6 text-fg-muted">
        This is a read-only demo: browse the recordings and ask them anything, in any language.
        To add your own, run EchoLens yourself.
      </p>
      <Link href="/ask" className={`${buttonClass("primary")} mt-4 w-full`}>
        Try a question
      </Link>
    </Panel>
  );
}

function SourcesSkeleton() {
  return (
    <div className="mt-4 space-y-5" aria-busy="true">
      <p className="sr-only">Loading sources…</p>
      {[0, 1, 2].map((i) => (
        <div key={i} className="flex items-start gap-3">
          <Skeleton className="size-10 shrink-0 rounded-lg" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-3 w-1/3" />
          </div>
          <Skeleton className="h-6 w-16 rounded-full" />
        </div>
      ))}
    </div>
  );
}

function SourceRow({
  source,
  collections,
  canEdit,
  onChanged,
}: {
  source: Source;
  collections: Collection[];
  canEdit: boolean;
  onChanged: () => void;
}) {
  const KindIcon = source.kind === "youtube" ? LibraryIcon : FileTextIcon;
  return (
    <li className="flex flex-col gap-3 py-4 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
      <div className="flex min-w-0 gap-3">
        <span className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-surface-muted text-fg-muted">
          <KindIcon className="size-5" />
        </span>
        <div className="min-w-0">
          {source.status === "ready" ? (
            <Link
              href={`/sources/${source.id}`}
              className="font-medium break-words text-fg underline-offset-4 hover:underline"
            >
              {source.title}
            </Link>
          ) : (
            <span className="font-medium break-words text-fg">{source.title}</span>
          )}
          <p className="mt-0.5 text-sm text-fg-muted">
            {source.video ? (
              <>
                YouTube · {source.video.channel} ·{" "}
                <a
                  href={source.video.url}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-4 hover:text-fg"
                >
                  watch<span className="sr-only"> on YouTube (opens in a new tab)</span>
                </a>
              </>
            ) : source.kind === "youtube" ? (
              "YouTube"
            ) : (
              "Uploaded recording"
            )}
          </p>
          {source.video && (
            <p className="mt-0.5 text-sm text-fg-muted">License: {describeLicense(source.video.license)}</p>
          )}
          {(source.hosts.length > 0 || source.guests.length > 0) && (
            <p className="mt-0.5 text-sm text-fg-muted">
              {[
                source.hosts.length > 0 && `Host: ${source.hosts.join(", ")}`,
                source.guests.length > 0 && `Guests: ${source.guests.join(", ")}`,
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
          )}
          {source.video?.license_warning && source.status !== "failed" && (
            <p className="mt-2 rounded-lg bg-warning-soft px-3 py-2 text-sm text-warning" role="note">
              {source.video.license_warning}
            </p>
          )}
          {source.error && <p className="mt-2 rounded-lg bg-danger-soft px-3 py-2 text-sm text-danger">{source.error}</p>}
          <SourceCollections source={source} collections={collections} canEdit={canEdit} onRemoved={onChanged} />
        </div>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2 pl-13 sm:flex-nowrap sm:pl-0">
        <StatusBadge status={source.status} />
        {canEdit && source.status === "failed" && <RetryButton source={source} onRetried={onChanged} />}
        {canEdit && <DeleteSourceButton source={source} onDeleted={onChanged} />}
      </div>
    </li>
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
      {error && <span role="alert" className="text-xs text-danger">{error}</span>}
      <button
        type="button"
        onClick={retry}
        disabled={retrying}
        aria-label={`Retry ${source.title}`}
        className={buttonClass("primary", "sm")}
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
      {error && <span role="alert" className="text-xs text-danger">{error}</span>}
      <button
        type="button"
        onClick={remove}
        disabled={deleting}
        aria-label={`Delete ${source.title}`}
        className={buttonClass("danger", "sm")}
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
  canEdit,
  onRemoved,
}: {
  source: Source;
  collections: Collection[];
  canEdit: boolean;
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
    <div className="mt-2 flex flex-wrap items-center gap-1.5">
      {memberships.map((id) => (
        <span
          key={id}
          className={`inline-flex items-center gap-0.5 rounded-full border border-border bg-surface-muted pl-2.5 text-xs text-fg-muted ${canEdit ? "py-0.5 pr-0.5" : "py-1 pr-2.5"}`}
        >
          {names.get(id)}
          {canEdit && (
          <button
            type="button"
            onClick={() => remove(id)}
            aria-label={`Remove ${source.title} from ${names.get(id)}`}
            className="flex size-8 cursor-pointer items-center justify-center rounded-full sm:size-6 hover:bg-border-strong hover:text-fg"
          >
            <XIcon className="size-3" />
          </button>
          )}
        </span>
      ))}
      {error && <span role="alert" className="text-xs text-danger">{error}</span>}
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
    <form onSubmit={add} className={PANEL}>
      <label htmlFor="youtube-url" className={`flex items-center gap-2 ${EYEBROW}`}>
        <LinkIcon className="size-3.5" />
        Add a YouTube video or playlist
      </label>
      <div className="mt-3 flex flex-col gap-2">
        <input
          id="youtube-url"
          type="text"
          inputMode="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://www.youtube.com/watch?v=…"
          aria-describedby="youtube-help"
          required
          className={FIELD}
        />
        {collections.length > 0 && (
          <CollectionSelect
            id="youtube-collection"
            label="Into"
            noneLabel="No Collection"
            collections={collections}
            value={collection.value}
            onChange={collection.setValue}
          />
        )}
        <button type="submit" disabled={adding || !url.trim()} className={buttonClass("primary")}>
          {adding && <Spinner />}
          {adding ? "Adding…" : playlist ? "Add playlist" : "Add video"}
        </button>
      </div>
      <p id="youtube-help" className="mt-3 text-xs leading-5 text-fg-muted">
        Only the audio is downloaded, and it is deleted once transcribed. A playlist adds each
        of its videos; videos already in the archive are not added twice.
      </p>
      {notice && (
        <p className="mt-3 rounded-lg bg-info-soft px-3 py-2 text-sm text-info" role="status">
          {notice}
        </p>
      )}
      {error && <ErrorMessage className="mt-3">{error}</ErrorMessage>}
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
    <form onSubmit={upload} className={PANEL}>
      <label htmlFor="media-file" className={`flex items-center gap-2 ${EYEBROW}`}>
        <UploadIcon className="size-3.5" />
        Add a recording
      </label>
      <div className="mt-3 flex flex-col gap-2">
        <input
          ref={inputRef}
          id="media-file"
          name="file"
          type="file"
          accept="audio/*,video/*"
          required
          className="w-full min-w-0 cursor-pointer rounded-lg border border-dashed border-border-strong p-2 text-sm text-fg-muted file:mr-3 file:cursor-pointer file:rounded-md file:border-0 file:bg-surface-muted file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-fg hover:border-ring"
        />
        {collections.length > 0 && (
          <CollectionSelect
            id="upload-collection"
            label="Into"
            noneLabel="No Collection"
            collections={collections}
            value={collection.value}
            onChange={collection.setValue}
          />
        )}
        <button type="submit" disabled={uploading} className={buttonClass("secondary")}>
          {uploading && <Spinner />}
          {uploading ? "Uploading…" : "Upload"}
        </button>
      </div>
      {error && <ErrorMessage className="mt-3">{error}</ErrorMessage>}
    </form>
  );
}
