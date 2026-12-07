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

Then open <http://localhost:3000>, upload an audio or video file, and watch it move through `queued → transcribing → ready`. Open it to read the timestamped transcript.

By default, transcription runs locally with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (the model is downloaded on first use). To use Groq's free Whisper API instead, copy `.env.example` to `.env` and set `ECHOLENS_TRANSCRIBER=groq` and `ECHOLENS_GROQ_API_KEY`.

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
uv run pytest -m contract  # opt-in: real transcription providers (downloads a model / uses a Groq key)
uv run ruff check . && uv run mypy
uv run uvicorn echolens.api:create_app --factory --reload
# The ingestion worker runs in Docker (`docker compose up worker`): arq's signal handling needs Linux.

# Frontend
cd frontend
npm install
npm run dev
```

Configuration lives in `ECHOLENS_*` environment variables; see [`.env.example`](.env.example).

## Architecture decisions

Architecture decisions are recorded in [`docs/adr/`](docs/adr/).

## License

[MIT](LICENSE)
