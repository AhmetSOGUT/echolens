# EchoLens

**Ask your video and podcast archive anything, in your own language, and get answers that jump to the exact second.**

EchoLens is an open-source, self-hosted RAG engine for video and podcast archives. It transcribes recordings with timing, indexes them for hybrid search, and answers questions with Citations that start the player at the exact moment something was said. It works across languages: ask in Turkish, get answers from English podcasts. It adapts to the hardware it runs on and can run entirely at zero cost.

![The Ask screen: one Source ticked, a question in Turkish about an English talk, the answer citing its passage with the quote translated into Turkish, and its Timestamp playing the video from 8:10](docs/images/demo.gif)

- **Answers you can check.** Every claim cites a passage of a transcript, and its Timestamp plays the recording from that second.
- **Across languages.** Questions and recordings don't have to share a language; bge-m3 embeds both into one space.
- **Finds exact terms too.** Hybrid search fuses meaning with keywords (names, acronyms, version numbers), then reranks.
- **Free to run.** Local models where the hardware allows, free API tiers where it doesn't, each behind a provider chain that falls back when one is rate limited.

## How it works

```mermaid
flowchart LR
    subgraph Ingest
        A[YouTube URL<br/>or file] --> B[yt-dlp<br/>audio only]
        B --> C[Transcription chain<br/>Whisper / Groq]
        C --> D[Chunks with<br/>Timestamps]
        D --> E[Dense + sparse<br/>embeddings]
    end
    subgraph Ask
        Q[Question] --> R[Follow-up<br/>rewriting]
        R --> S[Hybrid search<br/>RRF]
        S --> T[Reranker]
        T --> G[Generation chain<br/>Groq / Gemini / OpenRouter]
        G --> V[Streamed answer<br/>with Citations]
    end
    E --> QD[(Qdrant)]
    D --> PG[(PostgreSQL)]
    QD --> S
    PG --> V
    V --> P[YouTube player<br/>at the Timestamp]
```

A Next.js UI talks to a FastAPI backend. Ingestion runs as jobs on an arq worker (Redis); transcripts, Sources and Collections live in PostgreSQL and the vectors in Qdrant. Audio is deleted once transcribed, and playback uses YouTube's embedded player.

## Evaluation

Measured on the demo archive: five Creative Commons talks (four English, one Turkish) and 20 reviewed Turkish questions over them, with bge-m3 embeddings. Details and attribution in [`eval/demo/`](eval/demo/README.md); how to measure your own archive in [`eval/`](eval/README.md).

| Search | Recall@1 | Recall@5 | MRR |
|---|---|---|---|
| Dense (meaning only) | 0.85 | 0.95 | 0.900 |
| Hybrid | 0.85 | 0.95 | 0.899 |
| Hybrid + reranker (the default) | **0.95** | 0.95 | **0.957** |

| Answered | Faithfulness | Relevance | Cites the expected passage | Latency (p95) |
|---|---|---|---|---|
| 18 of 20 | 0.917 | 1.000 | 1.000 | 14.5 s |

Answers were judged by the generation chain on Gemini's free tier; the two unanswered follow-ups failed because it was overloaded or rate limited, and the latency includes waiting for it. CI gates retrieval quality on a smaller seed set on every push ([ADR 0005](docs/adr/0005-retrieval-gate-with-gemini-embeddings.md)).

There is no hosted demo: the flow above is recorded from a local run, which takes one command.

## Quick start

