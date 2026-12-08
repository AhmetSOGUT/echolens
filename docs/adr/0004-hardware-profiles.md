# 4. Hardware Profiles are written into `.env`; the download set follows from the config

- Status: accepted
- Date: 2026-12-08

## Context

`echolens setup` (#15) recommends a Hardware Profile from the machine's hardware, writes its provider chains to an editable config file, asks only for the keys the profile needs and downloads only its models. EchoLens already reads its configuration from `ECHOLENS_*` variables, from `.env` or Docker Compose's `env_file`, and the user's Docker stack runs from the same `.env`.

## Decision

- **The config file is `.env`.** Setup updates the profile's settings in place and appends the ones that aren't there, keeping every other line and comment. The profile is recorded as `ECHOLENS_HARDWARE_PROFILE`, but nothing reads it back: the settings it wrote are the configuration, and editing them later is the point. A second config format would have meant two sources of truth.
- **Recommendation**: less than 8 GB of RAM → `cloud-free` (local models would crowd out the stack); an NVIDIA GPU with ≥ 7.5 GB of VRAM → `gpu-8gb+`; ≥ 3.5 GB → `gpu-4gb`; otherwise 4+ CPU cores → `cpu-lite`, fewer → `cloud-free`. Only NVIDIA GPUs count: faster-whisper (CTranslate2) runs on CUDA, and nothing else uses a GPU. Thresholds sit a little under 4 and 8 GB because cards report slightly less than their nominal size.
- **The download set is derived from the configuration** (`required_models`), not listed per profile: Whisper when `faster-whisper` is in the transcription chain, the embedding model when the embedder is local, the Ollama model when `ollama` is in the generation chain. So `echolens download-models` downloads exactly what an edited `.env` needs, and runs inside Docker, where the models belong (the host's model cache is not the containers').
- **Keys follow the same rule**: a key is asked for when its provider is in one of the profile's chains or is its embedder. Enter skips it (or keeps one already in `.env`); a capability left with no provider that can serve is flagged, not refused, since the key can be added later.
- **Privacy**: the warning names the profile's providers whose free tiers may train on what they are sent (Gemini, OpenRouter's free models). Groq states it doesn't.
- **`gpu-8gb+` answers with Ollama**, through its OpenAI-compatible API (the same chat client as the free APIs). Ollama not running, or without the model, is "not set up", so a chain with free APIs after it falls back. Ollama runs on the host; Docker Compose reaches it at `host.docker.internal`.
- **GPU profiles set `COMPOSE_FILE`** to add `docker-compose.gpu.yml` (the worker with the GPU and the CUDA libraries), so plain `docker compose up` follows the profile.

## Consequences

- Setup runs on the host (it needs `nvidia-smi`; a container sees no GPU unless given one), and Docker users download models with `docker compose run --rm worker echolens download-models`.
- Changing profile changes the embedder for `cloud-free` (Gemini) versus the others (local bge-m3), which needs a re-index (ADR 0003).
- Reranking (#18) added the reranker to the profiles (local in all but `cloud-free`) and to `required_models` (ADR 0006).
