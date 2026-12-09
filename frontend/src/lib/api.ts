export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type JobStatus = "queued" | "downloading" | "transcribing" | "indexing" | "ready" | "failed";

export type SourceKind = "upload" | "youtube";

/** What YouTube says about a video Source. */
export type Video = {
  video_id: string;
  url: string;
  channel: string;
  description: string;
  published_on: string | null;
  duration_seconds: number | null;
  /** As YouTube reports it; null when it reports none (usually the standard license). */
  license: string | null;
  /** Set when the video isn't Creative Commons: reusing its content may not be allowed. */
  license_warning: string | null;
};

export type Source = {
  id: string;
  kind: SourceKind;
  title: string;
  language: string | null;
  status: JobStatus;
  error: string | null;
  created_at: string;
  video: Video | null;
  /** Who appears in it, as its title and description name them; empty when unknown. */
  hosts: string[];
  guests: string[];
  /** The Collections it is in; empty when none. */
  collection_ids: string[];
};

/** What this EchoLens offers: the public demo is read-only and suggests questions. */
export type Deployment = {
  /** Nothing in the archive can be changed: no adding, retrying or deleting. */
  read_only: boolean;
  example_questions: string[];
};

/** What the API's readiness check reports. */
export type Readiness = {
  status: "ready" | "not_ready";
  checks: Record<string, string>;
};

/** "License: …", as the platform reports it; null means YouTube reports none. */
export function describeLicense(license: string | null): string {
  return `License: ${license ?? "Standard YouTube License"}`;
}

/** A named group of Sources that questions can be scoped to. */
export type Collection = {
  id: string;
  name: string;
  created_at: string;
  source_count: number;
};

export type Job = {
  id: string;
  source_id: string;
  status: JobStatus;
  error: string | null;
};

export type IngestionStarted = { source: Source; job: Job };

/** A video Source, and whether adding it created it or found it already in the archive. */
export type YouTubeVideoAdded = IngestionStarted & { alreadyInArchive: boolean };

export type PlaylistAdded = {
  title: string;
  /** New Sources, queued. */
  added: IngestionStarted[];
  /** Videos already in the archive. */
  existing: IngestionStarted[];
};

export type Segment = {
  start_seconds: number;
  end_seconds: number;
  text: string;
};

export type Transcript = {
  source_id: string;
  language: string | null;
  segments: Segment[];
};

export type Citation = {
  number: number;
  source_id: string;
  source_title: string;
  source_kind: SourceKind;
  /** Video Sources only. */
  channel: string | null;
  /** Video Sources only: the embedded player seeks within this video. */
  video_id: string | null;
  start_seconds: number;
  end_seconds: number;
  /** In the Source's language. */
  quote: string;
  /** Into the question's language; null when the quote is already in it, or untranslated. */
  translated_quote: string | null;
  score: number;
};

export type Answer = {
  found: boolean;
  answer: string;
  citations: Citation[];
  /** What a follow-up was rewritten into and searched for; null for a first question. */
  rewritten_query: string | null;
  /** The provider and model that generated the answer; null when none was asked. */
  served_by: ServedBy | null;
};

/** A provider in a provider chain, as named in its setting (e.g. "groq"), and its model. */
export type ServedBy = { provider: string; model: string };

const PROVIDER_NAMES: Record<string, string> = {
  groq: "Groq",
  gemini: "Gemini",
  openrouter: "OpenRouter",
};

/** "Groq (openai/gpt-oss-120b)" */
export function describeProvider(servedBy: ServedBy): string {
  return `${PROVIDER_NAMES[servedBy.provider] ?? servedBy.provider} (${servedBy.model})`;
}

/** An earlier question in the conversation and the answer it got. */
export type ConversationTurn = {
  question: string;
  answer: string;
};

/** What a question is asked within, and after. */
export type AskScope = {
  sourceIds?: string[] | null;
  collectionId?: string | null;
  /** A stored conversation it continues. */
  conversationId?: string | null;
  /** The conversation so far, when it isn't stored (a read-only EchoLens). */
  history?: ConversationTurn[];
};

/** A stored conversation, as listed. */
export type Conversation = {
  id: string;
  /** The first question; empty until one is asked. */
  title: string;
  /** The Sources its last question was scoped to; null for the whole archive. */
  source_ids: string[] | null;
  created_at: string;
  /** When a question was last added to it. */
  updated_at: string;
  turn_count: number;
};

/** A stored conversation with its questions and answers, oldest first. */
export type StoredConversation = Conversation & {
  turns: { question: string; answer: Answer }[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The response, or an ApiError with the backend's message when it isn't a success. */
async function fetchOk(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(response.status, body?.detail ?? `Request failed (${response.status})`);
  }
  return response;
}

async function requestWithStatus<T>(
  path: string,
  init?: RequestInit,
): Promise<{ status: number; body: T }> {
  const response = await fetchOk(path, init);
  return { status: response.status, body: (await response.json()) as T };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await requestWithStatus<T>(path, init)).body;
}

