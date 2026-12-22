BEGIN;

LOCK TABLE public.object, public.class, public.inheritance, public.co,
    public.eer_subclass,
    public.lab_experiments, public.lab_runs, public.lab_run_video_results,
    public.lab_experiment_videos IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.lab_runs
        WHERE status NOT IN ('succeeded', 'failed')
    ) THEN
        RAISE EXCEPTION 'Finish or explicitly resolve all pending runs before migration';
    END IF;
END;
$$;

ALTER TABLE public.lab_experiments ADD COLUMN eid integer;

DO $$
DECLARE
    experiment record;
    new_oid integer;
BEGIN
    FOR experiment IN
        SELECT experiment_id, experiment_name
        FROM public.lab_experiments ORDER BY experiment_id
    LOOP
        INSERT INTO public.object (title, class)
        VALUES (experiment.experiment_name, 'experiment')
        RETURNING oid INTO new_oid;
        UPDATE public.lab_experiments SET eid = new_oid
        WHERE experiment_id = experiment.experiment_id;
    END LOOP;
END;
$$;

ALTER TABLE public.lab_experiments
    ALTER COLUMN eid SET NOT NULL,
    ADD CONSTRAINT uq_lab_experiments_eid UNIQUE (eid),
    ADD CONSTRAINT uq_lab_experiments_id_eid UNIQUE (experiment_id, eid),
    ADD CONSTRAINT fk_lab_experiments_eid
        FOREIGN KEY (eid) REFERENCES public.object (oid) ON DELETE RESTRICT;

ALTER TABLE public.lab_experiment_videos ADD COLUMN eid integer;
UPDATE public.lab_experiment_videos AS link
SET eid = experiment.eid
FROM public.lab_experiments AS experiment
WHERE experiment.experiment_id = link.experiment_id;
ALTER TABLE public.lab_experiment_videos
    ALTER COLUMN eid SET NOT NULL,
    ADD CONSTRAINT fk_lab_experiment_videos_eid
        FOREIGN KEY (experiment_id, eid)
        REFERENCES public.lab_experiments (experiment_id, eid) ON DELETE CASCADE;

CREATE FUNCTION public.experiment_workflow_class()
RETURNS integer LANGUAGE plpgsql
SET search_path = pg_catalog, public AS $$
DECLARE
    parent_cid integer;
    target_cid integer;
    target_protected boolean;
BEGIN
    SELECT cid INTO STRICT parent_cid
    FROM public.vd_subclass
    WHERE pcid = 0 AND child_name = '實驗編輯'
        AND requires_experiment_access IS TRUE;

    IF NOT EXISTS (SELECT 1 FROM public.vd_subclass WHERE pcid = parent_cid) THEN
        RETURN parent_cid;
    END IF;

    SELECT cid, requires_experiment_access INTO target_cid, target_protected
    FROM public.vd_subclass
    WHERE pcid = parent_cid AND child_name IN ('實驗流程', '流程設定')
    ORDER BY cid
    LIMIT 1;
    IF target_cid IS NULL OR target_protected IS NOT TRUE THEN
        RAISE EXCEPTION 'Experiment workflow class is not configured';
    END IF;
    RETURN target_cid;
END;
$$;

DO $$
DECLARE
    workflow_cid integer := public.experiment_workflow_class();
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.eer_subclass
        WHERE (cid = workflow_cid AND des IS DISTINCT FROM 'vd_co_experiment_configs')
            OR (cid <> workflow_cid AND des = 'vd_co_experiment_configs')
    ) THEN
        RAISE EXCEPTION 'Experiment workflow class already has a conflicting view mapping';
    END IF;
END;
$$;

CREATE VIEW public.vd_co_experiment_configs AS
SELECT relation.cid, entity.oid AS eid, CAST(entity.oid AS varchar) AS experiment_id,
    experiment.experiment_name, experiment.schema_version, experiment.video_source,
    experiment.tolerance_seconds, experiment.pre_scan, experiment.frame_detection,
    experiment.config_hash, experiment.created_at
FROM public.co AS relation
JOIN public.object AS entity ON entity.oid = relation.oid AND entity.class = 'experiment'
JOIN public.lab_experiments AS experiment ON experiment.eid = entity.oid;

INSERT INTO public.eer_subclass (cid, des)
VALUES (public.experiment_workflow_class(), 'vd_co_experiment_configs')
ON CONFLICT (cid) DO NOTHING;

INSERT INTO public.co (cid, oid)
SELECT public.experiment_workflow_class(), experiment.eid
FROM public.lab_experiments AS experiment
WHERE EXISTS (
    SELECT 1 FROM public.lab_runs AS run
    WHERE run.experiment_id = experiment.experiment_id
        AND run.worker_run_id IS NOT NULL
)
ON CONFLICT (cid, oid) DO NOTHING;

DROP FUNCTION public.experiment_workflow_class();

