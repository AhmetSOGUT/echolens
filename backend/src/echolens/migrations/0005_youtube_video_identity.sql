-- A YouTube Source records its video id when it is added, not only once downloaded, so
-- re-adding the same video finds it. Rows queued before this migration get it from their URL.
UPDATE sources s SET video_id = substring(j.source_url FROM 'v=([A-Za-z0-9_-]{11})')
FROM ingestion_jobs j
WHERE j.source_id = s.id AND s.kind = 'youtube' AND s.video_id IS NULL
  AND j.source_url IS NOT NULL;

CREATE INDEX sources_video_id_idx ON sources (video_id) WHERE video_id IS NOT NULL;
