"use client";

import Link from "next/link";
import { Fragment, useEffect, useState } from "react";

import { useDeployment } from "@/components/backend-gate";
import { CollectionSelect, useCollectionChoice } from "@/components/collections";
import {
  ArrowLeftIcon,
  buttonClass,
  EmptyState,
  ErrorMessage,
  EYEBROW,
  FileTextIcon,
  LanguagesIcon,
  MessageIcon,
  PlayIcon,
  SearchIcon,
  SendIcon,
  Spinner,
} from "@/components/ui";
import { YouTubePlayer, type PlayerPosition } from "@/components/youtube-player";
import { getConversation, historyOf, setConversation, useConversation } from "@/lib/conversation";
import {
  api,
  describeProvider,
  formatTimestamp,
  timestampHref,
  type Answer,
  type Citation,
  type Collection,
} from "@/lib/api";

/** A Timestamp: a pill that jumps into the recording. */
const TIMESTAMP_CLASS =
  "inline-flex min-h-10 cursor-pointer items-center gap-1.5 rounded-full sm:min-h-8 bg-accent-soft px-2.5 font-mono text-xs font-medium text-accent transition-colors hover:ring-1 hover:ring-accent";

const MARKER_CLASS =
  "mx-0.5 inline-flex min-w-5 items-center justify-center rounded bg-accent-soft px-1 align-text-top text-xs leading-5 font-semibold text-accent";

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
    <p data-testid="answer" className="text-base leading-7 text-fg" aria-busy={streaming}>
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
          <a
            key={i}
            href={`#citation-${turn}-${marker[1]}`}
            className={`${MARKER_CLASS} hover:ring-1 hover:ring-accent`}
          >
            [{marker[1]}]
          </a>
        );
      })}
      {streaming && (
        <span
          aria-hidden
          className="ml-0.5 inline-block h-4 w-1.5 animate-pulse rounded-sm bg-primary align-middle"
        />
      )}
    </p>
  );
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
  const examples = useDeployment()?.example_questions ?? [];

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

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void ask(question.trim());
  }

  async function ask(asked: string) {
    if (!asked || pending !== null) return;
    const history = historyOf(turns);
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

  const empty = turns.length === 0 && pending === null;

  return (
    <div className="flex w-full flex-1 flex-col gap-6">
      <div className="space-y-3">
        <Link
          href="/"
          className="inline-flex items-center gap-1.5 rounded-md text-sm text-fg-muted hover:text-fg"
        >
          <ArrowLeftIcon />
          All sources
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-semibold tracking-tight sm:text-3xl">Ask the archive</h1>
          {turns.length > 0 && (
            <button
              type="button"
              onClick={newConversation}
              disabled={pending !== null}
              className={buttonClass("secondary", "sm")}
            >
              New conversation
            </button>
          )}
        </div>
      </div>

      {empty && <AskEmptyState examples={examples} onAsk={ask} />}

      {turns.length > 0 && (
        <ol className="space-y-10">
          {turns.map((turn, i) => (
            <li key={i} data-testid="turn" className="space-y-4">
              <QuestionHeading question={turn.question} />
              {turn.answer.rewritten_query && (
                <p className="flex items-center gap-1.5 text-sm text-fg-muted">
                  <SearchIcon className="size-3.5 shrink-0" />
                  <span>Searched for: {turn.answer.rewritten_query}</span>
                </p>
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
          {streamed ? (
            <AnswerText turn={turns.length + 1} text={streamed} streaming />
          ) : (
            <p className="flex items-center gap-2 text-sm text-fg-muted">
              <TypingDots />
              Searching the archive…
            </p>
          )}
        </section>
      )}

      {error && <ErrorMessage>{error}</ErrorMessage>}

      {/* The composer stays at the bottom of the screen while the conversation scrolls. */}
      <div className="sticky bottom-0 mt-auto -mx-4 bg-gradient-to-t from-bg from-70% to-transparent px-4 pt-6 pb-[max(1rem,env(safe-area-inset-bottom))] sm:-mx-6 sm:px-6">
        <form
          onSubmit={submit}
          className="rounded-2xl border border-border-strong bg-surface p-2 shadow-lg transition-colors focus-within:border-ring"
        >
          <div className="flex items-center gap-2">
            <label htmlFor="question" className="sr-only">
              Question
            </label>
            <input
              id="question"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={turns.length ? "Ask a follow-up…" : "What did they say about…?"}
              maxLength={2000}
              autoComplete="off"
              className="min-h-11 min-w-0 flex-1 rounded-lg bg-transparent px-3 text-base text-fg outline-none placeholder:text-fg-muted focus-visible:outline-none"
            />
            <button
              type="submit"
              disabled={pending !== null || !question.trim()}
              className={buttonClass("primary")}
            >
              {pending !== null ? <Spinner /> : <SendIcon />}
              {pending !== null ? "Searching…" : "Ask"}
            </button>
          </div>
          {collections.length > 0 && (
            <div className="mt-2 border-t border-border px-2 pt-2 pb-1">
              <div className="sm:max-w-xs">
                <CollectionSelect
                  id="ask-collection"
                  label="Search in"
                  noneLabel="The whole archive"
                  collections={collections}
                  value={collection.value}
                  onChange={collection.setValue}
                />
              </div>
            </div>
          )}
        </form>
      </div>
    </div>
  );
}

const HINTS = [
  { icon: LanguagesIcon, text: "Ask in any language: quotes come in the original, with a translation." },
  { icon: PlayIcon, text: "Every claim cites a Timestamp that starts the recording at that second." },
  { icon: MessageIcon, text: "Ask follow-ups: the conversation is remembered until you start a new one." },
];

function AskEmptyState({ examples, onAsk }: { examples: string[]; onAsk: (question: string) => void }) {
  return (
    <EmptyState
      data-testid="ask-empty"
      icon={<SearchIcon className="size-5" />}
      title="Ask anything about your archive"
    >
      <ul className="mt-2 space-y-2 text-left">
        {HINTS.map(({ icon: Icon, text }) => (
          <li key={text} className="flex gap-2">
            <Icon className="mt-0.5 size-4 shrink-0 text-accent" />
            {text}
          </li>
        ))}
      </ul>
      {examples.length > 0 && (
        <div className="mt-6 text-left">
          <h2 className={EYEBROW}>Try asking</h2>
          <ul className="mt-2 flex flex-col gap-2">
            {examples.map((example) => (
              <li key={example}>
                <button
                  type="button"
                  onClick={() => onAsk(example)}
                  className="flex min-h-11 w-full cursor-pointer items-center gap-2 rounded-xl border border-border bg-surface px-3 py-2 text-left text-sm text-fg transition-colors hover:border-ring hover:bg-surface-muted"
                >
                  <MessageIcon className="size-4 shrink-0 text-accent" />
                  {example}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </EmptyState>
  );
}

/** Three pulsing dots: the answer is being worked on. Decorative. */
function TypingDots() {
  return (
    <span aria-hidden className="flex gap-1">
      {[0, 150, 300].map((delay) => (
        <span
          key={delay}
          className="size-1.5 animate-pulse rounded-full bg-primary"
          style={{ animationDelay: `${delay}ms` }}
        />
      ))}
    </span>
  );
}

function QuestionHeading({ question }: { question: string }) {
  return (
    <h2 className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-primary px-4 py-2.5 text-base font-medium break-words text-on-primary">
      {question}
    </h2>
  );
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
    <section className="space-y-5">
      {answer.found ? (
        <AnswerText turn={turn} text={answer.answer} />
      ) : (
        <p className="flex gap-2 rounded-xl bg-surface-muted px-4 py-3 text-fg-muted">
          <SearchIcon className="mt-1 size-4 shrink-0" />
          <span>{answer.answer}</span>
        </p>
      )}
      {answer.served_by && (
        <p className="text-xs text-fg-muted">Answered by {describeProvider(answer.served_by)}</p>
      )}
      {player && <YouTubePlayer position={player} />}
      {answer.citations.length > 0 && (
        <div className="space-y-3">
          <h3 className={EYEBROW}>Citations</h3>
          <ol className="space-y-3">
            {answer.citations.map((c) => (
              <li
                key={c.number}
                id={`citation-${turn}-${c.number}`}
                className="rounded-xl border border-border bg-surface p-4 shadow-sm transition-colors target:border-accent target:ring-1 target:ring-accent"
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

const QUOTE_CLASS = "border-l-2 border-accent pl-3 leading-7 text-fg";

/** A Citation's quote in the original language and, when the question was asked in another
 * language, its translation, so the user can check one against the other. */
function CitationQuote({ citation: c }: { citation: Citation }) {
  if (c.translated_quote === null) {
    return <blockquote className={`mt-3 ${QUOTE_CLASS}`}>{c.quote}</blockquote>;
  }
  return (
    <div className="mt-3 space-y-2">
      <blockquote className={QUOTE_CLASS}>{c.quote}</blockquote>
      <div className="pl-3.5">
        <p className={`flex items-center gap-1.5 ${EYEBROW}`}>
          <LanguagesIcon className="size-3.5" />
          Translation
        </p>
        <p className="mt-0.5 leading-7 text-fg-muted italic">{c.translated_quote}</p>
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
    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
      <span className="flex min-w-0 items-baseline gap-2">
        <span className={MARKER_CLASS}>[{c.number}]</span>
        <span className="min-w-0">
          <span className="font-medium break-words text-fg">{c.source_title}</span>
          {c.channel && <span className="text-fg-muted"> · {c.channel}</span>}
        </span>
      </span>
      <span className="flex flex-wrap items-center gap-2">
        {videoId ? (
          <>
            <button
              type="button"
              onClick={() => onPlay(c, videoId)}
              aria-label={`Play ${c.source_title} from ${formatTimestamp(c.start_seconds)}`}
              className={TIMESTAMP_CLASS}
            >
              <PlayIcon className="size-3" />
              {span}
            </button>
            <Link
              href={transcriptHref}
              className="inline-flex min-h-10 items-center gap-1 rounded-md px-1 text-xs sm:min-h-8 text-fg-muted hover:text-fg hover:underline"
            >
              <FileTextIcon className="size-3.5" />
              Transcript
            </Link>
          </>
        ) : (
          <Link href={transcriptHref} className={TIMESTAMP_CLASS}>
            <FileTextIcon className="size-3.5" />
            {span}
          </Link>
        )}
        <span className="text-xs text-fg-muted">score {c.score.toFixed(2)}</span>
      </span>
    </div>
  );
}
