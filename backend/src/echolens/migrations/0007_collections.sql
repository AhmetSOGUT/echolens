-- Named groups of Sources. A Source can be in several Collections, or in none.
CREATE TABLE collections (
    id          uuid PRIMARY KEY,
    name        text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE collection_sources (
    collection_id  uuid NOT NULL REFERENCES collections (id) ON DELETE CASCADE,
    source_id      uuid NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    added_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (collection_id, source_id)
);

CREATE INDEX collection_sources_source_id_idx ON collection_sources (source_id);

-- Names are unique, ignoring case.
CREATE UNIQUE INDEX collections_name_idx ON collections (lower(name));