CREATE TABLE public.orel (
    oid1 integer NOT NULL REFERENCES public.object (oid) ON DELETE RESTRICT,
    oid2 integer NOT NULL REFERENCES public.object (oid) ON DELETE RESTRICT,
    descript jsonb NOT NULL,
    CONSTRAINT pk_orel PRIMARY KEY (oid1, oid2)
);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM public.lab_experiment_videos AS link
        LEFT JOIN public.lab_runs AS run ON run.run_id = link.run_id
        LEFT JOIN public.lab_run_video_results AS result
            ON result.run_id = link.run_id AND result.video_oid = link.video_oid
        LEFT JOIN public.object AS video ON video.oid = link.video_oid
        WHERE run.status IS DISTINCT FROM 'succeeded'
            OR run.experiment_id IS DISTINCT FROM link.experiment_id
            OR run.playlist_id IS DISTINCT FROM link.playlist_id
            OR result.run_id IS NULL
            OR jsonb_typeof(result.result) IS DISTINCT FROM 'object'
            OR result.result->>'video_id' IS DISTINCT FROM link.video_oid::text
            OR video.class IS DISTINCT FROM 'video'
    ) THEN
        RAISE EXCEPTION 'Experiment video links contain missing or incomplete results';
    END IF;
END;
$$;

INSERT INTO public.orel (oid1, oid2, descript)
SELECT DISTINCT ON (link.eid, link.video_oid)
    link.eid, link.video_oid, result.result
FROM public.lab_experiment_videos AS link
JOIN public.lab_runs AS run ON run.run_id = link.run_id
JOIN public.lab_run_video_results AS result
    ON result.run_id = link.run_id AND result.video_oid = link.video_oid
ORDER BY link.eid, link.video_oid, run.completed_at DESC NULLS LAST,
    link.linked_at DESC, link.run_id DESC;

CREATE FUNCTION public.assign_experiment_object()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
BEGIN
    IF NEW.eid IS NOT NULL THEN
        RAISE EXCEPTION 'Experiment object ID must be assigned by the database';
    END IF;
    INSERT INTO public.object (title, class)
    VALUES (NEW.experiment_name, 'experiment')
    RETURNING oid INTO NEW.eid;
    RETURN NEW;
END;
$$;

CREATE TRIGGER lab_experiments_assign_object
BEFORE INSERT ON public.lab_experiments
FOR EACH ROW EXECUTE FUNCTION public.assign_experiment_object();

REVOKE ALL ON FUNCTION public.assign_experiment_object() FROM PUBLIC;

CREATE FUNCTION public.link_executed_experiment()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
DECLARE
    workflow_cid integer;
    experiment_oid integer;
BEGIN
    SELECT cid INTO STRICT workflow_cid
    FROM public.eer_subclass WHERE des = 'vd_co_experiment_configs';
    SELECT eid INTO STRICT experiment_oid
    FROM public.lab_experiments WHERE experiment_id = NEW.experiment_id;
    INSERT INTO public.co (cid, oid)
    VALUES (workflow_cid, experiment_oid)
    ON CONFLICT (cid, oid) DO NOTHING;
    RETURN NEW;
END;
$$;

CREATE TRIGGER lab_runs_link_executed_experiment
AFTER INSERT OR UPDATE OF worker_run_id ON public.lab_runs
FOR EACH ROW WHEN (NEW.worker_run_id IS NOT NULL)
EXECUTE FUNCTION public.link_executed_experiment();

REVOKE ALL ON FUNCTION public.link_executed_experiment() FROM PUBLIC;

CREATE FUNCTION public.assign_experiment_video_eid()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, public AS $$
BEGIN
    SELECT eid INTO STRICT NEW.eid FROM public.lab_experiments
    WHERE experiment_id = NEW.experiment_id;
    RETURN NEW;
END;
$$;

CREATE TRIGGER lab_experiment_videos_assign_eid
BEFORE INSERT OR UPDATE OF experiment_id ON public.lab_experiment_videos
FOR EACH ROW EXECUTE FUNCTION public.assign_experiment_video_eid();

CREATE FUNCTION public.update_experiment_video_orel()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
DECLARE
    experiment_oid integer;
BEGIN
    IF jsonb_typeof(NEW.result) IS DISTINCT FROM 'object'
        OR NEW.result->>'video_id' IS DISTINCT FROM NEW.video_oid::text
        OR NOT EXISTS (
            SELECT 1 FROM public.object
            WHERE oid = NEW.video_oid AND class = 'video'
        ) THEN
        RAISE EXCEPTION 'Invalid video result for OREL';
    END IF;
    SELECT experiment.eid INTO STRICT experiment_oid
    FROM public.lab_runs AS run
    JOIN public.lab_experiments AS experiment
        ON experiment.experiment_id = run.experiment_id
    WHERE run.run_id = NEW.run_id AND run.status = 'succeeded';

    INSERT INTO public.orel (oid1, oid2, descript)
    VALUES (experiment_oid, NEW.video_oid, NEW.result)
    ON CONFLICT (oid1, oid2) DO UPDATE SET descript = EXCLUDED.descript;
    RETURN NEW;
END;
$$;

CREATE TRIGGER lab_run_video_results_update_orel
AFTER INSERT OR UPDATE OF result ON public.lab_run_video_results
FOR EACH ROW EXECUTE FUNCTION public.update_experiment_video_orel();

REVOKE ALL ON FUNCTION public.update_experiment_video_orel() FROM PUBLIC;

COMMIT;
