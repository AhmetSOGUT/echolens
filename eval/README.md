# Evaluation

Quality is measured, not claimed. A golden question set says, for each question, where in
the archive its answer is; EchoLens is scored on finding it.

## Files

A **corpus** (`corpus.json`) holds transcripts, not recordings, so evaluating needs no
transcription and gives the same chunks on every run:

```json
{
  "sources": [
    {
      "key": "sourdough",
      "title": "Weekend Kitchen: Sourdough from scratch",
      "language": "en",
      "hosts": [],
      "guests": [],
      "segments": [
        { "start_seconds": 0, "end_seconds": 15, "text": "Hello and welcome to the Weekend Kitchen podcast." }
      ]
    }
  ]
}
```

A **golden set** (`golden.json`) names its corpus file (relative to itself) and lists the
questions. Each question expects one or more passages: a time range in a corpus Source. A
retrieved chunk that overlaps an expected passage found it.

```json
{
  "corpus": "corpus.json",
  "questions": [
    {
      "id": "fridge-rest",
      "question": "Hamur fırına girmeden önce buzdolabında ne kadar bekler?",
      "expected": [{ "source": "sourdough", "start_seconds": 120, "end_seconds": 135 }],
      "reviewed": true
    },
    {
      "id": "pot-lid",
      "question": "Peki kapağı ne zaman açılıyor?",
      "history": [
        { "question": "Ekmek nasıl pişiriliyor?", "answer": "250 derecede kapaklı bir döküm tencerede." }
      ],
      "standalone": "Ekşi maya ekmek pişirilirken tencerenin kapağı ne zaman açılır?",
      "expected": [{ "source": "sourdough", "start_seconds": 150, "end_seconds": 165 }],
      "reviewed": true
    }
  ]
}
```

- A **follow-up** has the conversation's earlier turns in `history`, and a `standalone` form:
  what retrieval-only evaluation searches for, so it needs no language model. The full
  evaluation asks the follow-up itself, rewritten as Ask rewrites it.
- Only questions with `"reviewed": true` are evaluated (drafts start unreviewed).

`seed/` is a small set over four short transcripts (three English, one Turkish), mostly
asked in Turkish. It checks the harness and gates CI until the demo corpus's set (#20)
replaces it.

## Commands

Run from `backend/`; the providers are the configured ones (`.env`).

```sh
# Recall@k and MRR. No language model is asked. With thresholds, it fails below them
# (Recall checked at --recall-k, default --top-k).
uv run echolens eval retrieval --golden ../eval/seed/golden.json --top-k 8 --recall-k 1 --min-recall 0.8 --min-mrr 0.85 --out top8.json

# The full evaluation: answers judged by an LLM for faithfulness and relevance, and timed.
uv run echolens eval answers --golden ../eval/seed/golden.json --out answers.json

# Draft candidate questions (here 5 per Source, in Turkish) for a human to review, and
# follow-ups (here 1 per Source), each with the turn before it and its standalone form.
uv run echolens eval draft --corpus ../eval/seed/corpus.json --per-source 5 --follow-ups 1 --language tr --out candidates.json

# A corpus file from the archive's ready Sources (keyed by YouTube video id), to draft a
# golden set over what a deployment holds, such as the demo corpus.
uv run echolens eval corpus --out ../eval/demo/corpus.json

# Compare saved reports, e.g. across retrieval configurations, as a Markdown table. A
# configuration is the embedder (ECHOLENS_EMBEDDER), --retrieval (dense or hybrid),
# --reranker (local or none), --top-k and --min-score.
uv run echolens eval retrieval --retrieval dense --reranker none --out dense.json
uv run echolens eval retrieval --retrieval hybrid --reranker local --out reranked.json
uv run echolens eval compare dense.json reranked.json
```

- **Recall@k**: the share of a question's expected passages found among the first k chunks,
  averaged over the questions.
- **MRR**: the mean of 1/rank of the first chunk that found an expected passage.
- **Faithfulness** and **relevance**: an LLM judge's 1-5 scores, as 0-1. Faithfulness is
  averaged over the answered questions, relevance over all of them (an unanswered question
  scores 0).
- A question whose answer providers were all unavailable (a rate limit, an outage) is counted
  under Errors and left out of the averages; an answer no judge was available for counts as
  answered but under Not judged, and is left out of faithfulness and relevance.

The search runs with `ECHOLENS_RETRIEVAL`, `ECHOLENS_RERANKER`, `ECHOLENS_ASK_TOP_K` and
`ECHOLENS_ASK_MIN_SCORE` unless `--retrieval`, `--reranker`, `--top-k` and `--min-score` say
otherwise, and in a Qdrant collection of its own per embedding model
(`echolens_eval_<model>`), rebuilt on each run, so it never touches the archive's index.

## Results

`results/` keeps the reports behind the retrieval decisions; [ADR
0006](../docs/adr/0006-hybrid-search-and-reranking.md) compares them (dense, hybrid at three
sparse weights, reranked, and the Gemini configurations the CI gate uses). The local models
run inside Docker:

```sh
docker compose run --rm -v "$PWD/eval:/eval" worker echolens eval retrieval \
  --golden /eval/seed/golden.json --top-k 8 --min-score 0 --retrieval hybrid --reranker local \
  --out /eval/results/bge-m3-hybrid-reranked.json
```

## The demo corpus

The public demo's golden set (#20) is built over its archive:

1. Ingest the demo's Creative Commons recordings with `ECHOLENS_LICENSE_POLICY=cc-only`, so
   a video whose license isn't Creative Commons is refused. Each Source keeps its channel,
   license and link, which the demo shows as attribution.
2. `echolens eval corpus --out ../eval/demo/corpus.json`, then `echolens eval draft` over it
   (about 4 questions and 1 follow-up per Source, in Turkish) into `eval/demo/golden.json`.
3. The maintainer reviews every draft: fixes or deletes it, and sets `"reviewed": true`.
4. `eval retrieval` per configuration and `eval compare` make the results table
   ([`demo/README.md`](demo/README.md)). The CI gate stays on the seed set: embedding the
   demo corpus with Gemini on every push would use up the free tier's daily quota.
5. `echolens archive export demo.jsonl.gz` writes the pre-built archive the demo deployment
   imports (`echolens archive import`; see [ADR 0008](../docs/adr/0008-archive-bundles.md)).
6. `bash scripts/deploy-demo.sh` deploys it with the demo (see
   [ADR 0009](../docs/adr/0009-demo-on-free-hosting.md)).

## CI

The `backend` job runs the retrieval gate on the seed set with Gemini embeddings when the
repository has a `GEMINI_API_KEY` secret; without it, the gate is skipped with a warning
(see [ADR 0005](../docs/adr/0005-retrieval-gate-with-gemini-embeddings.md)). Its search
settings and thresholds are pinned in `.github/workflows/ci.yml`.
