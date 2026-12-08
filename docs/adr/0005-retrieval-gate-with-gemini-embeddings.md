# 5. CI gates retrieval quality with Gemini embeddings; the full evaluation stays local

- Status: accepted
- Date: 2026-12-08

## Context

The spec asks for retrieval metrics (Recall@k, MRR) on a golden set in CI, failing the build below a threshold, without calling an LLM (#17). It also keeps real providers out of the default test suite, to protect free-tier quotas.

Retrieval can't be measured without an embedding model. The production default, bge-m3, is a 2.2 GB download, and CI doesn't install the `local` extra. A fake embedder (as the test suite uses) would make the gate meaningless.

## Decision

- **The gate embeds with Gemini** (`gemini-embedding-001`, free tier), through a `GEMINI_API_KEY` repository secret. It's an embedding model, not an LLM: no answers, rewrites or judgements are generated in CI. The seed set costs one batch of 24 chunk embeddings and 13 query embeddings per run.
- **Without the secret, the gate is skipped with a warning**, not failed: forks' pull requests don't get the secret.
- **The gate's settings are pinned in the workflow** (top-k 8, min-score 0, Recall@1 ≥ 0.8, MRR ≥ 0.85), not read from the app's defaults, so a change to `ECHOLENS_ASK_*` doesn't silently move it. Min-score 0 measures ranking alone; the app's 0.4 was tuned for bge-m3's scores. Recall is checked at k = 1: with overlapping chunks, one Source fills a top 8, so Recall@8 barely discriminates.
- **The default test suite stays offline**: the gate is its own CI step, not a test.
- **The full evaluation runs locally only.** It asks the generation chain for every answer and its judgement, which would spend free-tier quota on every push. The generation chain serves the judge and the question drafter too.

## Consequences

- The gate measures Gemini's embedding space, not bge-m3's. Comparing the two is a local evaluation (`ECHOLENS_EMBEDDER=local`), as is any configuration the README table reports.
- A Gemini outage or rate limit fails the step, though retrieval quality hasn't changed; re-running the job is the remedy.
- Removing the secret turns the gate off with only a warning.
