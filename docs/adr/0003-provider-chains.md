# 3. Provider chains fall back on unavailability only; embeddings have no chain

- Status: accepted
- Date: 2026-12-08

## Context

The spec asks for an ordered chain of providers per capability (transcribe, embed, rerank, generate): when one hits its rate limit or quota, the next takes over, and the serving provider is reported (#14). Free tiers run out at different times, so the chains keep EchoLens working at zero cost.

Two things don't fit a plain "try the next one" loop:

- **Embeddings.** Each embedding model has its own vector space. Chunks indexed with bge-m3 can't be searched with a Gemini query vector, and mixing both in one Qdrant collection would silently return nonsense.
- **Streaming answers.** Once a provider has started streaming an answer, its words are on the user's screen. Another provider's answer would not continue them.

## Decision

- A provider is **unavailable** when its rate limit or quota is hit (HTTP 429; 402 when out of credits; an error event before any content, which is how OpenRouter's free models report rate limits), when it is overloaded (HTTP 503), or when it isn't set up (no API key, local model not installed). Each capability's errors have an `…Unavailable` subclass that also inherits `ProviderUnavailable`. Only these move to the next provider. Other errors (a bad request, an unreadable reply, a network failure) stop, as before: another provider would not fix them.
- Chains are comma-separated settings, tried in order: `ECHOLENS_TRANSCRIPTION_CHAIN` (default `faster-whisper`: audio stays on the machine unless the user opts in; the `gpu-4gb` profile's `groq,faster-whisper` is for `echolens setup` (#15) to write) and `ECHOLENS_GENERATION_CHAIN` (default `groq,gemini,openrouter`). The generation chain serves answers, follow-up rewriting and speaker names (and, since #17, the evaluation's judge and question drafter). Groq, Gemini and OpenRouter are all reached through their OpenAI-compatible chat APIs, so they share one client.
- An answer's provider serves once its stream yields the first piece. Unavailability after that is an ordinary error.
- Transcription falls back per recording: a provider that becomes unavailable part-way hands the whole recording to the next one, which may split it differently.
- When every provider is unavailable, the error names each provider and why, and when its limit resets if the provider said (a `Retry-After` header, or the `retryDelay` in a Google API error body).
- The settings these replace (`ECHOLENS_TRANSCRIBER`, `ECHOLENS_GENERATOR`, `ECHOLENS_GENERATOR_MODEL`) are no longer read; setting one warns with the name of its replacement.
- **Embeddings have no chain.** `ECHOLENS_EMBEDDER` picks one embedder (`local` bge-m3, or `gemini`). Switching means re-indexing; the index refuses vectors of another dimension with a message saying so.
- **Reranking** doesn't exist yet. When it lands (#18), it gets a chain like generation: a reranker only reorders, so any reranker can stand in for another. *Superseded by ADR 0006: reranking landed as one setting, local or none, not a chain.*

## Consequences

- With the defaults, an installation with only a Gemini key answers questions: Groq is skipped as unavailable.
- A Groq rate limit mid-recording wastes the parts Groq already transcribed; the next provider starts the recording over. Recordings are rarely split, and keeping parts from two providers would mix their segmentations.
- Gemini's `gemini-embedding-001` (3072 dimensions) can't be confused with bge-m3 (1024): the dimension check catches a switch. An embedding model with bge-m3's dimension would not be caught; the index doesn't record which model built it yet.
- Rate limits that stop a stream half-way still fail the answer. The user can ask again, and the exhausted provider will be skipped only if it still reports itself unavailable.
