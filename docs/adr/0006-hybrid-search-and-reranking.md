# 6. Hybrid search with BM25-style sparse vectors, weighted fusion and an int8 reranker

- Status: accepted
- Date: 2026-12-08

## Context

Dense embeddings capture meaning but blur exact terms: a name, an acronym or a version number ("1.20") is rarely what the vector encodes. The spec (#1, #18) asks for dense and sparse vectors in one Qdrant collection, fused with Reciprocal Rank Fusion (RRF), then reranked with `bge-reranker-v2-m3`, with every configuration measured by the evaluation harness (ADR 0005).

Constraints: zero budget, a GTX 1650 with 4 GB of VRAM (needed by Whisper), and a `cloud-free` profile that downloads nothing. The CI gate embeds with Gemini and has no local models.

## Decision

- **Sparse vectors are computed by EchoLens itself** (`lexical.py`), not by a model: each chunk's terms get BM25's term-frequency weight, and Qdrant applies each term's IDF across the collection (`Modifier.IDF`), keeping it current as Sources come and go. Text is folded (case, diacritics, Turkish dotless ı), and dotted or hyphenated terms ("1.20", "GPT-4o") are kept whole as well as split. No download, no language-specific stemmer, and it works in every Hardware Profile and in CI. fastembed's `Qdrant/bm25` would have needed the `local` extra and an English or Turkish stemmer per collection.
- **Fusion is weighted RRF**, the dense ranking weighing 1 and the sparse one `ECHOLENS_SPARSE_WEIGHT` (default 0.3). The archive is cross-lingual: a Turkish question shares no terms with an English transcript, but shares function words with Turkish ones, so equal-weight fusion let unrelated Turkish chunks tie with the right English one. The dense ranking keeps its `ECHOLENS_ASK_MIN_SCORE` threshold; the sparse ranking has none, so exact-term hits fill in where meaning finds too little.
- **The reranker sees both rankings.** With weights below 1, a chunk found by exact terms alone ranks below dozens found by meaning, and a plain top-N cut would drop it before reranking. So the `ECHOLENS_RERANK_CANDIDATES` (20) are half each ranking's best, and the reranker orders them and keeps `ECHOLENS_ASK_TOP_K`.
- **The reranker is `bge-reranker-v2-m3` quantized to int8** (fastembed's `BAAI/bge-reranker-v2-m3-int8`, ONNX on the CPU): 0.57 GB rather than 2.27, and 2.5× faster, with the same results on the seed set. It is local in `cpu-lite`, `gpu-4gb` and `gpu-8gb+`, and off in `cloud-free` (nothing to download there). Its scores (a sigmoid of the cross-encoder's logit, 0-1) become the Citations' scores; without it, a hit's score is its fused RRF score.
- **Reranking is one setting, not a provider chain** (`ECHOLENS_RERANKER`: `local` or `none`), departing from ADR 0003's plan. The only zero-cost reranker is the local model, which has no rate limit or quota to fall back from; free reranking APIs (Jina, Cohere's trial) need accounts and limit calls per month. So there is nothing to chain yet, and its errors are plain `RerankingError`s, as embedding's are, not `…Unavailable` ones. A chain can be added when a second reranker is: a reranker only reorders, so any can stand in for another.
- **Reranking is its own traced stage** (`rerank`, between `retrieve` and `generate`), and a failure (e.g. the model can't load) is a 503, as an embedding failure is.
- **Existing indexes keep working.** A collection created before hybrid search has no sparse vectors; it is searched by meaning only until `echolens reindex` rebuilds the index from the stored transcripts (re-embedding, never re-transcribing). The same command replaces "re-ingest everything" after switching embedders (ADR 0003).
- **The CI gate runs `--retrieval hybrid --reranker none`**, `cloud-free`'s configuration, which pairs with its Gemini embeddings.

## Measurements

Seed golden set (13 reviewed questions, 10 in Turkish over mostly English transcripts), top 8, min-score 0, reports in `eval/results/`:

| Configuration | Recall@1 | Recall@3 | MRR |
|---|---|---|---|
| bge-m3, dense | 1.000 | 1.000 | 1.000 |
| bge-m3, hybrid, sparse weight 1.0 | 0.692 | 1.000 | 0.846 |
| bge-m3, hybrid, sparse weight 0.5 | 0.923 | 1.000 | 0.962 |
| bge-m3, hybrid, sparse weight 0.3 (default) | 1.000 | 1.000 | 1.000 |
| bge-m3, hybrid, reranked (int8) | 1.000 | 1.000 | 1.000 |
| bge-m3, hybrid, reranked (full precision) | 1.000 | 1.000 | 1.000 |
| gemini-embedding-001, dense | 1.000 | 1.000 | 1.000 |
| gemini-embedding-001, hybrid (CI gate) | 1.000 | 1.000 | 1.000 |

Reranking 16 chunks on the CPU (Docker, 12 cores): 1.16 s with int8, 2.97 s at full precision; loading the model takes 2-4 s once. In an early run with equal-weight fusion, the reranker alone restored Recall@1 from 0.615 to 1.000.

## Consequences

- The seed set can't show what hybrid search and reranking add: dense bge-m3 already finds every passage first, so it only shows that they cost nothing in ranking. What it does show is the risk: unweighted fusion hurt cross-lingual questions badly. The exact-term gain is covered by a test (a version number the embedder can't see), and the demo corpus's golden set (#20) should repeat this comparison and revisit the weight.
- A question now costs a reranker pass on the local profiles. It grows with chunk length: the seed set's short chunks take about 1.2 s for 16, but 11 full 45-second Turkish chunks from a real archive took 2.7 s (search itself took under 0.4 s, and generation most of the rest of an 11-second answer). Lowering `ECHOLENS_RERANK_CANDIDATES` trades recall for speed.
- With a sparse ranking that has no threshold, a question sharing any term with the archive reaches the answer model even when nothing is relevant; the model's "not found" answer handles it, at the cost of a generation call.
- Users upgrading must run `echolens reindex` once to get hybrid search; until then nothing breaks.
