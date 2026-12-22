import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from core.config import experiment_object_ids_enabled


def get_experiment_overview(db: Session) -> list[dict[str, Any]]:
    object_ids = experiment_object_ids_enabled()
    identifier = (
        "CAST(experiment.eid AS varchar)"
        if object_ids else "experiment.experiment_id"
    )
    result_join = (
        "JOIN public.orel AS result ON result.oid1 = link.eid AND result.oid2 = link.video_oid"
        if object_ids else
        "JOIN public.lab_run_video_results AS result "
        "ON result.run_id = link.run_id AND result.video_oid = link.video_oid"
    )
    result_data = "result.descript" if object_ids else "result.result"
    rows = db.execute(
        text(
            f"""
            WITH totals AS (
                SELECT count(*) AS experiment_count FROM public.lab_experiments
            ), results AS (
                SELECT link.experiment_id, playlist.cid AS playlist_id,
                    playlist.name AS playlist_name,
                    avg(({result_data}->'metrics'->>'precision')::double precision) AS precision,
                    avg(({result_data}->'metrics'->>'recall')::double precision) AS recall,
                    avg(({result_data}->'metrics'->>'f1_score')::double precision) AS f1,
                    max(link.linked_at) AS linked_at
                FROM public.lab_experiment_videos AS link
                JOIN public.class AS playlist ON playlist.cid = link.playlist_id
                JOIN public.lab_runs AS run
                    ON run.run_id = link.run_id AND run.status = 'succeeded'
                {result_join}
                GROUP BY link.experiment_id, playlist.cid, playlist.name
            ), recent AS (
                SELECT {identifier} AS experiment_id, experiment.experiment_name,
                    results.playlist_id, results.playlist_name, results.precision,
                    results.recall, results.f1, experiment.experiment_id AS sort_id,
                    COALESCE(results.linked_at, experiment.created_at) AS sort_time
                FROM public.lab_experiments AS experiment
                LEFT JOIN results ON results.experiment_id = experiment.experiment_id
                ORDER BY sort_time DESC, experiment.experiment_id DESC, results.playlist_id
                LIMIT 5
            )
            SELECT totals.experiment_count, recent.experiment_id,
                recent.experiment_name, recent.playlist_id, recent.playlist_name,
                recent.precision, recent.recall, recent.f1
            FROM totals LEFT JOIN recent ON true
            ORDER BY recent.sort_time DESC NULLS LAST,
                recent.sort_id DESC, recent.playlist_id
            """
        ),
    ).mappings()
    return [dict(row) for row in rows]


def list_experiments(db: Session) -> list[dict[str, Any]]:
    identifier = (
        "CAST(eid AS varchar) AS experiment_id"
        if experiment_object_ids_enabled() else "experiment_id"
    )
    rows = db.execute(
        text(
            f"""
            SELECT {identifier}, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash,
                created_at
            FROM public.lab_experiments
            ORDER BY created_at DESC, experiment_id
            """
        )
    ).mappings()
    return [dict(row) for row in rows]


def find_experiments_by_hash(
    db: Session,
    config_hash: str,
) -> list[dict[str, Any]]:
    identifier = (
        "CAST(eid AS varchar) AS experiment_id"
        if experiment_object_ids_enabled() else "experiment_id"
    )
    rows = db.execute(
        text(
            f"""
            SELECT {identifier}, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash,
                created_at
            FROM public.lab_experiments
            WHERE config_hash = :config_hash
            ORDER BY created_at DESC, experiment_id
            """
        ),
        {"config_hash": config_hash},
    ).mappings()
    return [dict(row) for row in rows]