function sendJson(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

function postJson(body: unknown): RequestInit {
  return sendJson("POST", body);
}

/** For requests answered with 204 No Content. */
async function requestNoContent(path: string, init: RequestInit): Promise<void> {
  await fetchOk(path, init);
}

export const api = {
  /** Answered by the API alone, with no dependency checked: whether it is up at all. */
  getDeployment: (signal?: AbortSignal) => request<Deployment>("/deployment", { signal }),
  listSources: () => request<Source[]>("/sources"),
  getSource: (id: string) => request<Source>(`/sources/${id}`),
  getTranscript: (id: string) => request<Transcript>(`/sources/${id}/transcript`),
  /** Into the Collection `collectionId`, when given. */
  uploadSource: (file: File, collectionId?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (collectionId) form.append("collection_id", collectionId);
    return request<{ source: Source }>("/sources", { method: "POST", body: form });
  },
  /** 200 instead of 202 means the video was already in the archive (it still joins the
   * Collection). */
  addYouTubeVideo: async (url: string, collectionId?: string): Promise<YouTubeVideoAdded> => {
    const { status, body } = await requestWithStatus<IngestionStarted>(
      "/sources/youtube",
      postJson({ url, collection_id: collectionId ?? null }),
    );
    return { ...body, alreadyInArchive: status === 200 };
  },
  addYouTubePlaylist: (url: string, collectionId?: string) =>
    request<PlaylistAdded>("/sources/youtube/playlist", postJson({ url, collection_id: collectionId ?? null })),
  retrySource: (id: string) => request<IngestionStarted>(`/sources/${id}/retry`, { method: "POST" }),
  /** Deletes the Source and all of its data. */
  deleteSource: (id: string) => requestNoContent(`/sources/${id}`, { method: "DELETE" }),
  listCollections: () => request<Collection[]>("/collections"),
  createCollection: (name: string) => request<Collection>("/collections", postJson({ name })),
  renameCollection: (id: string, name: string) =>
    request<Collection>(`/collections/${id}`, sendJson("PATCH", { name })),
  /** Its Sources stay in the archive. */
  deleteCollection: (id: string) => requestNoContent(`/collections/${id}`, { method: "DELETE" }),
  removeFromCollection: (collectionId: string, sourceId: string) =>
    requestNoContent(`/collections/${collectionId}/sources/${sourceId}`, { method: "DELETE" }),
  /** Conversations, the one last asked in first. */
  listConversations: () => request<Conversation[]>("/conversations"),
  getConversation: (id: string) => request<StoredConversation>(`/conversations/${id}`),
  /** Scoped to `sourceIds`, or the whole archive when null. */
  createConversation: (sourceIds: string[] | null) =>
    request<Conversation>("/conversations", postJson({ source_ids: sourceIds })),
  deleteConversation: (id: string) => requestNoContent(`/conversations/${id}`, { method: "DELETE" }),
  /** Within `scope.sourceIds` or the Collection `scope.collectionId`, or the whole archive
   * when neither is given. In a stored conversation (`conversationId`) the question is a
   * follow-up of its turns, and is added to it once answered; otherwise a `history` (the
   * conversation so far, oldest first) makes it a follow-up. Either way it is rewritten with
   * them before the search. Calls `onText` with the answer's text so far as it streams in;
   * resolves to the final Answer, whose text replaces it. */
  ask: async (
    question: string,
    scope: AskScope,
    onText: (text: string) => void,
  ): Promise<Answer> => {
    const init = postJson({
      question,
      collection_id: scope.collectionId ?? null,
      source_ids: scope.sourceIds ?? null,
      conversation_id: scope.conversationId ?? null,
      history: scope.history ?? [],
    });
    const response = await fetchOk("/ask", {
      ...init,
      headers: { ...init.headers, Accept: "text/event-stream" },
    });
    let text = "";
    for await (const { event, data } of serverSentEvents(response)) {
      if (event === "delta") onText((text += (data as { text: string }).text));
      else if (event === "answer") return data as Answer;
      else if (event === "error") throw new ApiError(STREAM_FAILED, (data as { detail: string }).detail);
    }
    throw new ApiError(STREAM_FAILED, "The answer stopped before it was complete.");
  },
};

/** A stream that fails after it began has already answered 200; report it as the JSON Ask
 * endpoint would: 503, the answer is unavailable. */
const STREAM_FAILED = 503;

/** The Server-Sent Events of a streamed response, each `data` parsed as JSON. */
async function* serverSentEvents(
  response: Response,
): AsyncGenerator<{ event: string; data: unknown }> {
  if (!response.body) return;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += value.replace(/\r\n?/g, "\n");
    let end: number;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (data.length) yield { event, data: JSON.parse(data.join("\n")) };
    }
  }
}

/** Job statuses of a Source that is still being ingested. */
export const IN_PROGRESS: ReadonlySet<JobStatus> = new Set([
  "queued",
  "downloading",
  "transcribing",
  "indexing",
]);

/** Whether `url` is a YouTube playlist page (`/playlist?list=…`) rather than a video. The
 * backend decides for certain; this only picks which endpoint to send the URL to. */
export function isPlaylistUrl(url: string): boolean {
  try {
    const parsed = new URL(url.includes("://") ? url : `https://${url}`);
    return parsed.pathname.replace(/\/+$/, "") === "/playlist" && parsed.searchParams.has("list");
  } catch {
    return false;
  }
}

/** The id of the transcript segment that starts at `seconds`. */
export function segmentAnchor(seconds: number): string {
  return `t-${Math.floor(seconds)}`;
}

/** A link to the transcript, scrolled to the segment that starts at `seconds`. */
export function timestampHref(sourceId: string, seconds: number): string {
  return `/sources/${sourceId}#${segmentAnchor(seconds)}`;
}

/** The embedded YouTube player for `videoId`, starting (and playing) at `seconds`. */
export function youtubeEmbedUrl(videoId: string, seconds: number): string {
  const params = new URLSearchParams({ start: String(Math.floor(seconds)), autoplay: "1", rel: "0" });
  return `https://www.youtube-nocookie.com/embed/${encodeURIComponent(videoId)}?${params}`;
}

export function formatTimestamp(totalSeconds: number): string {
  const seconds = Math.floor(totalSeconds);
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const mm = String(m).padStart(h > 0 ? 2 : 1, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}
