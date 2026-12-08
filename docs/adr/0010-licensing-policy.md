# 10. Licenses are checked per video, against a deployment-wide policy

- Status: accepted
- Date: 2026-12-09

## Context

EchoLens downloads the audio of YouTube videos, stores their transcripts and quotes them in answers. Whether that is allowed depends on each video's license and on who sees the result: a self-hosted archive is its owner's business, while a public demo redistributes what it shows. YouTube sets the license per video, so a channel that publishes Creative Commons talks can still publish a video under the standard YouTube license. The code itself is MIT licensed, which says nothing about the content it processes.

## Decision

- **Each video's license is read when it is ingested**, from what YouTube shows (through yt-dlp), and stored with the Source. It is never assumed from the channel.
- **One policy per deployment, `ECHOLENS_LICENSE_POLICY`:**
  - `warn` (the default, for self-hosting) ingests every video; one that isn't Creative Commons shows a warning in the library, saying reuse may not be allowed, and its transcript names its license.
  - `cc-only` (for a public deployment) refuses such a video before its audio is downloaded. The Source keeps the video's metadata and says why it was refused.
- **Creative Commons is recognised by name** in the license YouTube reports. A video with no license shown has the standard YouTube license.
- **The policy also applies where content arrives without ingestion.** Importing an archive bundle under `cc-only` refuses one holding a video that isn't Creative Commons (ADR 0008).
- **Attribution uses the stored metadata.** Each video Source shows its channel, license and YouTube link, and the demo corpus lists its recordings with their creators (`eval/demo/README.md`).
- **Responsibility stays with the operator.** The README says that downloading content is the operator's responsibility and must respect the platform's terms and each video's license.
- **Media isn't redistributed.** Audio is deleted once transcribed unless `ECHOLENS_KEEP_AUDIO` is set, and playback uses YouTube's embedded player.

## Consequences

- A self-hosted archive can hold anything its owner chooses, with the licenses visible.
- A public deployment can't accidentally show a non-Creative-Commons video, even one that arrives in a bundle built from a mixed local archive.
- Uploaded files have no license to read, so the policy doesn't cover them. A public deployment is read-only (ADR 0007), so nothing can be uploaded to it.
- If YouTube changes how it reports licenses, the check is in one function (`is_creative_commons`).
