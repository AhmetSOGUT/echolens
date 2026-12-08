FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# `--extra local --extra gpu` adds the CUDA libraries (docker-compose.gpu.yml sets it).
ARG EXTRAS="--extra local"

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev $EXTRAS --no-install-project

COPY src ./src
RUN uv sync --frozen --no-dev $EXTRAS

# LD_LIBRARY_PATH: where the `gpu` extra puts cuBLAS and cuDNN (absent, and harmless, in the
# CPU image).
ENV PATH="/app/.venv/bin:$PATH" \
    LD_LIBRARY_PATH=/app/.venv/lib/python3.12/site-packages/nvidia/cublas/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cudnn/lib \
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
