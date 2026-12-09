import { useSyncExternalStore } from "react";

import type { Answer, Conversation, ConversationTurn } from "@/lib/api";

/** A question asked in the conversation and the answer it got. */
export type Turn = { question: string; answer: Answer };

/** How many of the last turns go with a follow-up in a conversation that isn't stored; the
 * backend uses at most a few of them. */
const HISTORY_TURNS = 6;

/** The conversation's last turns as Ask takes them, oldest first. */
export function historyOf(turns: Turn[]): ConversationTurn[] {
  return turns.slice(-HISTORY_TURNS).map((t) => ({ question: t.question, answer: t.answer.answer }));
}

const DAY_MS = 24 * 60 * 60 * 1000;

/** Conversations by when they were last asked in, newest first: Today, Yesterday, Previous 7
 * days, Older. Groups with none are left out. */
export function groupByDate(
  conversations: Conversation[],
  now: Date = new Date(),
): { label: string; conversations: Conversation[] }[] {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const groups = [
    { label: "Today", since: today, conversations: [] as Conversation[] },
    { label: "Yesterday", since: today - DAY_MS, conversations: [] as Conversation[] },
    { label: "Previous 7 days", since: today - 7 * DAY_MS, conversations: [] as Conversation[] },
    { label: "Older", since: -Infinity, conversations: [] as Conversation[] },
  ];
  for (const conversation of conversations) {
    const at = new Date(conversation.updated_at).getTime();
    groups.find((g) => at >= g.since)!.conversations.push(conversation);
  }
  return groups.filter((g) => g.conversations.length > 0).map(({ label, conversations }) => ({ label, conversations }));
}

/** Whether the screen matches `query` (e.g. "(min-width: 1280px)"); false on the server. */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (listener) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", listener);
      return () => list.removeEventListener("change", listener);
    },
    () => window.matchMedia(query).matches,
    () => false,
  );
}
