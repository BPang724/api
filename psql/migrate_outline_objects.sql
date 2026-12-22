BEGIN;

LOCK TABLE public.object, public.class, public.inheritance, public.co,
    public.eer_subclass, public.orel, public.video_transcripts,
    public.outline_experiments IN ACCESS EXCLUSIVE MODE;

DO $$
DECLARE
    outline_cid integer;
BEGIN
    SELECT cid INTO STRICT outline_cid
    FROM public.vd_subclass
    WHERE pcid = 0 AND child_name = '大綱生成'
        AND requires_experiment_access IS TRUE;
    IF EXISTS (SELECT 1 FROM public.vd_subclass WHERE pcid = outline_cid) THEN
        RAISE EXCEPTION 'Outline directory has unmapped child classes';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.eer_subclass
        WHERE (cid = outline_cid AND des IS DISTINCT FROM 'vd_co_outline_experiments')
            OR (cid <> outline_cid AND des = 'vd_co_outline_experiments')
    ) THEN
        RAISE EXCEPTION 'Outline directory has a conflicting view mapping';
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.outline_experiments AS outline
        LEFT JOIN public.object AS video ON video.oid = outline.video_oid
        LEFT JOIN public.video_transcripts AS transcript
            ON transcript.transcript_id = outline.transcript_id
        WHERE video.class IS DISTINCT FROM 'video'
            OR transcript.video_oid IS DISTINCT FROM outline.video_oid
    ) THEN
        RAISE EXCEPTION 'Outline experiments contain invalid video or transcript links';
    END IF;
END;
$$;

ALTER TABLE public.outline_experiments ADD COLUMN eid integer;

DO $$
DECLARE
    outline record;
    new_oid integer;
BEGIN
    FOR outline IN
        SELECT outline_id, model FROM public.outline_experiments ORDER BY outline_id
    LOOP
        INSERT INTO public.object (title, class)
        VALUES (left('大綱實驗 ' || outline.model, 200), 'outline_experiment')
        RETURNING oid INTO new_oid;
        UPDATE public.outline_experiments SET eid = new_oid
        WHERE outline_id = outline.outline_id;
    END LOOP;
END;
$$;

ALTER TABLE public.outline_experiments
    ALTER COLUMN eid SET NOT NULL,
    ADD CONSTRAINT uq_outline_experiments_eid UNIQUE (eid),
    ADD CONSTRAINT fk_outline_experiments_eid
        FOREIGN KEY (eid) REFERENCES public.object (oid) ON DELETE RESTRICT;

CREATE VIEW public.vd_co_outline_experiments AS
SELECT relation.cid, entity.oid AS eid, entity.class, outline.model,
    outline.created_at
FROM public.co AS relation
JOIN public.object AS entity
    ON entity.oid = relation.oid AND entity.class = 'outline_experiment'
JOIN public.outline_experiments AS outline ON outline.eid = entity.oid;

INSERT INTO public.eer_subclass (cid, des)
SELECT cid, 'vd_co_outline_experiments' FROM public.vd_subclass
WHERE pcid = 0 AND child_name = '大綱生成'
ON CONFLICT (cid) DO NOTHING;

INSERT INTO public.co (cid, oid)
SELECT directory.cid, outline.eid
FROM public.outline_experiments AS outline
CROSS JOIN public.vd_subclass AS directory
WHERE directory.pcid = 0 AND directory.child_name = '大綱生成'
ON CONFLICT (cid, oid) DO NOTHING;

INSERT INTO public.orel (oid1, oid2, descript)
SELECT eid, video_oid, jsonb_build_object(
    'transcript_id', transcript_id, 'gt_timestamps', gt_timestamps, 'sections', sections
)
FROM public.outline_experiments;

CREATE FUNCTION public.assign_outline_object()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
BEGIN
    IF NEW.eid IS NOT NULL THEN
        RAISE EXCEPTION 'Outline object ID must be assigned by the database';
    END IF;
    INSERT INTO public.object (title, class)
    VALUES (left('大綱實驗 ' || NEW.model, 200), 'outline_experiment')
    RETURNING oid INTO NEW.eid;
    RETURN NEW;
END;
$$;

CREATE TRIGGER outline_experiments_assign_object
BEFORE INSERT ON public.outline_experiments
FOR EACH ROW EXECUTE FUNCTION public.assign_outline_object();

REVOKE ALL ON FUNCTION public.assign_outline_object() FROM PUBLIC;

CREATE FUNCTION public.link_outline_object()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public AS $$
DECLARE
    outline_cid integer;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.eid IS DISTINCT FROM OLD.eid THEN
        RAISE EXCEPTION 'Outline object ID cannot be changed';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.object WHERE oid = NEW.video_oid AND class = 'video'
    ) OR NOT EXISTS (
        SELECT 1 FROM public.video_transcripts
        WHERE transcript_id = NEW.transcript_id AND video_oid = NEW.video_oid
    ) THEN
        RAISE EXCEPTION 'Invalid video or transcript for outline experiment';
    END IF;
    SELECT cid INTO STRICT outline_cid
    FROM public.eer_subclass WHERE des = 'vd_co_outline_experiments';
    INSERT INTO public.co (cid, oid) VALUES (outline_cid, NEW.eid)
    ON CONFLICT (cid, oid) DO NOTHING;
    IF TG_OP = 'UPDATE' AND OLD.video_oid IS DISTINCT FROM NEW.video_oid THEN
        DELETE FROM public.orel WHERE oid1 = OLD.eid AND oid2 = OLD.video_oid;
    END IF;
    INSERT INTO public.orel (oid1, oid2, descript)
    VALUES (NEW.eid, NEW.video_oid, jsonb_build_object(
        'transcript_id', NEW.transcript_id,
        'gt_timestamps', NEW.gt_timestamps,
        'sections', NEW.sections
    ))
    ON CONFLICT (oid1, oid2) DO UPDATE SET descript = EXCLUDED.descript;
    RETURN NEW;
END;
$$;

CREATE TRIGGER outline_experiments_link_object
AFTER INSERT OR UPDATE OF eid, video_oid, transcript_id, gt_timestamps, sections
ON public.outline_experiments
FOR EACH ROW EXECUTE FUNCTION public.link_outline_object();

REVOKE ALL ON FUNCTION public.link_outline_object() FROM PUBLIC;

COMMIT;
