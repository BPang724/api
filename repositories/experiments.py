import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def list_experiments(db: Session) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT experiment_id, experiment_name, schema_version, video_source,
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
    rows = db.execute(
        text(
            """
            SELECT experiment_id, experiment_name, schema_version, video_source,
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
    row = db.execute(
        text(
            """
            INSERT INTO public.lab_experiments (
                experiment_id, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash
            )
            VALUES (
                :experiment_id, :experiment_name, :schema_version, :video_source,
                :tolerance_seconds, CAST(:pre_scan AS jsonb),
                CAST(:frame_detection AS jsonb), :config_hash
            )
            RETURNING experiment_id, experiment_name, schema_version, video_source,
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
    row = db.execute(
        text(
            """
            SELECT experiment_id, experiment_name, schema_version, video_source,
                tolerance_seconds, pre_scan, frame_detection, config_hash,
                created_at
            FROM public.lab_experiments
            WHERE experiment_id = :experiment_id
            """
        ),
        {"experiment_id": experiment_id},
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
    db.execute(
        text(
            """
            INSERT INTO public.lab_runs (
                run_id, experiment_id, playlist_id, config_hash, status,
                request_payload
            )
            VALUES (
                :run_id, :experiment_id, :playlist_id, :config_hash, 'queued',
                CAST(:request_payload AS jsonb)
            )
            """
        ),
        {
            "run_id": run_id,
            "experiment_id": experiment_id,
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
    row = db.execute(
        text(
            """
            SELECT run_id, worker_run_id, experiment_id, playlist_id,
                config_hash, status, results, error
            FROM public.lab_runs
            WHERE run_id = :run_id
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
        run = db.execute(
            text(
                """
                SELECT experiment_id, playlist_id, request_payload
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
        returned_ids = [result.get("video_id") for result in results or []]
        if not returned_ids or set(returned_ids) != submitted_ids:
            raise ValueError("Worker results do not match the submitted video IDs.")
        if len(returned_ids) != len(set(returned_ids)):
            raise ValueError("Worker results contain duplicate video IDs.")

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
                DO UPDATE SET run_id = EXCLUDED.run_id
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

