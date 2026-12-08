"use client";

import Link from "next/link";
import { Fragment, useEffect, useState, useSyncExternalStore } from "react";

import { CollectionSelect, useCollectionChoice } from "@/components/collections";
import { YouTubePlayer, type PlayerPosition } from "@/components/youtube-player";
import {
  api,
  formatTimestamp,
  timestampHref,
  type Answer,
  type Citation,
  type Collection,
} from "@/lib/api";

const TIMESTAMP_CLASS = "font-mono text-sky-700 hover:underline dark:text-sky-400";

const MARKER_CLASS = "mx-0.5 align-super text-xs font-medium text-sky-700 dark:text-sky-400";

/** Render the answer's [n] markers as links to its `turn`'s Citations. While `streaming`, more
 * text is on its way and the Citations aren't there yet, so the markers aren't links. */
function AnswerText({
  turn,
  text,
  streaming = false,
}: {
  turn: number;
  text: string;
  streaming?: boolean;
}) {
  const parts = text.split(/(\[\d+\])/);
  return (
    <p data-testid="answer" className="leading-7 text-zinc-800 dark:text-zinc-200" aria-busy={streaming}>
      {parts.map((part, i) => {
        const marker = /^\[(\d+)\]$/.exec(part);
        if (!marker) return <Fragment key={i}>{part}</Fragment>;
        if (streaming) {
          return (
            <span key={i} className={MARKER_CLASS}>
              [{marker[1]}]
            </span>
          );
        }
        return (
          <a key={i} href={`#citation-${turn}-${marker[1]}`} className={`${MARKER_CLASS} hover:underline`}>
            [{marker[1]}]
          </a>
        );
      })}
      {streaming && (
        <span
          aria-hidden
          className="ml-0.5 inline-block h-4 w-1.5 animate-pulse bg-zinc-400 align-middle"
        />
      )}
    </p>
  );
}

/** Questions and answers so far, oldest first. */
type Turn = { question: string; answer: Answer };

/** Where the conversation is kept in the browser, so it survives a reload. */
const CONVERSATION_KEY = "echolens.conversation";

/** How many of the last turns go with a follow-up; the backend uses at most a few. */
const HISTORY_TURNS = 6;

const NO_TURNS: Turn[] = [];

