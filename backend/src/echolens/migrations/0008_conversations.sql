-- Ask conversations, kept so they can be reopened and continued.
CREATE TABLE conversations (
    id          uuid PRIMARY KEY,
    -- The first question; empty until one is asked.
    title       text NOT NULL DEFAULT '',
    -- The Sources its last question was scoped to; NULL for the whole archive.
    source_ids  uuid[],
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX conversations_updated_at_idx ON conversations (updated_at DESC);

CREATE TABLE conversation_turns (
    conversation_id  uuid NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    position         int NOT NULL,
    question         text NOT NULL,
    -- The answer as the API returned it (AnswerOut).
    answer           jsonb NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (conversation_id, position)
);
