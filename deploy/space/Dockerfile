# The public demo's backend on a Hugging Face Space (docs/adr/0009-demo-on-free-hosting.md).
# `echolens space deploy` uploads this next to the backend's code and the demo bundle; the
# Space builds it. One container runs PostgreSQL, Qdrant and Redis beside the API, and
# start.sh loads the bundle into them on every start.
FROM qdrant/qdrant:v1.20.0 AS qdrant

FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql redis-server libunwind8 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=qdrant /qdrant/qdrant /usr/local/bin/qdrant
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra local --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --extra local

# The demo: read-only, Creative Commons videos only, a few questions a minute per visitor
# behind the Space's proxy (docs/adr/0007-public-demo-mode.md). Nothing is transcribed
# here, so the transcription chain needs no local model. The embedder and the provider keys
# come from the Space's variables and secrets.
ENV PATH="/app/.venv/bin:$PATH" \
    HF_HOME=/models \
    ECHOLENS_MODEL_CACHE_DIR=/models/fastembed \
    ECHOLENS_DATA_DIR=/tmp/echolens/data \
    ECHOLENS_DATABASE_URL=postgresql://echolens@127.0.0.1:5432/echolens \
    ECHOLENS_QDRANT_URL=http://127.0.0.1:6333 \
    ECHOLENS_REDIS_URL=redis://127.0.0.1:6379/0 \
    ECHOLENS_READ_ONLY=true \
    ECHOLENS_LICENSE_POLICY=cc-only \
    ECHOLENS_ASK_RATE_LIMIT=5 \
    ECHOLENS_TRUSTED_PROXIES=1 \
    ECHOLENS_TRANSCRIPTION_CHAIN=groq

# Spaces run the container as uid 1000.
RUN useradd --create-home --uid 1000 user && mkdir -p /models && chown user /models
USER user

# The default models (bge-m3, the reranker) are baked in so the first question doesn't wait
# for them; start.sh downloads others the Space's variables configure.
RUN echolens download-models

COPY --chown=user start.sh demo.jsonl.gz ./
EXPOSE 7860
CMD ["bash", "start.sh"]
