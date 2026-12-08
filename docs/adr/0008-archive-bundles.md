# 8. The demo starts from an archive bundle with its vectors

- Status: accepted
- Date: 2026-12-08

## Context

The public demo (#20, #22) serves a pre-built, read-only archive of about 25 recordings from a free Hugging Face Space: no GPU, two CPU cores. Transcribing there is out of the question, and embedding a few thousand chunks with bge-m3 on its CPU would take a long time on every rebuild of the Space. The archive is built locally, where the GPU is, and must reach the Space complete: Sources with their metadata and attribution, speakers, Collections, transcripts and the index.

## Decision

- **`echolens archive export` writes a bundle; `echolens archive import` loads it.** A bundle is one gzipped JSON Lines file: a header naming the embedding model, the Collections, then one line per ready Source with its rows, its Transcript Segments and its indexed chunks with their dense vectors.
- **Vectors travel with the bundle**, as base64 float32, the precision Qdrant stores; sparse vectors don't, as they are computed from the chunk text. Importing embeds nothing.
- **A bundle is imported only into an empty archive, searched with the same embedding model.** Merging into an existing archive would need conflict rules nobody needs; a different model would make the vectors meaningless, so the import is refused and says to reindex instead.
- **All or nothing**: rows are written in one transaction and the index is cleared if the import fails, a commit failure or an unreadable record included.
- **The license policy applies on import too**: under `cc-only` a bundle holding a video that isn't Creative Commons is refused, so a bundle built from a mixed local archive can't put one into the demo.
- **Only ready Sources are exported, without their media.** Imported Sources are ready, with nothing to retry. A YouTube Source plays from YouTube, so it loses nothing; an uploaded one keeps its transcript and citations but has no recording to play, which is why the demo corpus is YouTube videos only.
- The header names the configured embedding model, which is the index's unless the embedder was switched without `echolens reindex`: export after reindexing.
- Not Postgres and Qdrant dumps: those tie the bundle to the services' versions and layouts, need their own tools on the Space, and carry failed jobs and media paths along.

## Consequences

- The demo's embedding model is fixed when its bundle is built: a Space configured with another one refuses it.
- A bundle for about 25 recordings is tens of megabytes, small enough to ship with the Space.
- A bundle's format has a version; a later EchoLens changing it must read the older one or say so.
