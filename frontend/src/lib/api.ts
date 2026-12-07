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
  quote: string;
  score: number;
};

export type Answer = {
  found: boolean;
  answer: string;
  citations: Citation[];
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function requestWithStatus<T>(
  path: string,
  init?: RequestInit,
): Promise<{ status: number; body: T }> {
  const response = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(response.status, body?.detail ?? `Request failed (${response.status})`);
  }
  return { status: response.status, body: (await response.json()) as T };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await requestWithStatus<T>(path, init)).body;
}

function postJson(body: unknown): RequestInit {
  return { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

export const api = {
  listSources: () => request<Source[]>("/sources"),
  getSource: (id: string) => request<Source>(`/sources/${id}`),
  getTranscript: (id: string) => request<Transcript>(`/sources/${id}/transcript`),
  uploadSource: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ source: Source }>("/sources", { method: "POST", body: form });
  },
  /** 200 instead of 202 means the video was already in the archive. */
  addYouTubeVideo: async (url: string): Promise<YouTubeVideoAdded> => {
    const { status, body } = await requestWithStatus<IngestionStarted>("/sources/youtube", postJson({ url }));
    return { ...body, alreadyInArchive: status === 200 };
  },
  addYouTubePlaylist: (url: string) => request<PlaylistAdded>("/sources/youtube/playlist", postJson({ url })),
  retrySource: (id: string) => request<IngestionStarted>(`/sources/${id}/retry`, { method: "POST" }),
  ask: (question: string) => request<Answer>("/ask", postJson({ question })),
};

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
