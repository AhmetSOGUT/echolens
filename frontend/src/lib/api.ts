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

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(response.status, body?.detail ?? `Request failed (${response.status})`);
  }
  return (await response.json()) as T;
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
  addYouTubeVideo: (url: string) =>
    request<{ source: Source }>("/sources/youtube", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    }),
  ask: (question: string) =>
    request<Answer>("/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    }),
};

/** Job statuses of a Source that is still being ingested. */
export const IN_PROGRESS: ReadonlySet<JobStatus> = new Set([
  "queued",
  "downloading",
  "transcribing",
  "indexing",
]);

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
