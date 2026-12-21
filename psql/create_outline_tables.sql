BEGIN;

CREATE TABLE IF NOT EXISTS public.video_transcripts (
    transcript_id varchar(100) PRIMARY KEY,
    video_oid integer NOT NULL
        REFERENCES public.object (oid) ON DELETE CASCADE,
    source varchar(16) NOT NULL,
    engine varchar(100) NOT NULL,
    status varchar(16) NOT NULL,
    duration_sec double precision NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_video_transcripts_source
        CHECK (source IN ('cc', 'whisper', 'manual')),
    CONSTRAINT ck_video_transcripts_status
        CHECK (status IN ('ready')),
    CONSTRAINT ck_video_transcripts_duration
        CHECK (duration_sec > 0)
);

CREATE INDEX IF NOT EXISTS ix_video_transcripts_latest
    ON public.video_transcripts (video_oid, created_at DESC);

CREATE TABLE IF NOT EXISTS public.transcript_segments (
    transcript_id varchar(100) NOT NULL
        REFERENCES public.video_transcripts (transcript_id) ON DELETE CASCADE,
    seq integer NOT NULL,
    start_sec double precision NOT NULL,
    end_sec double precision NOT NULL,
    text text NOT NULL,
    CONSTRAINT pk_transcript_segments PRIMARY KEY (transcript_id, seq),
    CONSTRAINT ck_transcript_segments_seq CHECK (seq >= 0),
    CONSTRAINT ck_transcript_segments_time
        CHECK (start_sec >= 0 AND end_sec > start_sec)
);

CREATE INDEX IF NOT EXISTS ix_transcript_segments_time
    ON public.transcript_segments (transcript_id, start_sec, end_sec);

CREATE TABLE IF NOT EXISTS public.video_transcription_tasks (
    task_id varchar(100) PRIMARY KEY,
    playlist_id integer NOT NULL
        REFERENCES public.class (cid) ON DELETE RESTRICT,
    video_oid integer NOT NULL
        REFERENCES public.object (oid) ON DELETE RESTRICT,
    source_url text NOT NULL,
    status varchar(16) NOT NULL,
    progress smallint NOT NULL DEFAULT 0,
    transcript_id varchar(100)
        REFERENCES public.video_transcripts (transcript_id) ON DELETE SET NULL,
    error text,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    completed_at timestamptz,
    CONSTRAINT ck_video_transcription_tasks_status
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    CONSTRAINT ck_video_transcription_tasks_progress
        CHECK (progress BETWEEN 0 AND 100)
);

CREATE INDEX IF NOT EXISTS ix_video_transcription_tasks_queue
    ON public.video_transcription_tasks (status, created_at);

CREATE TABLE IF NOT EXISTS public.outline_experiments (
    outline_id varchar(100) PRIMARY KEY,
    playlist_id integer NOT NULL
        REFERENCES public.class (cid) ON DELETE RESTRICT,
    video_oid integer NOT NULL
        REFERENCES public.object (oid) ON DELETE RESTRICT,
    transcript_id varchar(100) NOT NULL
        REFERENCES public.video_transcripts (transcript_id) ON DELETE RESTRICT,
    model varchar(200) NOT NULL,
    prompt text NOT NULL,
    gt_timestamps jsonb NOT NULL,
    sections jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_outline_experiments_gt_array
        CHECK (jsonb_typeof(gt_timestamps) = 'array'),
    CONSTRAINT ck_outline_experiments_sections_array
        CHECK (jsonb_typeof(sections) = 'array')
);

CREATE INDEX IF NOT EXISTS ix_outline_experiments_video_history
    ON public.outline_experiments (playlist_id, video_oid, created_at DESC);

COMMIT;
