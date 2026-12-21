BEGIN;

CREATE TABLE IF NOT EXISTS public.lab_experiments (
    experiment_id varchar(100) PRIMARY KEY,
    experiment_name varchar(200) NOT NULL,
    schema_version varchar(32) NOT NULL,
    video_source varchar(32) NOT NULL,
    tolerance_seconds double precision NOT NULL,
    pre_scan jsonb NOT NULL,
    frame_detection jsonb NOT NULL,
    config_hash varchar(64) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    CONSTRAINT ck_lab_experiments_name_not_blank
        CHECK (length(btrim(experiment_name)) > 0),
    CONSTRAINT ck_lab_experiments_video_source
        CHECK (video_source = 'playlist'),
    CONSTRAINT ck_lab_experiments_tolerance_nonnegative
        CHECK (tolerance_seconds >= 0),
    CONSTRAINT ck_lab_experiments_hash_format
        CHECK (config_hash ~ '^[0-9a-f]{64}$')
);

CREATE INDEX IF NOT EXISTS ix_lab_experiments_config_hash
    ON public.lab_experiments (config_hash);

CREATE TABLE IF NOT EXISTS public.lab_runs (
    run_id varchar(100) PRIMARY KEY,
    worker_run_id varchar(100) UNIQUE,
    experiment_id varchar(100) NOT NULL
        REFERENCES public.lab_experiments (experiment_id) ON DELETE RESTRICT,
    playlist_id integer NOT NULL
        REFERENCES public.class (cid) ON DELETE RESTRICT,
    config_hash varchar(64) NOT NULL,
    status varchar(16) NOT NULL,
    request_payload jsonb NOT NULL,
    results jsonb,
    error text,
    created_at timestamptz NOT NULL DEFAULT NOW(),
    updated_at timestamptz NOT NULL DEFAULT NOW(),
    completed_at timestamptz,
    CONSTRAINT ck_lab_runs_status
        CHECK (status IN ('queued', 'running', 'succeeded', 'failed'))
);

CREATE INDEX IF NOT EXISTS ix_lab_runs_experiment_created
    ON public.lab_runs (experiment_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.lab_run_video_results (
    run_id varchar(100) NOT NULL
        REFERENCES public.lab_runs (run_id) ON DELETE CASCADE,
    video_oid integer NOT NULL
        REFERENCES public.object (oid) ON DELETE RESTRICT,
    result jsonb NOT NULL,
    CONSTRAINT pk_lab_run_video_results PRIMARY KEY (run_id, video_oid)
);

CREATE TABLE IF NOT EXISTS public.lab_experiment_videos (
    experiment_id varchar(100) NOT NULL
        REFERENCES public.lab_experiments (experiment_id) ON DELETE CASCADE,
    playlist_id integer NOT NULL
        REFERENCES public.class (cid) ON DELETE RESTRICT,
    video_oid integer NOT NULL
        REFERENCES public.object (oid) ON DELETE RESTRICT,
    run_id varchar(100) NOT NULL
        REFERENCES public.lab_runs (run_id) ON DELETE RESTRICT,
    linked_at timestamptz NOT NULL DEFAULT NOW(),
    CONSTRAINT pk_lab_experiment_videos
        PRIMARY KEY (experiment_id, playlist_id, video_oid)
);

COMMIT;