def create_experiment(
    db: Session,
    experiment_id: str,
    name: str,
    config: dict[str, Any],
    config_hash: str,
) -> dict[str, Any]:
    identifier = (
        "CAST(eid AS varchar) AS experiment_id"
        if experiment_object_ids_enabled() else "experiment_id"
    )
    row = db.execute(
        text(
            f"""
            INSERT INTO public.lab_experiments (
                experiment_id, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash
            )
            VALUES (
                :experiment_id, :experiment_name, :schema_version, :video_source,
                :tolerance_seconds, CAST(:pre_scan AS jsonb),
                CAST(:frame_detection AS jsonb), :config_hash
            )
            RETURNING {identifier}, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash,
                created_at
            """
        ),
        {
            "experiment_id": experiment_id,
            "experiment_name": name,
            "schema_version": config["schema_version"],
            "video_source": config["video_source"],
            "tolerance_seconds": config["tolerance_seconds"],
            "pre_scan": json.dumps(config["pre_scan"], ensure_ascii=False),
            "frame_detection": json.dumps(
                config["frame_detection"],
                ensure_ascii=False,
            ),
            "config_hash": config_hash,
        },
    ).mappings().one()
    db.commit()
    return dict(row)


def get_experiment(
    db: Session,
    experiment_id: str,
) -> dict[str, Any] | None:
    object_ids = experiment_object_ids_enabled()
    if object_ids and (
        not experiment_id.isascii()
        or not experiment_id.isdecimal()
        or int(experiment_id) <= 0
        or int(experiment_id) > 2_147_483_647
        or str(int(experiment_id)) != experiment_id
    ):
        return None
    identifier = "CAST(eid AS varchar) AS experiment_id" if object_ids else "experiment_id"
    condition = "eid = :experiment_id" if object_ids else "experiment_id = :experiment_id"
    row = db.execute(
        text(
            f"""
            SELECT {identifier}, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash,
                created_at
            FROM public.lab_experiments
            WHERE {condition}
            """
        ),
        {"experiment_id": int(experiment_id) if object_ids else experiment_id},
    ).mappings().first()
    return dict(row) if row is not None else None


