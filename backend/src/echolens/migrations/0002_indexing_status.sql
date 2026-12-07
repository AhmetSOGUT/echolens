-- Ingestion gains an `indexing` stage between transcription and ready.
ALTER TABLE ingestion_jobs DROP CONSTRAINT ingestion_jobs_status_check;
ALTER TABLE ingestion_jobs ADD CONSTRAINT ingestion_jobs_status_check
    CHECK (status IN ('queued', 'transcribing', 'indexing', 'ready', 'failed'));
