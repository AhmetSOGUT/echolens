# 2. Collections live in PostgreSQL; Qdrant is filtered by their Source ids

- Status: accepted
- Date: 2026-12-08

## Context

Collections group Sources, and a question can be scoped to one Collection (#10). The spec's storage section says Qdrant payload filters "cover Collection and Source". The obvious reading is a `collection_id` field on every chunk. But a Source can be added to a Collection after it is indexed (adding a video that is already in the archive), taken out of one, and its Collection can be deleted. With the Collection stored on the chunks, each of these would rewrite every chunk of the Source in Qdrant.

## Decision

- Membership is a PostgreSQL table, `collection_sources (collection_id, source_id)`. A Source can be in several Collections, or in none.
- Qdrant chunks carry only `source_id`, as before. A scoped question first reads the Collection's Source ids from PostgreSQL, then searches Qdrant with a `MatchAny` filter on `source_id` (indexed as a keyword).
- An unscoped question searches the whole archive, including Sources that are in no Collection.

## Consequences

- Adding a Source to a Collection, taking it out, renaming or deleting a Collection: all of these touch one PostgreSQL table and never Qdrant.
- The filter list grows with the Collection. That is fine for the thousands of Sources a self-hosted archive holds. If Collections ever reach far more, a `collection_ids` payload field can be added then, kept in sync on membership changes.
- A question asked while its Collection is being deleted answers from the membership it read when it started.
