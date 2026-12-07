-- Who appears in a recording, extracted from its title and description: EchoLens has no
-- speaker diarization. Empty until extracted, and for Sources it can't tell.
ALTER TABLE sources
    ADD COLUMN hosts   text[] NOT NULL DEFAULT '{}',
    ADD COLUMN guests  text[] NOT NULL DEFAULT '{}';
