"use client";

import { useState } from "react";

import { errorMessage, SMALL_BUTTON } from "@/components/ui";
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
      <label htmlFor={id} className="text-zinc-500">
        {label}
      </label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="rounded-md border border-zinc-300 bg-white px-2 py-1 dark:border-zinc-700 dark:bg-zinc-950"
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

/** Create, rename and delete Collections. */
export function CollectionsPanel({
  collections,
  onChanged,
}: {
  collections: Collection[];
  onChanged: () => void;
}) {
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
    <section className="w-full rounded-xl border border-zinc-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-950">
      <h2 className="text-sm font-medium uppercase tracking-wide text-zinc-500">Collections</h2>
      <form onSubmit={create} className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center">
        <label htmlFor="collection-name" className="sr-only">
          New Collection name
        </label>
        <input
          id="collection-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="New Collection, e.g. AI Podcasts"
          maxLength={200}
          className="flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm dark:border-zinc-700 dark:bg-zinc-950"
        />
        <button
          type="submit"
          disabled={creating || !name.trim()}
          className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {creating ? "Creating…" : "Create"}
        </button>
      </form>
      {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
      {collections.length > 0 && (
        <ul className="mt-3 divide-y divide-zinc-100 dark:divide-zinc-900">
          {collections.map((c) => (
            <CollectionRow key={c.id} collection={c} onChanged={onChanged} />
          ))}
        </ul>
      )}
    </section>
  );
}

function CollectionRow({ collection, onChanged }: { collection: Collection; onChanged: () => void }) {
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
    <li className="py-3">
      {renaming ? (
        <form onSubmit={rename} className="flex items-center gap-2">
          <label htmlFor={`rename-${collection.id}`} className="sr-only">
            New name for {collection.name}
          </label>
          <input
            id={`rename-${collection.id}`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={200}
            autoFocus
            className="flex-1 rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-950"
          />
          <button type="submit" disabled={busy || !name.trim()} className={SMALL_BUTTON}>
            Save
          </button>
          <button
            type="button"
            onClick={() => {
              setRenaming(false);
              setName(collection.name);
              setError(null);
            }}
            className={SMALL_BUTTON}
          >
            Cancel
          </button>
        </form>
      ) : (
        <div className="flex items-center justify-between gap-4">
          <span className="font-medium text-zinc-900 dark:text-zinc-100">
            {collection.name}{" "}
            <span className="text-sm font-normal text-zinc-500">
              · {collection.source_count} source{collection.source_count === 1 ? "" : "s"}
            </span>
          </span>
          <div className="flex shrink-0 gap-2">
            <button type="button" onClick={() => setRenaming(true)} className={SMALL_BUTTON}>
              Rename
            </button>
            <button
              type="button"
              onClick={remove}
              disabled={busy}
              aria-label={`Delete the Collection ${collection.name}`}
              className={SMALL_BUTTON}
            >
              Delete
            </button>
          </div>
        </div>
      )}
      {error && <p className="mt-1 text-sm text-red-600">{error}</p>}
    </li>
  );
}
