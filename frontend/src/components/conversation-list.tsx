"use client";

import Link from "next/link";
import { useState } from "react";

import {
  buttonClass,
  ErrorMessage,
  errorMessage,
  EYEBROW,
  MessageIcon,
  PlusIcon,
  Skeleton,
  Spinner,
  TrashIcon,
} from "@/components/ui";
import { api, type Conversation } from "@/lib/api";
import { groupByDate } from "@/lib/conversation";

/** The left pane of the Ask screen: start a new conversation, or reopen a past one. */
export function ConversationList({
  conversations,
  error,
  currentId,
  readOnly,
  busy,
  onNew,
  onDeleted,
  onOpen,
}: {
  /** Null while they load. */
  conversations: Conversation[] | null;
  error: string | null;
  currentId: string | null;
  /** Conversations aren't kept: only the current one exists. */
  readOnly: boolean;
  /** A question is being answered: no new conversation until it is. */
  busy: boolean;
  onNew: () => void;
  onDeleted: (id: string) => void;
  /** A conversation was picked (to close the pane on small screens). */
  onOpen: () => void;
}) {
  // Conversations with no question yet (one whose first answer failed) have nothing to show.
  const asked = conversations?.filter((c) => c.turn_count > 0) ?? null;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="p-3">
        <button type="button" onClick={onNew} disabled={busy} className={`${buttonClass("secondary")} w-full`}>
          <PlusIcon />
          New conversation
        </button>
      </div>
      <nav aria-label="Past conversations" className="min-h-0 flex-1 overflow-y-auto px-3 pb-4">
        {readOnly ? (
          <p className="px-2 py-3 text-sm text-fg-muted">
            This read-only EchoLens doesn&apos;t keep conversations. Run your own to keep them.
          </p>
        ) : error ? (
          <ErrorMessage>{error}</ErrorMessage>
        ) : asked === null ? (
          <div className="space-y-2 px-2 pt-2" aria-busy>
            <span className="sr-only">Loading conversations…</span>
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-8" />
            ))}
          </div>
        ) : asked.length === 0 ? (
          <p className="flex gap-2 px-2 py-3 text-sm text-fg-muted">
            <MessageIcon className="mt-0.5 size-4 shrink-0" />
            Your conversations show here, to reopen and continue.
          </p>
        ) : (
          groupByDate(asked).map((group) => (
            <section key={group.label} className="mt-3 first:mt-0">
              <h2 className={`${EYEBROW} px-2 py-1.5`}>{group.label}</h2>
              <ul className="space-y-0.5">
                {group.conversations.map((c) => (
                  <ConversationItem
                    key={c.id}
                    conversation={c}
                    current={c.id === currentId}
                    onOpen={onOpen}
                    onDeleted={onDeleted}
                  />
                ))}
              </ul>
            </section>
          ))
        )}
      </nav>
    </div>
  );
}

function ConversationItem({
  conversation: c,
  current,
  onOpen,
  onDeleted,
}: {
  conversation: Conversation;
  current: boolean;
  onOpen: () => void;
  onDeleted: (id: string) => void;
}) {
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    if (!window.confirm(`Delete the conversation “${c.title}”? Its questions and answers are deleted too.`)) return;
    setDeleting(true);
    setError(null);
    try {
      await api.deleteConversation(c.id);
      onDeleted(c.id);
    } catch (err) {
      setError(errorMessage(err, "Could not delete the conversation"));
      setDeleting(false);
    }
  }

  return (
    <li data-testid="conversation" className="group relative">
      <Link
        href={`/ask?c=${c.id}`}
        onClick={onOpen}
        aria-current={current ? "page" : undefined}
        title={c.title}
        className={`flex min-h-10 items-center rounded-lg py-2 pr-11 pl-2.5 text-sm transition-colors sm:min-h-9 ${
          current ? "bg-surface-muted font-medium text-fg" : "text-fg-muted hover:bg-surface-muted hover:text-fg"
        }`}
      >
        <span className="truncate">{c.title}</span>
      </Link>
      <button
        type="button"
        onClick={remove}
        disabled={deleting}
        aria-label={`Delete the conversation ${c.title}`}
        // Shown on hover or focus where there's a pointer; always on touch screens.
        className={`absolute top-1/2 right-1 flex size-9 -translate-y-1/2 cursor-pointer items-center justify-center rounded-md text-fg-muted transition-colors hover:bg-danger-soft hover:text-danger focus-visible:opacity-100 sm:size-8 ${
          deleting || current ? "opacity-100" : "opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100"
        }`}
      >
        {deleting ? <Spinner /> : <TrashIcon />}
      </button>
      {error && <ErrorMessage className="mt-1">{error}</ErrorMessage>}
    </li>
  );
}