def get_playlist_videos(
    db: Session,
    playlist_id: int,
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT entity.oid AS video_id,
                entity.sourceurl AS source_url,
                entity.ground_truth AS ground_truth_timestamps
            FROM public.co AS relation
            JOIN public.object AS entity ON entity.oid = relation.oid
            WHERE relation.cid = :playlist_id
                AND entity.class = 'video'
            ORDER BY relation.rank NULLS LAST, entity.oid
            """
        ),
        {"playlist_id": playlist_id},
    ).mappings()
    return [dict(row) for row in rows]


def create_run(
    db: Session,
    *,
    run_id: str,
    experiment_id: str,
    playlist_id: int,
    config_hash: str,
    request_payload: dict[str, Any],
) -> None:
    object_ids = experiment_object_ids_enabled()
    experiment_reference = (
        "(SELECT experiment_id FROM public.lab_experiments WHERE eid = :eid)"
        if object_ids else ":experiment_id"
    )
    db.execute(
        text(
            f"""
            INSERT INTO public.lab_runs (
                run_id, experiment_id, playlist_id, config_hash, status,
                request_payload
            )
            VALUES (
                :run_id, {experiment_reference}, :playlist_id, :config_hash, 'queued',
                CAST(:request_payload AS jsonb)
            )
            """
        ),
        {
            "run_id": run_id,
            "experiment_id": experiment_id,
            "eid": int(experiment_id) if object_ids else None,
            "playlist_id": playlist_id,
            "config_hash": config_hash,
            "request_payload": json.dumps(request_payload, ensure_ascii=False),
        },
    )
    db.commit()


def attach_worker_run(
    db: Session,
    *,
    run_id: str,
    worker_run_id: str,
    status: str,
) -> None:
    db.execute(
        text(
            """
            UPDATE public.lab_runs
            SET worker_run_id = :worker_run_id, status = :status,
                updated_at = NOW()
            WHERE run_id = :run_id
            """
        ),
        {"run_id": run_id, "worker_run_id": worker_run_id, "status": status},
    )
    db.commit()


def get_run(db: Session, run_id: str) -> dict[str, Any] | None:
    object_ids = experiment_object_ids_enabled()
    identifier = (
        "CAST(experiment.eid AS varchar)" if object_ids else "run.experiment_id"
    )
    experiment_join = (
        "JOIN public.lab_experiments AS experiment ON experiment.experiment_id = run.experiment_id"
        if object_ids else ""
    )
    row = db.execute(
        text(
            f"""
            SELECT run.run_id, run.worker_run_id, {identifier} AS experiment_id,
                run.playlist_id, run.config_hash, run.status, run.results, run.error
            FROM public.lab_runs AS run
            {experiment_join}
            WHERE run.run_id = :run_id
            """
        ),
        {"run_id": run_id},
    ).mappings().first()
    return dict(row) if row is not None else None


def save_run_results(
    db: Session,
    *,
    run_id: str,
    status: str,
    results: list[dict[str, Any]] | None,
    error: str | None,
) -> None:
    result_json = json.dumps(results, ensure_ascii=False) if results is not None else None
    run = None
    if status == "succeeded":
        if results is None:
            raise ValueError("Worker results do not match the submitted video IDs.")
        run = db.execute(
            text(
                """
                SELECT experiment_id, playlist_id, request_payload, status, results
                FROM public.lab_runs
                WHERE run_id = :run_id
                FOR UPDATE
                """
            ),
            {"run_id": run_id},
        ).mappings().one()
        submitted_ids = {
            video["video_id"] for video in run["request_payload"]["videos"]
        }
        returned_ids = [result.get("video_id") for result in results]
        if not returned_ids or set(returned_ids) != submitted_ids:
            raise ValueError("Worker results do not match the submitted video IDs.")
        if len(returned_ids) != len(set(returned_ids)):
            raise ValueError("Worker results contain duplicate video IDs.")
        if run["status"] == "succeeded":
            stored_results = run["results"]
            if (
                not isinstance(stored_results, list)
                or any(not isinstance(result, dict) for result in stored_results)
                or len(stored_results) != len(results)
                or {result.get("video_id"): result for result in stored_results}
                != {result["video_id"]: result for result in results}
            ):
                raise RuntimeError("Completed run results do not match the stored results.")
            db.commit()
            return

    db.execute(
        text(
            """
            UPDATE public.lab_runs
            SET status = CAST(:status AS varchar), results = CAST(:results AS jsonb),
                error = :error, completed_at = CASE
                    WHEN CAST(:status AS varchar) IN ('succeeded', 'failed') THEN NOW()
                    ELSE completed_at
                END,
                updated_at = NOW()
            WHERE run_id = :run_id
            """
        ),
        {
            "run_id": run_id,
            "status": status,
            "results": result_json,
            "error": error,
        },
    )
    if status == "succeeded" and results is not None:
        db.execute(
            text(
                """
                INSERT INTO public.lab_run_video_results (
                    run_id, video_oid, result
                )
                SELECT :run_id, CAST(item->>'video_id' AS integer), item
                FROM jsonb_array_elements(CAST(:results AS jsonb)) AS elements(item)
                ON CONFLICT (run_id, video_oid) DO UPDATE
                SET result = EXCLUDED.result
                """
            ),
            {"run_id": run_id, "results": result_json},
        )
        db.execute(
            text(
                """
                INSERT INTO public.lab_experiment_videos (
                    experiment_id, playlist_id, video_oid, run_id
                )
                SELECT :experiment_id, :playlist_id,
                    CAST(item->>'video_id' AS integer), :run_id
                FROM jsonb_array_elements(CAST(:results AS jsonb)) AS elements(item)
                ON CONFLICT (experiment_id, playlist_id, video_oid)
                DO UPDATE SET run_id = EXCLUDED.run_id, linked_at = NOW()
                """
            ),
            {
                "experiment_id": run["experiment_id"],
                "playlist_id": run["playlist_id"],
                "run_id": run_id,
                "results": result_json,
            },
        )
    db.commit()

