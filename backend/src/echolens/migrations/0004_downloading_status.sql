-- Ingestion gains a `downloading` stage: a job added by URL (a YouTube video) has no media
-- yet; the worker downloads it from `source_url` before transcribing.
ALTER TABLE ingestion_jobs ADD COLUMN source_url text;
ALTER TABLE ingestion_jobs DROP CONSTRAINT ingestion_jobs_status_check;
ALTER TABLE ingestion_jobs ADD CONSTRAINT ingestion_jobs_status_check
    CHECK (status IN ('queued', 'downloading', 'transcribing', 'indexing', 'ready', 'failed'));
