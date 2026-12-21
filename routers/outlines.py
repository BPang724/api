import math
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Path,
    Query,
    status,
)
from sqlalchemy.orm import Session

from core.db import get_db
from core.security import get_experiment_member
from repositories.co import is_annotation_playlist
from repositories.outlines import (
    create_outline,
    create_transcription_task,
    get_annotation_video,
    get_latest_transcript,
    get_latest_viewer_outline,
    get_outline,
    get_outline_transcript,
    get_transcription_task,
    get_transcript,
    get_transcript_segments,
    list_outlines,
)
from schemas.outlines import (
    OutlineCreate,
    OutlineGenerateRequest,
    OutlineGenerateResponse,
    OutlineHistoryItem,
    OutlineResponse,
    TranscriptResponse,
    TranscriptTaskCreate,
    TranscriptTaskResponse,
    ViewerOutlineResponse,
)
from services.outline_generation import (
    OutlineGenerationError,
    generate_outline_sections,
    get_available_outline_models,
)
from services.transcription import process_transcription_task

router = APIRouter(
    tags=["outlines"],
    dependencies=[Depends(get_experiment_member)],
)
viewer_router = APIRouter(tags=["outlines"])


@viewer_router.get(
    "/videos/{youtube_video_id}/outline",
    response_model=ViewerOutlineResponse,
)
def read_viewer_outline(
    youtube_video_id: str = Path(pattern=r"^[A-Za-z0-9_-]{11}$"),
    db: Session = Depends(get_db),
) -> dict:
    outline = get_latest_viewer_outline(
        db,
        f"https://www.youtube.com/watch?v={youtube_video_id}",
    )
    if outline is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No saved outline for this video.",
        )
    return outline


def _require_video(db: Session, playlist_id: int, video_id: int) -> dict:
    if not is_annotation_playlist(db, playlist_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Playlist not found.",
        )
    video = get_annotation_video(db, playlist_id, video_id)
    if video is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video not found in this Playlist.",
        )
    return video


def _ground_truth_timestamps(video: dict) -> list[int]:
    timestamps = video["gt_timestamps"]
    if (
        not isinstance(timestamps, list)
        or any(type(value) is not int or value < 0 for value in timestamps)
        or len(timestamps) != len(set(timestamps))
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Video Ground Truth data is invalid.",
        )
    return sorted(timestamps)


def _intervals(
    ground_truth: list[int],
    duration_sec: float,
) -> list[tuple[float, float]]:
    if duration_sec <= 0 or any(timestamp >= duration_sec for timestamp in ground_truth):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Ground Truth timestamp is outside the transcript duration.",
        )
    boundaries = sorted({0, *ground_truth, duration_sec})
    return [
        (start_sec, end_sec)
        for start_sec, end_sec in zip(boundaries, boundaries[1:])
        if end_sec > start_sec
    ]


def _transcript_or_404(
    db: Session,
    transcript_id: str,
    video_id: int,
) -> dict:
    transcript = get_outline_transcript(db, transcript_id, video_id)
    if transcript is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ready transcript not found for this video.",
        )
    return transcript


@router.get(
    "/outlines/models",
    response_model=list[str],
)
def read_outline_models() -> list[str]:
    return get_available_outline_models()


