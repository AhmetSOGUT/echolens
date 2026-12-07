FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra local --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev --extra local

ENV PATH="/app/.venv/bin:$PATH" \
    ECHOLENS_DATA_DIR=/data \
    HF_HOME=/models \
    ECHOLENS_MODEL_CACHE_DIR=/models/fastembed
# Named volumes mounted at /data and /models inherit this ownership on first use.
RUN useradd --system --uid 1001 echolens \
    && mkdir -p /data /models \
    && chown echolens /data /models
USER echolens
EXPOSE 8000

CMD ["uvicorn", "echolens.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
