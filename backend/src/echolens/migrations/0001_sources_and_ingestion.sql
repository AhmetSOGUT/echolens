CREATE TABLE sources (
    id          uuid PRIMARY KEY,
    kind        text NOT NULL,
    title       text NOT NULL,
    language    text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ingestion_jobs (
    id          uuid PRIMARY KEY,
    source_id   uuid NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    status      text NOT NULL CHECK (status IN ('queued', 'transcribing', 'ready', 'failed')),
    error       text,
    media_path  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX ingestion_jobs_source_id_idx ON ingestion_jobs (source_id, created_at DESC);

CREATE TABLE transcript_segments (
    source_id      uuid NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    position       integer NOT NULL,
    start_seconds  double precision NOT NULL,
    end_seconds    double precision NOT NULL,
    text           text NOT NULL,
    PRIMARY KEY (source_id, position)
);
