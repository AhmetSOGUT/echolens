# 1. Core stack: FastAPI + Next.js monorepo on Qdrant, PostgreSQL and Redis

- Status: accepted
- Date: 2026-12-07

## Context

EchoLens is a self-hosted RAG engine for video and podcast archives. It must run with one command on a modest machine (a 4 GB GPU at the low end), at zero cost, and look and behave like a production system. Most of the work (transcription, embedding, reranking, LLM calls) lives in the Python ML ecosystem. The answer UI needs rich interaction: streaming answers, and Citations that seek an embedded player.

## Decision

- **Monorepo:** a `backend/` (Python), a `frontend/` (Next.js), and later `evals/` and `docs/adr/`, all started together with a root `docker-compose.yml`.
- **Backend:** Python 3.12 and async FastAPI, managed with `uv`. Python gives direct access to Whisper, `bge-m3`, rerankers and every LLM SDK. Go or Rust would add a language boundary without removing the real bottleneck, which is model and API latency.
- **Frontend:** Next.js (React and TypeScript) with Tailwind. It supports a polished product UI with streaming and player control, unlike quick prototyping tools such as Streamlit.
- **Vector store: Qdrant.** It stores dense and sparse vectors in one collection, which enables hybrid retrieval, and supports payload filters for Collection scoping.
- **Relational store: PostgreSQL.** It holds Sources, Collections, Transcript Segments and ingestion jobs.
- **Queue: Redis.** It backs background ingestion jobs.
- **Configuration:** `ECHOLENS_*` environment variables, loaded by `pydantic-settings`.
- **Testing:** HTTP API tests run the app in-process against real PostgreSQL, Qdrant and Redis, provided by `docker compose` locally and service containers in CI. External AI providers are replaced by fakes behind their interfaces.

## Consequences

- One `docker compose up` starts everything; CI mirrors the same services.
- The project spans two languages (Python and TypeScript), which is a reasonable cost for the best fit on each side.
- PostgreSQL is exposed on host port 5433 by default to avoid clashing with a locally installed PostgreSQL.
