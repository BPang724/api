import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def get_annotation_video(
    db: Session,
    playlist_id: int,
    video_id: int,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT relation.cid AS playlist_id, entity.oid AS video_id,
                entity.title, entity.sourceurl AS source_url,
                entity.ground_truth AS gt_timestamps
            FROM public.co AS relation
            JOIN public.object AS entity ON entity.oid = relation.oid
            WHERE relation.cid = :playlist_id
                AND entity.oid = :video_id
                AND entity.class = 'video'
            """
        ),
        {"playlist_id": playlist_id, "video_id": video_id},
    ).mappings().first()
    return dict(row) if row is not None else None


def create_transcription_task(
    db: Session,
    *,
    task_id: str,
    playlist_id: int,
    video_id: int,
    source_url: str,
) -> None:
    db.execute(
        text(
            """
            INSERT INTO public.video_transcription_tasks (
                task_id, playlist_id, video_oid, source_url, status, progress
            )
            VALUES (
                :task_id, :playlist_id, :video_id, :source_url, 'queued', 0
            )
            """
        ),
        {
            "task_id": task_id,
            "playlist_id": playlist_id,
            "video_id": video_id,
            "source_url": source_url,
        },
    )
    db.commit()


def get_transcription_task(
    db: Session,
    task_id: str,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT task_id, playlist_id, video_oid AS video_id,
                source_url, status, progress, transcript_id, error
            FROM public.video_transcription_tasks
            WHERE task_id = :task_id
            """
        ),
        {"task_id": task_id},
    ).mappings().first()
    return dict(row) if row is not None else None


def update_transcription_task(
    db: Session,
    task_id: str,
    *,
    status: str | None = None,
    progress: int | None = None,
    transcript_id: str | None = None,
    error: str | None = None,
) -> None:
    db.execute(
        text(
            """
            UPDATE public.video_transcription_tasks
            SET status = COALESCE(:status, status),
                progress = COALESCE(:progress, progress),
                transcript_id = COALESCE(:transcript_id, transcript_id),
                error = :error,
                updated_at = NOW(),
                completed_at = CASE
                    WHEN :status IN ('succeeded', 'failed') THEN NOW()
                    ELSE completed_at
                END
            WHERE task_id = :task_id
            """
        ),
        {
            "task_id": task_id,
            "status": status,
            "progress": progress,
            "transcript_id": transcript_id,
            "error": error,
        },
    )
    db.commit()


def create_transcript(
    db: Session,
    *,
    transcript_id: str,
    video_id: int,
    engine: str,
    duration_sec: float,
    segments: list[dict[str, Any]],
) -> dict[str, Any]:
    db.execute(
        text(
            """
            INSERT INTO public.video_transcripts (
                transcript_id, video_oid, source, engine, status, duration_sec
            )
            VALUES (
                :transcript_id, :video_id, 'whisper', :engine, 'ready',
                :duration_sec
            )
            """
        ),
        {
            "transcript_id": transcript_id,
            "video_id": video_id,
            "engine": engine,
            "duration_sec": duration_sec,
        },
    )
    db.execute(
        text(
            """
            INSERT INTO public.transcript_segments (
                transcript_id, seq, start_sec, end_sec, text
            )
            VALUES (
                :transcript_id, :seq, :start_sec, :end_sec, :text
            )
            """
        ),
        [
            {"transcript_id": transcript_id, **segment}
            for segment in segments
        ],
    )
    db.commit()
    return get_transcript(db, transcript_id)


def get_latest_transcript(
    db: Session,
    video_id: int,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT transcript_id, video_oid AS video_id, source, engine,
                status, duration_sec, created_at
            FROM public.video_transcripts
            WHERE video_oid = :video_id AND status = 'ready'
            ORDER BY created_at DESC, transcript_id DESC
            LIMIT 1
            """
        ),
        {"video_id": video_id},
    ).mappings().first()
    if row is None:
        return None
    transcript = dict(row)
    transcript["segments"] = get_transcript_segments(db, transcript["transcript_id"])
    return transcript


def get_transcript(
    db: Session,
    transcript_id: str,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT transcript_id, video_oid AS video_id, source, engine,
                status, duration_sec, created_at
            FROM public.video_transcripts
            WHERE transcript_id = :transcript_id
            """
        ),
        {"transcript_id": transcript_id},
    ).mappings().first()
    if row is None:
        return None
    transcript = dict(row)
    transcript["segments"] = get_transcript_segments(db, transcript_id)
    return transcript


