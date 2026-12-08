# The demo's golden set

The public demo's archive: five Creative Commons recordings, four in English and one in
Turkish, with 20 Turkish questions over them (three per recording plus one follow-up).
Sixteen of them ask about an English recording in Turkish, the demo's headline flow.

- `corpus.json`: the recordings' transcripts, exported from the archive with
  `echolens eval corpus` (`eval/README.md`, "The demo corpus").
- `golden.json`: the questions, drafted with `echolens eval draft` and reviewed by the
  maintainer: names and wording were corrected and every expected passage was checked
  against its transcript.

The demo was cut from the spec's ~25 recordings to five, enough to show the flow and keep
ingestion and review small.

## Recordings and attribution

Each is licensed CC BY (Creative Commons Attribution) on YouTube, checked per video when it
was ingested. The transcripts here are machine transcriptions (faster-whisper) of them.

| Recording | Channel | Language | Length |
|---|---|---|---|
| [The Weaviate Vector Database — Bring AI-native applications to life](https://www.youtube.com/watch?v=pHB-m-ZITw4) | CMU Database Group | English | 12:17 |
| [RAG Optimization: A Practical Overview for Improving Retrieval Augmented Generation](https://www.youtube.com/watch?v=rqU2pPGK6jM) | Snorkel AI | English | 21:41 |
| [Agents in Kubernetes 101: A Crash Course on Cloud Native AI Agents](https://www.youtube.com/watch?v=17birKikjLg) | CNCF | English | 23:15 |
| [RAG and Fine Tuning With Kubeflow](https://www.youtube.com/watch?v=kpQh35r3d24) | CNCF | English | 29:50 |
| [Beykent Akademi, Yapay Zekâ 101, Bölüm 4: Makine Öğrenmesi, Derin Öğrenme ve Yapay Zekâ](https://www.youtube.com/watch?v=qlskk_X98ng) | İstanbul Beykent Üniversitesi | Turkish | 13:22 |

## Results

Measured locally on 2026-12-09 with bge-m3 embeddings, top 8 (`eval/results/demo/`).

| Search | Recall@1 | Recall@3 | Recall@5 | MRR |
|---|---|---|---|---|
| Dense (meaning only) | 0.85 | 0.95 | 0.95 | 0.900 |
| Hybrid | 0.85 | 0.95 | 0.95 | 0.899 |
| Hybrid + reranker (the default) | **0.95** | 0.95 | 0.95 | **0.957** |

All 20 expected passages are in the top 8 for every configuration. Reranking moves the right
passage to first place for two more questions.

Answers with the default configuration, judged by the generation chain (Gemini's free tier):

| Answered | Faithfulness | Relevance | Cites the expected passage | Latency (p95) |
|---|---|---|---|---|
| 18 of 20 | 0.917 | 1.000 | 1.000 | 14.5 s |

Two follow-ups failed because Gemini was overloaded or rate limited when their questions were
rewritten. The latency includes waiting for the free tier.

The CI gate stays on the seed set (`eval/seed`, ADR 0005). Embedding this corpus with
Gemini takes over a hundred requests (115 chunks and 20 questions); the attempt to measure it
used up the free tier's daily embedding quota, and every push would spend that much again.
