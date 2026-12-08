"use client";

import Link from "next/link";
import { Fragment, useEffect, useState } from "react";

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

/** Render the answer's [n] markers as links to their Citations. While `streaming`, more text
 * is on its way and the Citations aren't there yet, so the markers aren't links. */
function AnswerText({ text, streaming = false }: { text: string; streaming?: boolean }) {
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
          <a key={i} href={`#citation-${marker[1]}`} className={`${MARKER_CLASS} hover:underline`}>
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

export function AskView() {
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const [answer, setAnswer] = useState<Answer | null>(null);
  /** The answer's text so far, while it streams in. */
  const [streamed, setStreamed] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [player, setPlayer] = useState<PlayerPosition | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  const collection = useCollectionChoice(collections);

  useEffect(() => {
    // Without the list, questions still search the whole archive.
    api.listCollections().then(setCollections, () => setCollections([]));
  }, []);

  function play(citation: Citation, videoId: string) {
    setPlayer((previous) => ({
      videoId,
      title: citation.source_title,
      seconds: citation.start_seconds,
      seek: (previous?.seek ?? 0) + 1,
    }));
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim()) return;
    setAsking(true);
    setError(null);
    setPlayer(null);
    setAnswer(null);
    setStreamed("");
    try {
      setAnswer(await api.ask(question, collection.chosen, setStreamed));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not get an answer");
    } finally {
      setStreamed(null);
      setAsking(false);
    }
  }

  return (
    <div className="w-full space-y-6">
      <Link href="/" className="text-sm text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100">
        ← All sources
      </Link>
      <h1 className="text-3xl font-semibold tracking-tight">Ask the archive</h1>
      <form onSubmit={submit} className="flex flex-col gap-3 sm:flex-row">
        <label htmlFor="question" className="sr-only">
          Question
        </label>
        <input
          id="question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="What did they say about…?"
          maxLength={2000}
          className="flex-1 rounded-md border border-zinc-300 bg-white px-3 py-2 dark:border-zinc-700 dark:bg-zinc-950"
        />
        <button
          type="submit"
          disabled={asking || !question.trim()}
          className="rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {asking ? "Searching…" : "Ask"}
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

      {error && <p className="text-red-600">{error}</p>}

      {!answer && streamed && (
        <section aria-live="polite">
          <AnswerText text={streamed} streaming />
        </section>
      )}

      {answer && (
        <section aria-live="polite" className="space-y-6">
          {answer.found ? (
            <AnswerText text={answer.answer} />
          ) : (
            <p className="rounded-md bg-zinc-100 px-4 py-3 text-zinc-700 dark:bg-zinc-900 dark:text-zinc-300">
              {answer.answer}
            </p>
          )}
          {player && <YouTubePlayer position={player} />}
          {answer.citations.length > 0 && (
            <div className="space-y-3">
              <h2 className="text-sm font-medium uppercase tracking-wide text-zinc-500">Citations</h2>
              <ol className="space-y-3">
                {answer.citations.map((c) => (
                  <li
                    key={c.number}
                    id={`citation-${c.number}`}
                    className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800"
                  >
                    <CitationHeader citation={c} onPlay={play} />
                    <CitationQuote citation={c} />
                  </li>
                ))}
              </ol>
            </div>
          )}
        </section>
      )}
    </div>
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
