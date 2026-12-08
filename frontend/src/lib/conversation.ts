"use client";

import { useSyncExternalStore } from "react";

import type { Answer, ConversationTurn } from "@/lib/api";

/** A question asked in the conversation and the answer it got. */
export type Turn = { question: string; answer: Answer };

/** Where the conversation is kept in the browser, so it survives a reload. */
const CONVERSATION_KEY = "echolens.conversation";

/** How many of the last turns go with a follow-up; the backend uses at most a few of them. */
const HISTORY_TURNS = 6;

const NO_TURNS: Turn[] = [];

/** The conversation's last turns as Ask takes them, oldest first. */
export function historyOf(turns: Turn[]): ConversationTurn[] {
  return turns.slice(-HISTORY_TURNS).map((t) => ({ question: t.question, answer: t.answer.answer }));
}

function isTurn(value: unknown): value is Turn {
  if (typeof value !== "object" || value === null) return false;
  const { question, answer } = value as Partial<Turn>;
  return (
    typeof question === "string" &&
    typeof answer === "object" &&
    answer !== null &&
    typeof answer.found === "boolean" &&
    typeof answer.answer === "string" &&
    Array.isArray(answer.citations)
  );
}

/** The stored conversation; turns that can't be read (e.g. kept by an older version) are left
 * out. */
function parseConversation(raw: string | null): Turn[] {
  try {
    const stored: unknown = JSON.parse(raw ?? "[]");
    return Array.isArray(stored) ? stored.filter(isTurn) : NO_TURNS;
  } catch {
    return NO_TURNS;
  }
}

/** The conversation as last read from localStorage, parsed once per change. */
let stored: { raw: string | null; turns: Turn[] } = { raw: null, turns: NO_TURNS };
/** The conversation, when localStorage refused it (full or unavailable): it still works until
 * the page reloads. */
let unsaved: Turn[] | null = null;
const listeners = new Set<() => void>();

export function getConversation(): Turn[] {
  if (unsaved) return unsaved;
  let raw: string | null = null;
  try {
    raw = localStorage.getItem(CONVERSATION_KEY);
  } catch {
    // Unavailable: no conversation was kept.
  }
  if (raw !== stored.raw) stored = { raw, turns: parseConversation(raw) };
  return stored.turns;
}

/** Keep `turns` as the conversation; none starts a new one. */
export function setConversation(turns: Turn[]) {
  try {
    if (turns.length) localStorage.setItem(CONVERSATION_KEY, JSON.stringify(turns));
    else localStorage.removeItem(CONVERSATION_KEY);
    unsaved = null;
  } catch {
    unsaved = turns;
  }
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  window.addEventListener("storage", listener); // changed in another tab
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
  };
}

/** The conversation, kept in localStorage so it survives a reload. Empty on the server, which
 * can't see localStorage. */
export function useConversation(): Turn[] {
  return useSyncExternalStore(subscribe, getConversation, () => NO_TURNS);
}