@router.post(
    "/transcripts/generate",
    response_model=TranscriptTaskResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_transcription(
    request: TranscriptTaskCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    video = _require_video(db, request.playlist_id, request.video_id)
    task_id = f"tr_task_{uuid4()}"
    create_transcription_task(
        db,
        task_id=task_id,
        playlist_id=request.playlist_id,
        video_id=request.video_id,
        source_url=video["source_url"],
    )
    background_tasks.add_task(process_transcription_task, task_id)
    return {
        "task_id": task_id,
        "playlist_id": request.playlist_id,
        "video_id": request.video_id,
        "status": "queued",
        "progress": 0,
        "transcript_id": None,
        "error": None,
    }


@router.get(
    "/transcripts/tasks/{task_id}",
    response_model=TranscriptTaskResponse,
)
def read_transcription_task(
    task_id: str,
    db: Session = Depends(get_db),
) -> dict:
    task = get_transcription_task(db, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transcription task not found.",
        )
    _require_video(db, task["playlist_id"], task["video_id"])
    return task


@router.get(
    "/transcripts/latest",
    response_model=TranscriptResponse | None,
)
def read_latest_transcript(
    playlist_id: int = Query(gt=0),
    video_id: int = Query(gt=0),
    db: Session = Depends(get_db),
) -> dict | None:
    _require_video(db, playlist_id, video_id)
    return get_latest_transcript(db, video_id)


@router.get(
    "/transcripts/{transcript_id}",
    response_model=TranscriptResponse,
)
def read_transcript(
    transcript_id: str,
    playlist_id: int = Query(gt=0),
    start_sec: float | None = Query(default=None, ge=0),
    end_sec: float | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
) -> dict:
    if (
        (start_sec is not None and not math.isfinite(start_sec))
        or (end_sec is not None and not math.isfinite(end_sec))
        or (
            start_sec is not None
            and end_sec is not None
            and end_sec <= start_sec
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Transcript time range is invalid.",
        )
    transcript = get_transcript(db, transcript_id)
    if transcript is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transcript not found.",
        )
    _require_video(db, playlist_id, transcript["video_id"])
    transcript["segments"] = get_transcript_segments(
        db,
        transcript_id,
        start_sec=start_sec,
        end_sec=end_sec,
    )
    return transcript


@router.post(
    "/outlines/generate",
    response_model=OutlineGenerateResponse,
)
def generate_outline(
    request: OutlineGenerateRequest,
    db: Session = Depends(get_db),
) -> dict:
    video = _require_video(db, request.playlist_id, request.video_id)
    transcript = _transcript_or_404(
        db,
        request.transcript_id,
        request.video_id,
    )
    ground_truth = _ground_truth_timestamps(video)
    try:
        sections = generate_outline_sections(
            model=request.model,
            prompt=request.prompt,
            ground_truth=ground_truth,
            duration_sec=transcript["duration_sec"],
            transcript_segments=transcript["segments"],
        )
    except OutlineGenerationError as error:
        raise HTTPException(
            status_code=error.status_code,
            detail=str(error),
        ) from error
    return {
        "playlist_id": request.playlist_id,
        "video_id": request.video_id,
        "transcript_id": request.transcript_id,
        "model": request.model,
        "prompt": request.prompt,
        "gt_timestamps": ground_truth,
        "sections": sections,
    }


@router.post(
    "/outlines",
    response_model=OutlineResponse,
    status_code=status.HTTP_201_CREATED,
)
def save_outline(
    request: OutlineCreate,
    db: Session = Depends(get_db),
) -> dict:
    video = _require_video(db, request.playlist_id, request.video_id)
    transcript = _transcript_or_404(
        db,
        request.transcript_id,
        request.video_id,
    )
    ground_truth = _ground_truth_timestamps(video)
    expected_intervals = _intervals(
        ground_truth,
        transcript["duration_sec"],
    )
    actual_intervals = [
        (section.start_sec, section.end_sec)
        for section in request.sections
    ]
    if actual_intervals != expected_intervals:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Outline sections must match the Ground Truth intervals.",
        )
    if request.model not in get_available_outline_models():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Selected model is not enabled on this server.",
        )

    return create_outline(
        db,
        outline_id=f"out_exp_{uuid4()}",
        playlist_id=request.playlist_id,
        video_id=request.video_id,
        transcript_id=request.transcript_id,
        model=request.model,
        prompt=request.prompt,
        gt_timestamps=ground_truth,
        sections=[
            section.model_dump(mode="json")
            for section in request.sections
        ],
    )


@router.get(
    "/outlines",
    response_model=list[OutlineHistoryItem],
)
def read_outline_history(
    playlist_id: int = Query(gt=0),
    video_id: int = Query(gt=0),
    db: Session = Depends(get_db),
) -> list[dict]:
    _require_video(db, playlist_id, video_id)
    return list_outlines(db, playlist_id, video_id)


@router.get(
    "/outlines/{outline_id}",
    response_model=OutlineResponse,
)
def read_outline(
    outline_id: str,
    db: Session = Depends(get_db),
) -> dict:
    outline = get_outline(db, outline_id)
    if outline is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Outline experiment not found.",
        )
    _require_video(db, outline["playlist_id"], outline["video_id"])
    return outline
