"""Conversations: the questions asked on the Ask screen and the answers they got, kept so a
conversation can be reopened and continued."""

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import asyncpg

# Long first questions are cut to this for the title.
TITLE_CHARS = 120


@dataclass(frozen=True)
class Conversation:
    id: uuid.UUID
    title: str  # the first question; empty until one is asked
    # The Sources its last question was scoped to; None for the whole archive.
    source_ids: list[uuid.UUID] | None
    created_at: datetime
    updated_at: datetime
    turn_count: int


@dataclass(frozen=True)
class StoredTurn:
    question: str
    answer: dict[str, Any]  # the answer as the API returned it


class UnknownConversation(LookupError):
    """There is no conversation with that id."""


_SELECT = """
SELECT c.id, c.title, c.source_ids, c.created_at, c.updated_at,
       (SELECT count(*) FROM conversation_turns t WHERE t.conversation_id = c.id)::int
           AS turn_count
FROM conversations c
"""


def _conversation(row: asyncpg.Record) -> Conversation:
    fields = dict(row)
    if fields["source_ids"] is not None:
        fields["source_ids"] = list(fields["source_ids"])
    return Conversation(**fields)


async def create(pool: asyncpg.Pool, source_ids: Sequence[uuid.UUID] | None = None) -> Conversation:
    conversation_id = uuid.uuid4()
    await pool.execute(
        "INSERT INTO conversations (id, source_ids) VALUES ($1, $2)",
        conversation_id,
        list(source_ids) if source_ids is not None else None,
    )
    conversation = await get(pool, conversation_id)
    assert conversation is not None
    return conversation


async def get(pool: asyncpg.Pool, conversation_id: uuid.UUID) -> Conversation | None:
    row = await pool.fetchrow(f"{_SELECT} WHERE c.id = $1", conversation_id)
    return _conversation(row) if row else None


async def list_all(pool: asyncpg.Pool) -> list[Conversation]:
    """Every conversation, the one last asked in first."""
    rows = await pool.fetch(f"{_SELECT} ORDER BY c.updated_at DESC, c.created_at DESC")
    return [_conversation(row) for row in rows]


async def turns(pool: asyncpg.Pool, conversation_id: uuid.UUID) -> list[StoredTurn]:
    """A conversation's turns, oldest first. Raises UnknownConversation when there is no
    such conversation."""
    async with pool.acquire() as conn, conn.transaction(isolation="repeatable_read"):
        if not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM conversations WHERE id = $1)", conversation_id
        ):
            raise UnknownConversation(conversation_id)
        rows = await conn.fetch(
            "SELECT question, answer FROM conversation_turns WHERE conversation_id = $1 "
            "ORDER BY position",
            conversation_id,
        )
    return [StoredTurn(row["question"], json.loads(row["answer"])) for row in rows]


async def append_turn(
    pool: asyncpg.Pool,
    conversation_id: uuid.UUID,
    question: str,
    answer: dict[str, Any],
    source_ids: Sequence[uuid.UUID] | None,
) -> None:
    """Add an answered question to the end of a conversation, and keep the scope it was
    asked in. The first question titles the conversation. Raises UnknownConversation when
    there is no such conversation (it was deleted while the question was answered)."""
    async with pool.acquire() as conn, conn.transaction():
        # Locks the conversation, so two questions asked at once get positions in turn.
        updated = await conn.fetchval(
            "UPDATE conversations SET updated_at = now(), source_ids = $2, "
            "title = CASE WHEN title = '' THEN $3 ELSE title END "
            "WHERE id = $1 RETURNING id",
            conversation_id,
            list(source_ids) if source_ids is not None else None,
            question[:TITLE_CHARS],
        )
        if updated is None:
            raise UnknownConversation(conversation_id)
        await conn.execute(
            "INSERT INTO conversation_turns (conversation_id, position, question, answer) "
            "SELECT $1, coalesce(max(position), 0) + 1, $2, $3::jsonb "
            "FROM conversation_turns WHERE conversation_id = $1",
            conversation_id,
            question,
            json.dumps(answer, ensure_ascii=False),
        )


async def delete(pool: asyncpg.Pool, conversation_id: uuid.UUID) -> bool:
    """Delete a conversation and its turns. False when there is none with that id."""
    deleted: str = await pool.execute("DELETE FROM conversations WHERE id = $1", conversation_id)
    return deleted != "DELETE 0"
