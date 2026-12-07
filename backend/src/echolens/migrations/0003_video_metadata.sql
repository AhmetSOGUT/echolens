-- YouTube Sources keep their video metadata; uploads leave these columns empty.
ALTER TABLE sources
    ADD COLUMN video_id          text,
    ADD COLUMN url               text,
    ADD COLUMN channel           text,
    ADD COLUMN description       text,
    ADD COLUMN published_on      date,
    ADD COLUMN duration_seconds  double precision,
    ADD COLUMN license           text;
