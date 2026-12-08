# EchoLens

**Ask your video and podcast archive anything, in your own language, and get answers that jump to the exact second.**

EchoLens is an open-source, self-hosted RAG engine for video and podcast archives. It transcribes recordings with timing, indexes them for hybrid search, and answers questions with Citations that start the player at the exact moment something was said. It works across languages: ask in Turkish, get answers from English podcasts. It adapts to the hardware it runs on and can run entirely at zero cost.

> 🚧 Under active development. See the [v1 spec](https://github.com/AhmetSOGUT/echolens/issues/1) and its [tickets](https://github.com/AhmetSOGUT/echolens/issues).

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

Then open <http://localhost:3000>, paste a YouTube video or playlist URL or upload an audio or video file, and watch it move through `queued → transcribing → indexing → ready` (a YouTube video is `downloading` first). Open it to read the timestamped transcript, or ask the archive a question: clicking a Citation's Timestamp starts the embedded YouTube player at that second.

A playlist adds each of its videos as its own Source. A video already in the archive is never added twice: adding it again returns the existing Source. If an ingestion fails (a rate limit, a network error), its media is kept and the Source can be retried from the library, or with `POST /sources/{id}/retry`.

For YouTube videos, the background worker downloads only the audio (with [yt-dlp](https://github.com/yt-dlp/yt-dlp)), deletes it once transcribed, and stores the video's metadata: title, channel, description, publish date, duration and license. Playback uses YouTube's embedded player; EchoLens never hosts video.

Multi-hour recordings work with any transcription provider. Audio over the provider's upload limit (25 MB on Groq's free tier) is re-encoded into small mono Opus parts and transcribed part by part, and the Timestamps stay on the recording's own timeline. Audio is deleted once transcribed; set `ECHOLENS_KEEP_AUDIO=true` to keep it in the data directory's `audio/` folder, named by Source id, for re-transcribing later.

EchoLens has no speaker diarization, so a transcript doesn't say who is talking. Instead, an LLM reads each video's title and description and extracts its host and guest names, and answers use them when you ask "who said that?". This uses the generation chain (below); without a provider, or if extraction fails, the video is still ingested, just without names.

Collections group Sources by topic ("AI Podcasts", "Course Recordings"). Pick one when you add a video, playlist or file, then ask within that Collection or across the whole archive. A Source can be in several Collections; adding a video that is already in the archive into a Collection puts the existing Source in it rather than ingesting it again. Deleting a Collection keeps its Sources. Deleting a Source removes its transcript, its search index entries and any stored audio, so it never shows up in answers again.

Each video's license is checked when it is ingested (YouTube sets licenses per video, not per channel). By default (`ECHOLENS_LICENSE_POLICY=warn`) every video is ingested, and one that isn't Creative Commons shows a warning in the library. With `ECHOLENS_LICENSE_POLICY=cc-only`, as on the public demo, such videos are refused before anything is downloaded.

> **Downloading content is your responsibility.** You run EchoLens and decide what it downloads. Respect YouTube's Terms of Service and each video's license and copyright.

Without setup, transcription runs locally with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (the model is downloaded on first use). To use Groq's free Whisper API instead, copy `.env.example` to `.env` and set `ECHOLENS_TRANSCRIPTION_CHAIN=groq,faster-whisper` and `ECHOLENS_GROQ_API_KEY`.

Each capability is served by a **provider chain**, tried in order. When a provider hits its rate limit or quota, is overloaded, or has no API key, the next one takes over, and every answer says which provider and model wrote it. Answers, follow-up rewriting and speaker names use `ECHOLENS_GENERATION_CHAIN` (default `groq,gemini,openrouter`; `ollama` is a local option): set a free key for any of them (`ECHOLENS_GROQ_API_KEY`, `ECHOLENS_GEMINI_API_KEY`, `ECHOLENS_OPENROUTER_API_KEY`) and the others are skipped. When every provider is unavailable, the error says why for each, and when its limit resets if it says. Embeddings are not a chain: each model has its own vector space, so `ECHOLENS_EMBEDDER` picks one (`local` bge-m3 or `gemini`); after switching, `echolens reindex` re-embeds the archive from its stored transcripts. See [ADR 0003](docs/adr/0003-provider-chains.md).

Search is **hybrid**: it finds exact terms (names, acronyms, version numbers) as well as meaning, by fusing a dense (bge-m3) and a sparse (BM25-style) ranking in Qdrant with Reciprocal Rank Fusion, then reranking the candidates with `bge-reranker-v2-m3`. An archive indexed by an earlier version is searched by meaning only until `docker compose run --rm worker echolens reindex` rebuilds its index. See [ADR 0006](docs/adr/0006-hybrid-search-and-reranking.md) for the measurements.

A public demo runs with **demo mode**: `ECHOLENS_READ_ONLY=true` refuses every request that would change the archive (adding, retrying, deleting, Collections) while browsing and asking still work, `ECHOLENS_ASK_RATE_LIMIT` caps each visitor's questions per minute (behind a hosting platform's proxy, set `ECHOLENS_TRUSTED_PROXIES=1` so visitors are told apart), and `ECHOLENS_EXAMPLE_QUESTIONS` lists questions the Ask screen suggests. The UI hides what read-only mode refuses, shows each Source's license and original link, and shows a "waking up" screen while a sleeping free backend starts. See [ADR 0007](docs/adr/0007-public-demo-mode.md).

The demo is **deployed** by `scripts/deploy-demo.sh`, a wizard that walks the maintainer through the Hugging Face and Vercel accounts, the API keys, and the deployment itself: `echolens space deploy` puts the backend and the demo archive's bundle on a free Hugging Face Space, where PostgreSQL, Qdrant and Redis run in the same container, and the frontend runs on Vercel. Run it in Git Bash on Windows, or any shell elsewhere: `bash scripts/deploy-demo.sh`. See [ADR 0009](docs/adr/0009-demo-on-free-hosting.md).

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

## Architecture decisions

Architecture decisions are recorded in [`docs/adr/`](docs/adr/).

## License

[MIT](LICENSE)