def get_transcript_segments(
    db: Session,
    transcript_id: str,
    *,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT seq, start_sec, end_sec, text
            FROM public.transcript_segments
            WHERE transcript_id = :transcript_id
                AND (
                    CAST(:start_sec AS double precision) IS NULL
                    OR end_sec > CAST(:start_sec AS double precision)
                )
                AND (
                    CAST(:end_sec AS double precision) IS NULL
                    OR start_sec < CAST(:end_sec AS double precision)
                )
            ORDER BY seq
            """
        ),
        {
            "transcript_id": transcript_id,
            "start_sec": start_sec,
            "end_sec": end_sec,
        },
    ).mappings()
    return [dict(row) for row in rows]


def get_outline_transcript(
    db: Session,
    transcript_id: str,
    video_id: int,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT transcript_id, video_oid AS video_id, duration_sec
            FROM public.video_transcripts
            WHERE transcript_id = :transcript_id
                AND video_oid = :video_id
                AND status = 'ready'
            """
        ),
        {"transcript_id": transcript_id, "video_id": video_id},
    ).mappings().first()
    if row is None:
        return None
    transcript = dict(row)
    transcript["segments"] = get_transcript_segments(db, transcript_id)
    return transcript


def create_outline(
    db: Session,
    *,
    outline_id: str,
    playlist_id: int,
    video_id: int,
    transcript_id: str,
    model: str,
    prompt: str,
    gt_timestamps: list[int],
    sections: list[dict[str, Any]],
) -> dict[str, Any]:
    db.execute(
        text(
            """
            INSERT INTO public.outline_experiments (
                outline_id, playlist_id, video_oid, transcript_id, model,
                prompt, gt_timestamps, sections
            )
            VALUES (
                :outline_id, :playlist_id, :video_id, :transcript_id, :model,
                :prompt, CAST(:gt_timestamps AS jsonb),
                CAST(:sections AS jsonb)
            )
            """
        ),
        {
            "outline_id": outline_id,
            "playlist_id": playlist_id,
            "video_id": video_id,
            "transcript_id": transcript_id,
            "model": model,
            "prompt": prompt,
            "gt_timestamps": json.dumps(gt_timestamps),
            "sections": json.dumps(sections, ensure_ascii=False),
        },
    )
    db.commit()
    return get_outline(db, outline_id)


def list_outlines(
    db: Session,
    playlist_id: int,
    video_id: int,
) -> list[dict[str, Any]]:
    rows = db.execute(
        text(
            """
            SELECT outline_id, playlist_id, video_oid AS video_id,
                transcript_id, model, prompt, created_at
            FROM public.outline_experiments
            WHERE playlist_id = :playlist_id AND video_oid = :video_id
            ORDER BY created_at DESC, outline_id DESC
            """
        ),
        {"playlist_id": playlist_id, "video_id": video_id},
    ).mappings()
    return [dict(row) for row in rows]


def get_outline(
    db: Session,
    outline_id: str,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT outline_id, playlist_id, video_oid AS video_id,
                transcript_id, model, prompt, gt_timestamps, sections,
                created_at
            FROM public.outline_experiments
            WHERE outline_id = :outline_id
            """
        ),
        {"outline_id": outline_id},
    ).mappings().first()
    return dict(row) if row is not None else None


def get_latest_viewer_outline(
    db: Session,
    source_url: str,
) -> dict[str, Any] | None:
    row = db.execute(
        text(
            """
            SELECT outline.sections
            FROM public.outline_experiments AS outline
            JOIN public.object AS video ON video.oid = outline.video_oid
            WHERE video.class = 'video' AND video.sourceurl = :source_url
            ORDER BY outline.created_at DESC, outline.outline_id DESC
            LIMIT 1
            """
        ),
        {"source_url": source_url},
    ).mappings().first()
    return dict(row) if row is not None else None
