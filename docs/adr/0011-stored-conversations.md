# 11. Conversations are stored in PostgreSQL; asking without one stays stateless

- Status: accepted
- Date: 2026-12-09

## Context

Until now a conversation lived in the browser's localStorage, and every follow-up sent its history to `POST /ask` (#49). The Ask screen now lists past conversations to reopen and continue, on any browser pointed at the same EchoLens. A question can also be scoped to Sources ticked one by one, not only to a Collection.

## Decision

- **Two tables:** `conversations` (title = the first question, the Sources its last question was scoped to, timestamps) and `conversation_turns` (position, question, and the answer as the API returned it, as JSON). Storing the AnswerOut means a reopened conversation shows exactly what was shown, Citations included, without re-running anything.
- **`POST /ask` takes a `conversation_id`.** The follow-up history is then read from the stored turns, and the answered question is appended; a failed answer is not stored. `history` and `conversation_id` together are refused (422), so there is one source of truth for the history.
- **Without a `conversation_id`, `/ask` is stateless, as before.** The evaluation, the CLI and any other client keep working, and store nothing.
- **Conversations are created explicitly** (`POST /conversations`). The UI creates one with the first question and puts its id in the URL (`/ask?c=<id>`), so a reload or a link reopens it.
- **Scoping by Sources** (`source_ids` on `/ask`) is the same Qdrant `MatchAny` filter as a Collection scope (ADR 0002); a list and a Collection together are refused. The UI turns a Collection into its Sources, so a conversation only remembers Source ids.
- **Read-only mode stores nothing:** the conversation endpoints are refused like every other write (ADR 0007), and so is `/ask` with a `conversation_id`. The UI then keeps the one conversation in memory and sends its history, as before.

## Consequences

- Deleting a Source leaves the Citations of stored answers as they were; the Source picker drops ticks for Sources that no longer exist.
- There is no user model: every conversation is visible to everyone who can reach the EchoLens, which fits a self-hosted, single-user tool.
- The old localStorage conversation is not migrated.
