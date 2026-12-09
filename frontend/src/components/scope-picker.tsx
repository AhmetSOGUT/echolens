"use client";

import { forwardRef, useId, useState } from "react";

import { CheckIcon, ErrorMessage, EYEBROW, FIELD, SearchIcon, Skeleton, buttonClass } from "@/components/ui";
import type { Collection, Source } from "@/lib/api";

/** "Whole archive", or how many Sources a question is scoped to. */
export function describeScope(chosen: string[]): string {
  if (chosen.length === 0) return "Whole archive";
  return chosen.length === 1 ? "1 source" : `${chosen.length} sources`;
}

/** The Sources a question is asked within: a checkbox for each ready Source, none ticked for
 * the whole archive. A Collection ticks its Sources at once. */
export const ScopePicker = forwardRef<
  HTMLInputElement,
  {
    /** The ready Sources; null while they load. */
    sources: Source[] | null;
    /** Sources still being ingested, which can't be asked about yet. */
    inProgress: number;
    error: string | null;
    collections: Collection[];
    /** The ticked Sources' ids. */
    chosen: string[];
    onChange: (chosen: string[]) => void;
  }
>(function ScopePicker({ sources, inProgress, error, collections, chosen, onChange }, filterRef) {
  const [filter, setFilter] = useState("");
  const ids = useId();
  const ticked = new Set(chosen);
  const needle = filter.trim().toLowerCase();
  const shown =
    sources?.filter(
      (s) => !needle || s.title.toLowerCase().includes(needle) || s.video?.channel.toLowerCase().includes(needle),
    ) ?? [];
  // Only Collections that hold a Source that can be asked about.
  const usable = collections.filter((c) => sources?.some((s) => s.collection_ids.includes(c.id)));

  function toggle(id: string) {
    const next = new Set(ticked);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    onChange((sources ?? []).filter((s) => next.has(s.id)).map((s) => s.id));
  }

  function pickCollection(collectionId: string) {
    if (!collectionId) return;
    onChange((sources ?? []).filter((s) => s.collection_ids.includes(collectionId)).map((s) => s.id));
  }

  return (
    <section aria-labelledby={`${ids}-title`} className="flex min-h-0 flex-1 flex-col">
      <div className="space-y-3 p-4 pb-3">
        <div className="flex items-center justify-between gap-2">
          <h2 id={`${ids}-title`} className={EYEBROW}>
            Search in
          </h2>
          <span data-testid="scope-summary" className="text-xs font-medium text-accent">
            {describeScope(chosen)}
          </span>
        </div>
        <p className="text-xs leading-5 text-fg-muted">
          Tick the sources to ask within. With none ticked, the whole archive is searched.
        </p>
        {usable.length > 0 && (
          <div>
            <label htmlFor={`${ids}-collection`} className="sr-only">
              Tick a Collection&apos;s sources
            </label>
            <select
              id={`${ids}-collection`}
              value=""
              onChange={(e) => pickCollection(e.target.value)}
              className={FIELD}
            >
              <option value="">Tick a Collection&apos;s sources…</option>
              {usable.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>
        )}
        {sources !== null && sources.length > 0 && (
          <div className="relative">
            <SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-fg-muted" />
            <label htmlFor={`${ids}-filter`} className="sr-only">
              Filter sources
            </label>
            <input
              ref={filterRef}
              id={`${ids}-filter`}
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Filter sources"
              autoComplete="off"
              className={`${FIELD} pl-9`}
            />
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-2">
        {error ? (
          <ErrorMessage className="mx-2">{error}</ErrorMessage>
        ) : sources === null ? (
          <div className="space-y-2 px-2" aria-busy>
            <span className="sr-only">Loading sources…</span>
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-10" />
            ))}
          </div>
        ) : sources.length === 0 ? (
          <p className="px-2 py-2 text-sm text-fg-muted">No source is ready to ask about yet.</p>
        ) : shown.length === 0 ? (
          <p className="px-2 py-2 text-sm text-fg-muted">No source matches “{filter.trim()}”.</p>
        ) : (
          <ul className="space-y-0.5">
            {shown.map((s) => {
              const id = `${ids}-source-${s.id}`;
              const on = ticked.has(s.id);
              return (
                <li key={s.id}>
                  <label
                    htmlFor={id}
                    className={`flex cursor-pointer items-start gap-3 rounded-lg px-2 py-2 transition-colors hover:bg-surface-muted ${
                      on ? "bg-surface-muted" : ""
                    }`}
                  >
                    <span className="relative mt-0.5 flex size-4 shrink-0">
                      <input
                        id={id}
                        type="checkbox"
                        checked={on}
                        onChange={() => toggle(s.id)}
                        className="peer size-4 cursor-pointer appearance-none rounded border border-border-strong bg-surface transition-colors checked:border-primary checked:bg-primary"
                      />
                      <CheckIcon className="pointer-events-none absolute inset-0 m-auto hidden size-3 text-on-primary peer-checked:block" />
                    </span>
                    <span className="min-w-0 text-sm">
                      <span className="line-clamp-2 wrap-anywhere text-fg">{s.title}</span>
                      <span className="block truncate text-xs text-fg-muted">
                        {s.video?.channel ?? (s.kind === "upload" ? "Uploaded recording" : "Video")}
                      </span>
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        )}
        {inProgress > 0 && (
          <p className="px-2 pt-2 text-xs text-fg-muted">
            {inProgress === 1 ? "1 more source is" : `${inProgress} more sources are`} still being processed.
          </p>
        )}
      </div>

      {chosen.length > 0 && (
        <div className="border-t border-border p-3">
          <button type="button" onClick={() => onChange([])} className={`${buttonClass("ghost", "sm")} w-full`}>
            Clear: search the whole archive
          </button>
        </div>
      )}
    </section>
  );
});
