"use client";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";

import { useDeployment } from "@/components/backend-gate";
import { ConversationList } from "@/components/conversation-list";
import { describeScope, ScopePicker } from "@/components/scope-picker";
import {
  buttonClass,
  EmptyState,
  ErrorMessage,
  errorMessage,
  EYEBROW,
  FileTextIcon,
  LanguagesIcon,
  MessageIcon,
  PanelLeftIcon,
  PlayIcon,
  SearchIcon,
  SendIcon,
  SlidersIcon,
  Spinner,
  XIcon,
} from "@/components/ui";
import { YouTubePlayer, type PlayerPosition } from "@/components/youtube-player";
import { historyOf, useMediaQuery, type Turn } from "@/lib/conversation";
import {
  api,
  describeProvider,
  formatTimestamp,
  IN_PROGRESS,
  timestampHref,
  type Answer,
  type Citation,
  type Collection,
  type Conversation,
  type Source,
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

/** Which side pane is open as a drawer, on a screen too narrow to show it beside the
 * conversation. */
type Drawer = "conversations" | "sources" | null;

/** The question being answered, and the stored conversation it was asked in (null: a new
 * conversation not stored yet, or a read-only EchoLens, which stores none). */
type Pending = { conversationId: string | null; question: string };

/** Wide enough to show the Sources pane, and the player in it, beside the conversation. */
const WIDE = "(min-width: 1280px)";

/** The Ask screen: past conversations on the left, the conversation in the middle, and the
 * Sources it searches (and the player) on the right. The open conversation is in the URL
 * (`/ask?c=<id>`), so it survives a reload and can be linked to. */
export function AskView() {
  const router = useRouter();
  const pathname = usePathname();
  const requested = useSearchParams().get("c");
  const { read_only: readOnly, example_questions: examples } = useDeployment();
  const wide = useMediaQuery(WIDE);

  const [conversations, setConversations] = useState<Conversation[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  /** The open conversation: its id once stored (null for a new one) and its turns. */
  const [current, setCurrent] = useState<{ id: string | null; turns: Turn[] }>({ id: null, turns: [] });
  /** The id of the stored conversation that could not be opened, and why. */
  const [loadError, setLoadError] = useState<{ id: string; message: string } | null>(null);
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  /** The pending answer's text so far, while it streams in. */
  const [streamed, setStreamed] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** The embedded player, and the turn whose Citation started it. */
  const [player, setPlayer] = useState<{ turn: number; position: PlayerPosition } | null>(null);
  /** The ready Sources, which can be asked about; null while they load. */
  const [sources, setSources] = useState<Source[] | null>(null);
  const [inProgress, setInProgress] = useState(0);
  const [sourcesError, setSourcesError] = useState<string | null>(null);
  const [collections, setCollections] = useState<Collection[]>([]);
  /** The ticked Sources: none for the whole archive. */
  const [chosen, setChosen] = useState<string[]>([]);
  const [drawer, setDrawer] = useState<Drawer>(null);
  /** The open conversation's id, for answers that arrive after another one was opened. */
  const openId = useRef<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const filter = useRef<HTMLInputElement>(null);
  const questionField = useRef<HTMLInputElement>(null);

  const refreshConversations = useCallback(() => {
    if (readOnly) return;
    api.listConversations().then(
      (list) => {
        setConversations(list);
        setListError(null);
      },
      (err: unknown) => setListError(errorMessage(err, "Could not load the conversations")),
    );
  }, [readOnly]);

  useEffect(refreshConversations, [refreshConversations]);

  useEffect(() => {
    api.listSources().then(
      (all) => {
        setSources(all.filter((s) => s.status === "ready"));
        setInProgress(all.filter((s) => IN_PROGRESS.has(s.status)).length);
      },
      (err: unknown) => setSourcesError(errorMessage(err, "Could not load the sources")),
    );
    // Without them, Sources are still ticked one by one.
    api.listCollections().then(setCollections, () => setCollections([]));
  }, []);

  // Open the conversation the URL names, or a new one when it names none (e.g. going back).
  useEffect(() => {
    if (readOnly || requested === openId.current) return;
    let cancelled = false;
    (requested === null ? Promise.resolve(null) : api.getConversation(requested)).then(
      (stored) => {
        if (cancelled) return;
        openId.current = stored?.id ?? null;
        setCurrent({ id: stored?.id ?? null, turns: stored?.turns ?? [] });
        if (stored) setChosen(stored.source_ids ?? []);
        setPlayer(null);
        setError(null);
        setLoadError(null);
      },
      (err: unknown) => {
        if (!cancelled && requested !== null)
          setLoadError({ id: requested, message: errorMessage(err, "Could not open the conversation") });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [requested, readOnly]);

  // Close a drawer with Escape.
  useEffect(() => {
    if (!drawer) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setDrawer(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  const shownPending = pending && pending.conversationId === current.id ? pending : null;

  // A question being answered scrolls into view; then its answer is read from the top.
  useEffect(() => {
    if (shownPending) scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [shownPending]);
  useEffect(() => {
    scroller.current?.querySelector("[data-testid=turn]:last-child")?.scrollIntoView({ block: "start" });
  }, [current.turns.length]);

  /** The ticked Sources that still exist. */
  const scope = sources ? chosen.filter((id) => sources.some((s) => s.id === id)) : chosen;
  const loading = !readOnly && requested !== current.id && loadError?.id !== requested;
  const failedToOpen = !readOnly && requested !== null && loadError?.id === requested;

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

  function openSources() {
    setDrawer("sources");
    requestAnimationFrame(() => filter.current?.focus());
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void ask(question.trim());
  }

  async function ask(asked: string) {
    if (!asked || pending !== null || loading || failedToOpen) return;
    let id = current.id;
    const turns = current.turns;
    const sourceIds = scope.length ? scope : null;
    setPending({ conversationId: id, question: asked });
    setQuestion("");
    setError(null);
    setStreamed("");
    try {
      if (!readOnly && id === null) {
        // The first question of a new conversation stores it, and puts it in the URL.
        const created = await api.createConversation(sourceIds);
        id = created.id;
        openId.current = id;
        setCurrent((c) => ({ ...c, id: created.id }));
        setPending({ conversationId: id, question: asked });
        router.replace(`${pathname}?c=${id}`, { scroll: false });
      }
      const askedIn = id;
      const answer = await api.ask(
        asked,
        readOnly ? { sourceIds, history: historyOf(turns) } : { sourceIds, conversationId: askedIn },
        (text) => {
          if (openId.current === askedIn) setStreamed(text);
        },
      );
      if (openId.current === askedIn) setCurrent((c) => ({ ...c, turns: [...c.turns, { question: asked, answer }] }));
    } catch (err) {
      if (openId.current === id) {
        setError(errorMessage(err, "Could not get an answer"));
        setQuestion(asked); // to ask it again
      }
    } finally {
      setPending(null);
      setStreamed(null);
      refreshConversations();
    }
  }

  /** Start a new conversation, keeping the ticked Sources. */
  function newConversation() {
    setDrawer(null);
    openId.current = null;
    setCurrent({ id: null, turns: [] });
    setPlayer(null);
    setError(null);
    setLoadError(null);
    if (requested !== null) router.push(pathname);
    questionField.current?.focus();
  }

  function deleted(id: string) {
    refreshConversations();
    if (id === current.id) newConversation();
  }

  const empty = current.turns.length === 0 && shownPending === null;
  const title = current.turns[0]?.question ?? shownPending?.question ?? "Ask the archive";

  return (
    <div className="flex h-[calc(100dvh-3.5rem-1px)] w-full">
      {drawer && (
        // The scrim behind a drawer: black, as behind the video, so it dims in both modes.
        <div
          aria-hidden
          onClick={() => setDrawer(null)}
          className={`fixed inset-0 z-40 bg-black/50 ${drawer === "conversations" ? "lg:hidden" : "xl:hidden"}`}
        />
      )}

      <aside
        id="ask-conversations"
        aria-label="Conversations"
        className={`${drawer === "conversations" ? "flex" : "hidden"} fixed inset-y-0 left-0 z-50 w-[min(18rem,85vw)] flex-col border-r border-border bg-surface shadow-lg lg:static lg:z-auto lg:flex lg:w-72 lg:shrink-0 lg:shadow-none`}
      >
        <DrawerHeader title="Conversations" className="lg:hidden" onClose={() => setDrawer(null)} />
        <ConversationList
          conversations={conversations}
          error={listError}
          currentId={current.id}
          readOnly={readOnly}
          busy={pending !== null}
          onNew={newConversation}
          onDeleted={deleted}
          onOpen={() => setDrawer(null)}
        />
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center gap-2 border-b border-border px-2 sm:px-4">
          <button
            type="button"
            onClick={() => setDrawer("conversations")}
            aria-controls="ask-conversations"
            aria-expanded={drawer === "conversations"}
            className={`${buttonClass("ghost", "sm")} lg:hidden`}
          >
            <PanelLeftIcon />
            <span className="sr-only sm:not-sr-only">Conversations</span>
          </button>
          <h1 className="min-w-0 flex-1 truncate px-1 text-sm font-medium text-fg">{title}</h1>
          <button
            type="button"
            onClick={openSources}
            aria-controls="ask-sources"
            aria-expanded={drawer === "sources"}
            className={`${buttonClass("ghost", "sm")} xl:hidden`}
          >
            <SlidersIcon />
            <span className="sr-only">Search in:</span>
            {describeScope(scope)}
          </button>
        </div>

        <div ref={scroller} className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-3xl space-y-10 px-4 py-8 sm:px-6">
            {failedToOpen ? (
              <div className="space-y-3">
                <ErrorMessage>{loadError?.message}</ErrorMessage>
                <button type="button" onClick={newConversation} className={buttonClass("secondary", "sm")}>
                  Start a new conversation
                </button>
              </div>
            ) : loading ? (
              <ConversationSkeleton />
            ) : (
              <>
                {empty && <AskEmptyState examples={examples} onAsk={ask} />}

                {current.turns.length > 0 && (
                  <ol className="space-y-10">
                    {current.turns.map((turn, i) => (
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
                          player={!wide && player?.turn === i + 1 ? player.position : null}
                          onPlay={play}
                        />
                      </li>
                    ))}
                  </ol>
                )}

                {shownPending && (
                  <section aria-live="polite" className="space-y-4">
                    <QuestionHeading question={shownPending.question} />
                    {streamed ? (
                      <AnswerText turn={current.turns.length + 1} text={streamed} streaming />
                    ) : (
                      <p className="flex items-center gap-2 text-sm text-fg-muted">
                        <TypingDots />
                        Searching {scope.length ? describeScope(scope) : "the archive"}…
                      </p>
                    )}
                  </section>
                )}

                {error && <ErrorMessage>{error}</ErrorMessage>}
              </>
            )}
          </div>
        </div>

        <div className="shrink-0 px-4 pt-2 pb-[max(1rem,env(safe-area-inset-bottom))] sm:px-6">
          <form
            onSubmit={submit}
            className="mx-auto w-full max-w-3xl rounded-2xl border border-border-strong bg-surface p-2 shadow-lg transition-colors focus-within:border-ring"
          >
            <div className="flex items-center gap-2">
              <label htmlFor="question" className="sr-only">
                Question
              </label>
              <input
                ref={questionField}
                id="question"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder={current.turns.length ? "Ask a follow-up…" : "What did they say about…?"}
                maxLength={2000}
                autoComplete="off"
                className="min-h-11 min-w-0 flex-1 rounded-lg bg-transparent px-3 text-base text-fg outline-none placeholder:text-fg-muted focus-visible:outline-none"
              />
              <button
                type="submit"
                disabled={pending !== null || loading || failedToOpen || !question.trim()}
                className={buttonClass("primary")}
              >
                {pending !== null ? <Spinner /> : <SendIcon />}
                {pending !== null ? "Searching…" : "Ask"}
              </button>
            </div>
            <div className="mt-1 flex items-center gap-1.5 border-t border-border px-3 pt-1.5 text-xs text-fg-muted">
              <SlidersIcon className="size-3.5 shrink-0" />
              <span>Searching</span>
              <button
                type="button"
                onClick={openSources}
                aria-label={`Searching ${describeScope(scope)}: choose sources`}
                className="min-h-8 cursor-pointer rounded-md px-1 font-medium text-accent hover:underline"
              >
                {describeScope(scope)}
              </button>
            </div>
          </form>
        </div>
      </div>

      <aside
        id="ask-sources"
        aria-label="Sources to search"
        className={`${drawer === "sources" ? "flex" : "hidden"} fixed inset-y-0 right-0 z-50 w-[min(20rem,85vw)] flex-col border-l border-border bg-surface shadow-lg xl:static xl:z-auto xl:flex xl:w-80 xl:shrink-0 xl:shadow-none`}
      >
        <DrawerHeader title="Sources" className="xl:hidden" onClose={() => setDrawer(null)} />
        {wide && player && (
          <div className="border-b border-border p-4">
            <YouTubePlayer position={player.position} />
          </div>
        )}
        <ScopePicker
          ref={filter}
          sources={sources}
          inProgress={inProgress}
          error={sourcesError}
          collections={collections}
          chosen={scope}
          onChange={setChosen}
        />
      </aside>
    </div>
  );
}

/** The title bar of a side pane shown as a drawer, with its close button. */
function DrawerHeader({ title, className, onClose }: { title: string; className: string; onClose: () => void }) {
  return (
    <div className={`flex h-12 shrink-0 items-center justify-between border-b border-border pr-2 pl-4 ${className}`}>
      <p className="text-sm font-medium text-fg">{title}</p>
      <button type="button" onClick={onClose} aria-label={`Close ${title}`} className={buttonClass("ghost", "sm")}>
        <XIcon />
      </button>
    </div>
  );
}

/** A conversation loading: a question and an answer in grey. */
function ConversationSkeleton() {
  return (
    <div aria-busy className="space-y-4">
      <span className="sr-only">Opening the conversation…</span>
      <span aria-hidden className="ml-auto block h-10 w-1/2 animate-pulse rounded-2xl bg-surface-muted" />
      <span aria-hidden className="block h-4 w-full animate-pulse rounded-md bg-surface-muted" />
      <span aria-hidden className="block h-4 w-5/6 animate-pulse rounded-md bg-surface-muted" />
      <span aria-hidden className="block h-4 w-2/3 animate-pulse rounded-md bg-surface-muted" />
    </div>
  );
}

const HINTS = [
  { icon: LanguagesIcon, text: "Ask in any language: quotes come in the original, with a translation." },
  { icon: PlayIcon, text: "Every claim cites a Timestamp that starts the recording at that second." },
  { icon: MessageIcon, text: "Ask follow-ups. Conversations are kept: reopen one from the list to continue it." },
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
                  className={`${buttonClass("secondary")} w-full justify-start! py-2 text-left whitespace-normal!`}
                >
                  <MessageIcon className="size-4 shrink-0 text-fg-muted" />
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
      </span>
    </div>
  );
}