function parseConversation(raw: string | null): Turn[] {
  try {
    const stored: unknown = JSON.parse(raw ?? "[]");
    return Array.isArray(stored) ? (stored as Turn[]) : NO_TURNS;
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

function getConversation(): Turn[] {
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

function setConversation(turns: Turn[]) {
  try {
    if (turns.length) localStorage.setItem(CONVERSATION_KEY, JSON.stringify(turns));
    else localStorage.removeItem(CONVERSATION_KEY);
    unsaved = null;
  } catch {
    unsaved = turns;
  }
  listeners.forEach((listener) => listener());
}

function subscribeToConversation(listener: () => void) {
  listeners.add(listener);
  window.addEventListener("storage", listener); // changed in another tab
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
  };
}

/** The conversation, kept in localStorage so it survives a reload. Empty on the server, which
 * can't see localStorage. */
function useConversation(): Turn[] {
  return useSyncExternalStore(subscribeToConversation, getConversation, () => NO_TURNS);
}

export function AskView() {
  const [question, setQuestion] = useState("");
  const turns = useConversation();
  /** The question being answered, while it is. */
  const [pending, setPending] = useState<string | null>(null);
  /** Its answer's text so far, while it streams in. */
  const [streamed, setStreamed] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** The embedded player, under the turn whose Citation started it. */
  const [player, setPlayer] = useState<{ turn: number; position: PlayerPosition } | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const collection = useCollectionChoice(collections);

  useEffect(() => {
    // Without the list, questions still search the whole archive.
    api.listCollections().then(setCollections, () => setCollections([]));
  }, []);

  function play(turn: number, citation: Citation, videoId: string) {
    setPlayer((previous) => ({
      turn,
      position: {
        videoId,
        title: citation.source_title,
        seconds: citation.start_seconds,
        seek: (previous?.position.seek ?? 0) + 1,
      },
    }));
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const asked = question.trim();
    if (!asked) return;
    const history = turns
      .slice(-HISTORY_TURNS)
      .map((t) => ({ question: t.question, answer: t.answer.answer }));
    setPending(asked);
    setQuestion("");
    setError(null);
    setStreamed("");
    try {
      const answer = await api.ask(asked, collection.chosen, history, setStreamed);
      setConversation([...getConversation(), { question: asked, answer }]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not get an answer");
      setQuestion(asked); // to ask it again
    } finally {
      setPending(null);
      setStreamed(null);
    }
  }

  function newConversation() {
    setConversation([]);
    setPlayer(null);
    setError(null);
  }

  return (
    <div className="w-full space-y-6">
      <Link href="/" className="text-sm text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100">
        ← All sources
      </Link>
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h1 className="text-3xl font-semibold tracking-tight">Ask the archive</h1>
        {turns.length > 0 && (
          <button
            type="button"
            onClick={newConversation}
            disabled={pending !== null}
            className="rounded-md border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-900"
          >
            New conversation
          </button>
        )}
      </div>

      {turns.length > 0 && (
        <ol className="space-y-10">
          {turns.map((turn, i) => (
            <li key={i} data-testid="turn" className="space-y-4">
              <QuestionHeading question={turn.question} />
              {turn.answer.rewritten_query && (
                <p className="text-sm text-zinc-500">Searched for: {turn.answer.rewritten_query}</p>
              )}
              <AnswerBlock
                turn={i + 1}
                answer={turn.answer}
                player={player?.turn === i + 1 ? player.position : null}
                onPlay={play}
              />
            </li>
          ))}
        </ol>
      )}

      {pending !== null && (
        <section aria-live="polite" className="space-y-4">
          <QuestionHeading question={pending} />
          {streamed && <AnswerText turn={turns.length + 1} text={streamed} streaming />}
        </section>
      )}

      {error && <p className="text-red-600">{error}</p>}

      <form onSubmit={submit} className="flex flex-col gap-3 sm:flex-row">
        <label htmlFor="question" className="sr-only">
          Question
        </label>
        <input
          id="question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder={turns.length ? "Ask a follow-up…" : "What did they say about…?"}
          maxLength={2000}
          className="flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 dark:border-zinc-700 dark:bg-zinc-950"
        />
        <button
          type="submit"
          disabled={pending !== null || !question.trim()}
          className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {pending !== null ? "Searching…" : "Ask"}
        </button>
      </form>
      {collections.length > 0 && (
        <CollectionSelect
          id="ask-collection"
          label="Search in"
          noneLabel="The whole archive"
          collections={collections}
          value={collection.value}
          onChange={collection.setValue}
        />
      )}
    </div>
  );
}

function QuestionHeading({ question }: { question: string }) {
  return <h2 className="text-lg font-medium text-zinc-900 dark:text-zinc-100">{question}</h2>;
}

/** One turn's answer and its Citations. Citation ids are numbered by `turn`, so the answers
 * of a conversation can link to their own. */
function AnswerBlock({
  turn,
  answer,
  player,
  onPlay,
}: {
  turn: number;
  answer: Answer;
  player: PlayerPosition | null;
  onPlay: (turn: number, citation: Citation, videoId: string) => void;
}) {
  return (
    <section className="space-y-6">
      {answer.found ? (
        <AnswerText turn={turn} text={answer.answer} />
      ) : (
        <p className="rounded-md bg-zinc-100 px-4 py-3 text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
          {answer.answer}
        </p>
      )}
      {player && <YouTubePlayer position={player} />}
      {answer.citations.length > 0 && (
        <div className="space-y-3">
          <h3 className="text-sm font-medium uppercase tracking-wide text-zinc-500">Citations</h3>
          <ol className="space-y-3">
            {answer.citations.map((c) => (
              <li
                key={c.number}
                id={`citation-${turn}-${c.number}`}
                className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800"
              >
                <CitationHeader citation={c} onPlay={(c, videoId) => onPlay(turn, c, videoId)} />
                <CitationQuote citation={c} />
              </li>
            ))}
          </ol>
        </div>
      )}
    </section>
  );
}

const QUOTE_CLASS =
  "border-l-2 border-zinc-200 pl-3 text-zinc-700 dark:border-zinc-700 dark:text-zinc-300";

/** A Citation's quote in the original language and, when the question was asked in another
 * language, its translation, so the user can check one against the other. */
function CitationQuote({ citation: c }: { citation: Citation }) {
  if (c.translated_quote === null) {
    return <blockquote className={`mt-2 ${QUOTE_CLASS}`}>{c.quote}</blockquote>;
  }
  return (
    <div className="mt-2 space-y-2">
      <blockquote className={QUOTE_CLASS}>{c.quote}</blockquote>
      <div className="pl-3.5">
        <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">Translation</p>
        <p className="text-zinc-600 italic dark:text-zinc-400">{c.translated_quote}</p>
      </div>
    </div>
  );
}

/** A Citation's Source and Timestamp. A video's Timestamp seeks the embedded player; any other
 * Timestamp opens the transcript at that segment. */
function CitationHeader({
  citation: c,
  onPlay,
}: {
  citation: Citation;
  onPlay: (citation: Citation, videoId: string) => void;
}) {
  const span = `${formatTimestamp(c.start_seconds)}–${formatTimestamp(c.end_seconds)}`;
  const transcriptHref = timestampHref(c.source_id, c.start_seconds);
  const videoId = c.video_id;
  return (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
      <span className="font-medium text-sky-700 dark:text-sky-400">[{c.number}]</span>
      <span className="font-medium text-zinc-900 dark:text-zinc-100">{c.source_title}</span>
      {c.channel && <span className="text-zinc-500">{c.channel}</span>}
      {videoId ? (
        <>
          <button
            type="button"
            onClick={() => onPlay(c, videoId)}
            aria-label={`Play ${c.source_title} from ${formatTimestamp(c.start_seconds)}`}
            className={TIMESTAMP_CLASS}
          >
            ▶ {span}
          </button>
          <Link href={transcriptHref} className="text-zinc-500 hover:underline">
            transcript
          </Link>
        </>
      ) : (
        <Link href={transcriptHref} className={TIMESTAMP_CLASS}>
          {span}
        </Link>
      )}
      <span className="text-zinc-400">score {c.score.toFixed(2)}</span>
    </div>
  );
}
