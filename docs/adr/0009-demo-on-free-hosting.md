# 9. The demo runs on a Hugging Face Space with its data services inside, deployed by a wizard

- Status: accepted, not deployed: since this was written, Docker Spaces need Hugging Face's paid plan (deploying returns 402), so the hosted demo was cancelled. The code stays for anyone with that plan.
- Date: 2026-12-08

## Context

The public demo (#22) must cost nothing: the frontend on Vercel's free tier, the backend on a free Hugging Face Space (2 vCPU, 16 GB RAM, no GPU). A Space runs one Docker container, sleeps when idle, and loses its disk when it restarts. The backend needs PostgreSQL, Qdrant and Redis, and starts from the demo archive's bundle (ADR 0008). Only the maintainer can create the accounts and keys, and they do it rarely, so the steps must be written down where they can be followed rather than remembered.

## Decision

- **PostgreSQL, Qdrant and Redis run inside the Space's container**, on localhost, started by `deploy/space/start.sh`, rather than on free managed services (Neon, Qdrant Cloud). The demo then needs no other account, no connection secrets, and no service that sleeps on its own schedule; the archive is small and read-only, so nothing needs to outlive a restart. Qdrant's binary is copied from its official image; PostgreSQL and Redis come from Debian. Redis serves nothing in read-only mode, but the readiness check expects it.
- **Every start imports the bundle into an empty archive.** The disk is gone after a restart anyway, and importing takes seconds; the API starts only after it, so a visitor never sees a half-loaded library. A failed import stops the Space, which shows the reason in its logs.
- **The models are baked into the image** (`echolens download-models` at build), so a woken Space answers without downloading 2.8 GB. Measured locally with a one-recording bundle: up in 19 s, the first question in 25 s (the models load), later ones in about 6 s, using 2.8 GB of memory.
- **The demo's settings are the image's environment**: read-only, `cc-only`, 5 questions a minute per visitor, one trusted proxy (the Space's). The Space's variables carry what depends on the bundle (the embedder and its model, and the example questions written for its corpus, from `ECHOLENS_EXAMPLE_QUESTIONS` in `.env`) and the frontend's address for CORS; its secrets carry the provider keys.
- **`echolens space deploy` does the deployment**, behind a `SpaceHost` interface (Hugging Face's API, or a fake in tests). It uploads the backend's code, `deploy/space/` and the bundle as the Space's files, deleting what an earlier deployment left, and refuses before changing anything when the bundle's embedding model isn't the configured one, no provider key is set, or the bundle is searched with Gemini embeddings and there is no Gemini key. `echolens space allow-origin` sets the CORS origin once the frontend has an address.
- **`scripts/deploy-demo.sh` is the wizard** (built with the `wizard` skill): five stages, from the Hugging Face account to asking the live demo a question. It opens each page, says what to click, saves what it captures in `.env`, and runs the two commands. Vercel is set up in its dashboard (import the repository, root directory `frontend`, `NEXT_PUBLIC_API_URL`), which also redeploys it on every push to `main`.

## Consequences

- The Space's files are public, the bundle included; the demo corpus is Creative Commons, so it may be.
- The image is large (Python, the models, three services) and its first build takes about 15 minutes; later deployments rebuild only the layers that changed.
- A woken Space spends about 20 s starting before the "waking up" screen gives way.
- `HF_TOKEN` is saved in `.env`, which Docker Compose passes to the local containers too; they don't use it.
- How many proxies the Space puts in front of the API is assumed to be one; if visitors share a rate limit on the live demo, `ECHOLENS_TRUSTED_PROXIES` is the setting to check.