Requirements: [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/AhmetSOGUT/echolens.git
cd echolens
docker compose up --build
```

To fit EchoLens to your machine first, run `echolens setup` (needs [uv](https://docs.astral.sh/uv/)) before `docker compose up`:

```bash
cd backend
uv run echolens setup --no-download                    # writes ../.env
cd ..
docker compose run --rm worker echolens download-models  # the profile's models, into Docker's model cache
```

Setup detects your NVIDIA GPU and its VRAM, your RAM and CPU, and recommends a **Hardware Profile**, saying why. Accept it with Enter or pick another:

| Profile | For | Transcription | Embeddings | Reranking | Answers | Downloads |
|---|---|---|---|---|---|---|
| `cloud-free` | little RAM or an old CPU | Groq | Gemini | none | Groq → Gemini → OpenRouter | none |
| `cpu-lite` | no NVIDIA GPU, 8 GB RAM, 4+ cores | Whisper `small` on the CPU | local bge-m3 | local bge-reranker-v2-m3 | Groq → Gemini → OpenRouter | ~3.3 GB |
| `gpu-4gb` | an NVIDIA GPU with 4 GB of VRAM | Groq → Whisper `large-v3-turbo` on the GPU | local bge-m3 | local bge-reranker-v2-m3 | Groq → Gemini → OpenRouter | ~4.6 GB |
| `gpu-8gb+` | an NVIDIA GPU with 8 GB of VRAM or more | Whisper `large-v3` on the GPU | local bge-m3 | local bge-reranker-v2-m3 | Qwen 2.5 7B via [Ollama](https://ollama.com), fully offline | ~10.6 GB |

Setup writes the profile's provider chains to `.env`, where you can edit them later, asks only for the free API keys the profile uses (with where to get each), and warns when a profile can send your content to free tiers that may use it for training (Gemini, OpenRouter). The GPU profiles also point Docker Compose at `docker-compose.gpu.yml`, which gives the worker the GPU. Without Docker, plain `uv run echolens setup` downloads the models right away (with the `local` extra installed).

## Using it

Open <http://localhost:3000>, paste a YouTube video or playlist URL or upload an audio or video file, and watch it move through `queued → transcribing → indexing → ready` (a YouTube video is `downloading` first). Open it to read the timestamped transcript, or ask the archive a question: clicking a Citation's Timestamp starts the embedded YouTube player at that second. Conversations are kept: reopen one from the list beside it to continue it, or start a new one.

A playlist adds each of its videos as its own Source. A video already in the archive is never added twice: adding it again returns the existing Source. If an ingestion fails (a rate limit, a network error), its media is kept and the Source can be retried from the library, or with `POST /sources/{id}/retry`.

For YouTube videos, the background worker downloads only the audio (with [yt-dlp](https://github.com/yt-dlp/yt-dlp)), deletes it once transcribed, and stores the video's metadata: title, channel, description, publish date, duration and license. Playback uses YouTube's embedded player; EchoLens never hosts video.

Multi-hour recordings work with any transcription provider. Audio over the provider's upload limit (25 MB on Groq's free tier) is re-encoded into small mono Opus parts and transcribed part by part, and the Timestamps stay on the recording's own timeline. Audio is deleted once transcribed; set `ECHOLENS_KEEP_AUDIO=true` to keep it in the data directory's `audio/` folder, named by Source id, for re-transcribing later.

EchoLens has no speaker diarization, so a transcript doesn't say who is talking. Instead, an LLM reads each video's title and description and extracts its host and guest names, and answers use them when you ask "who said that?". This uses the generation chain (below); without a provider, or if extraction fails, the video is still ingested, just without names.

Collections group Sources by topic ("AI Podcasts", "Course Recordings"). Pick one when you add a video, playlist or file. On the Ask screen, tick the Sources to ask within (a Collection ticks all of its Sources at once), or tick none to search the whole archive. A Source can be in several Collections; adding a video that is already in the archive into a Collection puts the existing Source in it rather than ingesting it again. Deleting a Collection keeps its Sources. Deleting a Source removes its transcript, its search index entries and any stored audio, so it never shows up in answers again.

Each video's license is checked when it is ingested (YouTube sets licenses per video, not per channel). By default (`ECHOLENS_LICENSE_POLICY=warn`) every video is ingested, and one that isn't Creative Commons shows a warning in the library. With `ECHOLENS_LICENSE_POLICY=cc-only`, as a public demo should run, such videos are refused before anything is downloaded. See [ADR 0010](docs/adr/0010-licensing-policy.md).

> **Downloading content is your responsibility.** You run EchoLens and decide what it downloads. Respect YouTube's Terms of Service and each video's license and copyright.

Without setup, transcription runs locally with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (the model is downloaded on first use). To use Groq's free Whisper API instead, copy `.env.example` to `.env` and set `ECHOLENS_TRANSCRIPTION_CHAIN=groq,faster-whisper` and `ECHOLENS_GROQ_API_KEY`.

Each capability is served by a **provider chain**, tried in order. When a provider hits its rate limit or quota, is overloaded, or has no API key, the next one takes over, and every answer says which provider and model wrote it. Answers, follow-up rewriting and speaker names use `ECHOLENS_GENERATION_CHAIN` (default `groq,gemini,openrouter`; `ollama` is a local option): set a free key for any of them (`ECHOLENS_GROQ_API_KEY`, `ECHOLENS_GEMINI_API_KEY`, `ECHOLENS_OPENROUTER_API_KEY`) and the others are skipped. When every provider is unavailable, the error says why for each, and when its limit resets if it says. Embeddings are not a chain: each model has its own vector space, so `ECHOLENS_EMBEDDER` picks one (`local` bge-m3 or `gemini`); after switching, `echolens reindex` re-embeds the archive from its stored transcripts. See [ADR 0003](docs/adr/0003-provider-chains.md).

Search is **hybrid**: it finds exact terms (names, acronyms, version numbers) as well as meaning, by fusing a dense (bge-m3) and a sparse (BM25-style) ranking in Qdrant with Reciprocal Rank Fusion, then reranking the candidates with `bge-reranker-v2-m3`. An archive indexed by an earlier version is searched by meaning only until `docker compose run --rm worker echolens reindex` rebuilds its index. See [ADR 0006](docs/adr/0006-hybrid-search-and-reranking.md) for the measurements.

A public demo runs with **demo mode**: `ECHOLENS_READ_ONLY=true` refuses every request that would change the archive (adding, retrying, deleting, Collections) while browsing and asking still work, `ECHOLENS_ASK_RATE_LIMIT` caps each visitor's questions per minute (behind a hosting platform's proxy, set `ECHOLENS_TRUSTED_PROXIES=1` so visitors are told apart), and `ECHOLENS_EXAMPLE_QUESTIONS` lists questions the Ask screen suggests. The UI hides what read-only mode refuses, shows each Source's license and original link, and shows a "waking up" screen while a sleeping free backend starts. See [ADR 0007](docs/adr/0007-public-demo-mode.md).

A demo can be **deployed** by `scripts/deploy-demo.sh`, a wizard that walks the maintainer through the Hugging Face and Vercel accounts, the API keys, and the deployment itself: `echolens space deploy` puts the backend and the demo archive's bundle on a free Hugging Face Space, where PostgreSQL, Qdrant and Redis run in the same container, and the frontend runs on Vercel. Run it in Git Bash on Windows, or any shell elsewhere: `bash scripts/deploy-demo.sh`. Docker Spaces now need Hugging Face's paid plan, so it isn't free anymore; see [ADR 0009](docs/adr/0009-demo-on-free-hosting.md).

| Service | URL |
|---|---|
| Web UI | <http://localhost:3000> |
| API | <http://localhost:8000> (OpenAPI docs at `/docs`) |
| Qdrant dashboard | <http://localhost:6333/dashboard> |

## Development

```bash
# Start only the data services
docker compose up -d postgres qdrant redis

# Backend
cd backend
uv sync
uv run pytest              # tests (run against the services above)
uv run pytest -m contract  # opt-in: real providers (downloads a model and a YouTube video / uses the Groq, Gemini and OpenRouter keys that are set)
uv run ruff check . && uv run mypy
uv run uvicorn echolens.api:create_app --factory --reload
# The ingestion worker runs in Docker (`docker compose up worker`): arq's signal handling needs Linux.

# Frontend
cd frontend
npm install
npm run dev

# End-to-end test (Playwright): the real backend with fake providers, on the data services above
npx playwright install chromium
npm run test:e2e
```

Configuration lives in `ECHOLENS_*` environment variables; see [`.env.example`](.env.example).

## Roadmap

v1 is a single-user archive of YouTube videos and uploaded files. Planned for v2:

- **Podcasts:** Spotify and podcast RSS feeds as sources.
- **Channel watching:** new videos on a followed channel or playlist are ingested on their own.
- **Speaker diarization:** transcripts that say who is talking, rather than names guessed from the description.
- **Slide OCR:** text on the slides of a talk, searchable alongside what was said.
- **Accounts and permissions:** several users, each with their own archive and shared Collections.

## Demo corpus

The demo archive is five recordings licensed CC BY on YouTube, by the CMU Database Group, Snorkel AI, CNCF and İstanbul Beykent Üniversitesi; the titles, links and attribution are in [`eval/demo/README.md`](eval/demo/README.md). The repository holds only their machine transcriptions, never the media.

## Architecture decisions

Recorded in [`docs/adr/`](docs/adr/):

1. [Core stack: FastAPI + Next.js on Qdrant, PostgreSQL and Redis](docs/adr/0001-stack.md)
2. [Collections live in PostgreSQL; Qdrant is filtered by their Source ids](docs/adr/0002-collection-scope-by-source-ids.md)
3. [Provider chains fall back on unavailability only; embeddings have no chain](docs/adr/0003-provider-chains.md)
4. [Hardware Profiles are written into `.env`](docs/adr/0004-hardware-profiles.md)
5. [CI gates retrieval quality with Gemini embeddings](docs/adr/0005-retrieval-gate-with-gemini-embeddings.md)
6. [Hybrid search with sparse vectors, fusion and an int8 reranker](docs/adr/0006-hybrid-search-and-reranking.md)
7. [Public demo mode](docs/adr/0007-public-demo-mode.md)
8. [The demo starts from an archive bundle with its vectors](docs/adr/0008-archive-bundles.md)
9. [The demo on a Hugging Face Space, deployed by a wizard](docs/adr/0009-demo-on-free-hosting.md)
10. [Licenses are checked per video, against a deployment-wide policy](docs/adr/0010-licensing-policy.md)
11. [Conversations are stored in PostgreSQL; asking without one stays stateless](docs/adr/0011-stored-conversations.md)

## License

[MIT](LICENSE)
