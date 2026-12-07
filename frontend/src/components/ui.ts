/** A small outlined button, as used in lists. */
export const SMALL_BUTTON =
  "rounded-md border border-zinc-300 px-2.5 py-0.5 text-xs font-medium hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-900";

/** The message of a failed request, or `fallback` when it has none. */
export const errorMessage = (err: unknown, fallback: string) =>
  err instanceof Error ? err.message : fallback;
