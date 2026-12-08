"use client";

import { useState } from "react";

import { useCanEdit } from "@/components/backend-gate";
import { buttonClass, ErrorMessage, errorMessage, FIELD, FolderIcon, Panel, PlusIcon } from "@/components/ui";
import { api, type Collection } from "@/lib/api";

/** The Collection picked in a CollectionSelect: `chosen` is its id, or undefined when none
 * is picked or the picked one no longer exists (it was deleted). */
export function useCollectionChoice(collections: Collection[]) {
  const [value, setValue] = useState("");
  const chosen = collections.some((c) => c.id === value) ? value : undefined;
  return { chosen, value: chosen ?? "", setValue };
}

/** A dropdown of Collections. "" stands for none (`noneLabel`). */
export function CollectionSelect({
  id,
  label,
  noneLabel,
  collections,
  value,
  onChange,
}: {
  id: string;
  label: string;
  noneLabel: string;
  collections: Collection[];
  value: string;
  onChange: (collectionId: string) => void;
}) {
  return (
    <div className="flex items-center gap-2 text-sm">
      <label htmlFor={id} className="shrink-0 text-fg-muted">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={`${FIELD} cursor-pointer`}
      >
        <option value="">{noneLabel}</option>
        {collections.map((c) => (
          <option key={c.id} value={c.id}>
            {c.name}
          </option>
        ))}
      </select>
    </div>
  );
}

/** The Collections; where the archive can be changed, also creates, renames and deletes them. */
export function CollectionsPanel({
  collections,
  onChanged,
}: {
  collections: Collection[];
  onChanged: () => void;
}) {
  const canEdit = useCanEdit();
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function create(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) return;
    setCreating(true);
    setError(null);
    try {
      await api.createCollection(name.trim());
      setName("");
      onChanged();
    } catch (err) {
      setError(errorMessage(err, "Could not create the Collection"));
    } finally {
      setCreating(false);
    }
  }

  return (
    <Panel title="Collections">
      <p className="mt-1 text-sm text-fg-muted">Group Sources to ask about just them.</p>
      {canEdit && (
        <form onSubmit={create} className="mt-3 flex gap-2">
          <label htmlFor="collection-name" className="sr-only">
            New Collection name
          </label>
          <input
            id="collection-name"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. AI Podcasts"
            maxLength={200}
            className={`${FIELD} min-w-0 flex-1`}
          />
          <button type="submit" disabled={creating || !name.trim()} className={buttonClass("secondary")}>
            <PlusIcon />
            {creating ? "Creating…" : "Create"}
          </button>
        </form>
      )}
      {error && <ErrorMessage className="mt-3">{error}</ErrorMessage>}
      {collections.length === 0 && (
        <p className="mt-3 rounded-lg border border-dashed border-border-strong px-3 py-3 text-center text-sm text-fg-muted">
          No Collections yet. Name one above, then add Sources into it.
        </p>
      )}
      {collections.length > 0 && (
        <ul className="mt-3 divide-y divide-border">
          {collections.map((c) => (
            <CollectionRow key={c.id} collection={c} onChanged={onChanged} />
          ))}
        </ul>
      )}
    </Panel>
  );
}

function CollectionRow({ collection, onChanged }: { collection: Collection; onChanged: () => void }) {
  const canEdit = useCanEdit();
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(collection.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<unknown>, fallback: string) {
    setBusy(true);
    setError(null);
    try {
      await action();
      setRenaming(false);
      onChanged();
    } catch (err) {
      setError(errorMessage(err, fallback));
    } finally {
      setBusy(false);
    }
  }

  function rename(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!name.trim()) return;
    void run(() => api.renameCollection(collection.id, name.trim()), "Could not rename it");
  }

  function remove() {
    const sources = collection.source_count === 1 ? "1 Source" : `${collection.source_count} Sources`;
    if (!window.confirm(`Delete the Collection “${collection.name}”? Its ${sources} stay in the archive.`)) {
      return;
    }
    void run(() => api.deleteCollection(collection.id), "Could not delete it");
  }

  return (
    <li className="py-2.5">
      {renaming ? (
        <form onSubmit={rename} className="flex flex-wrap items-center gap-2">
          <label htmlFor={`rename-${collection.id}`} className="sr-only">
            New name for {collection.name}
          </label>
          <input
            id={`rename-${collection.id}`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={200}
            autoFocus
            className={`${FIELD} min-w-0 flex-1 basis-40`}
          />
          <button type="submit" disabled={busy || !name.trim()} className={buttonClass("primary", "sm")}>
            Save
          </button>
          <button
            type="button"
            onClick={() => {
              setRenaming(false);
              setName(collection.name);
              setError(null);
            }}
            className={buttonClass("ghost", "sm")}
          >
            Cancel
          </button>
        </form>
      ) : (
        <div className="flex items-center justify-between gap-3">
          <span className="flex min-w-0 items-center gap-2">
            <FolderIcon className="size-4 shrink-0 text-fg-muted" />
            <span className="min-w-0">
              <span className="block truncate font-medium text-fg">{collection.name}</span>
              <span className="block text-xs text-fg-muted">
                {collection.source_count} source{collection.source_count === 1 ? "" : "s"}
              </span>
            </span>
          </span>
          {canEdit && (
            <div className="flex shrink-0 gap-1">
              <button type="button" onClick={() => setRenaming(true)} className={buttonClass("ghost", "sm")}>
                Rename
              </button>
              <button
                type="button"
                onClick={remove}
                disabled={busy}
                aria-label={`Delete the Collection ${collection.name}`}
                className={buttonClass("ghost", "sm")}
              >
                Delete
              </button>
            </div>
          )}
        </div>
      )}
      {error && <ErrorMessage className="mt-2">{error}</ErrorMessage>}
    </li>
  );
}
