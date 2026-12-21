import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from core.db import SessionLocal
from repositories.outlines import (
    create_transcript,
    get_transcription_task,
    update_transcription_task,
)
from services.youtube import normalize_youtube_url

logger = logging.getLogger(__name__)
transcription_lock = threading.Lock()


class TranscriptionServiceError(Exception):
    pass


def _report_progress(task_id: str, progress: int) -> None:
    with SessionLocal() as db:
        update_transcription_task(db, task_id, progress=progress)


def process_transcription_task(task_id: str) -> None:
    with transcription_lock:
        with SessionLocal() as db:
            task = get_transcription_task(db, task_id)
            if task is None or task["status"] != "queued":
                return
            update_transcription_task(
                db,
                task_id,
                status="running",
                progress=1,
            )

        try:
            duration_sec, segments = transcribe_youtube_video(
                task["source_url"],
                progress_callback=lambda progress: _report_progress(
                    task_id,
                    progress,
                ),
            )
            transcript_id = f"tr_{uuid4()}"
            with SessionLocal() as db:
                create_transcript(
                    db,
                    transcript_id=transcript_id,
                    video_id=task["video_id"],
                    engine="faster-whisper",
                    duration_sec=duration_sec,
                    segments=segments,
                )
                update_transcription_task(
                    db,
                    task_id,
                    status="succeeded",
                    progress=100,
                    transcript_id=transcript_id,
                    error=None,
                )
        except Exception as error:
            logger.exception(
                "Transcription task %s failed",
                task_id,
            )
            with SessionLocal() as db:
                update_transcription_task(
                    db,
                    task_id,
                    status="failed",
                    error=(
                        str(error)
                        if isinstance(error, TranscriptionServiceError)
                        else "逐字稿轉錄失敗，請確認影片可存取及 Whisper 設定。"
                    ),
                )


def transcribe_youtube_video(
    source_url: str,
    *,
    progress_callback: Callable[[int], None] | None = None,
) -> tuple[float, list[dict[str, Any]]]:
    try:
        _, canonical_url = normalize_youtube_url(source_url)
    except ValueError as error:
        raise TranscriptionServiceError("影片網址不是有效的 YouTube 影片。") from error

    model_name = os.getenv("WHISPER_MODEL", "base").strip().lower()
    if model_name not in {"tiny", "base"}:
        raise TranscriptionServiceError(
            "WHISPER_MODEL 僅支援 tiny 或 base。"
        )

    try:
        import yt_dlp
    except ImportError as error:
        raise TranscriptionServiceError(
            "尚未安裝 yt-dlp，請依 requirements.txt 安裝後重啟 API。"
        ) from error

    try:
        from faster_whisper import WhisperModel
    except ImportError as error:
        raise TranscriptionServiceError(
            "尚未安裝 faster-whisper，請依 requirements.txt 安裝後重啟 API。"
        ) from error

    if progress_callback:
        progress_callback(5)

    try:
        with tempfile.TemporaryDirectory(prefix="autoutline-audio-") as directory:
            output_template = str(Path(directory) / "audio.%(ext)s")
            options = {
                "format": "bestaudio/best",
                "outtmpl": output_template,
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "max_filesize": 512 * 1024 * 1024,
                "socket_timeout": 30,
                "retries": 2,
            }
            with yt_dlp.YoutubeDL(options) as downloader:
                video_info = downloader.extract_info(
                    canonical_url,
                    download=True,
                )
                if not isinstance(video_info, dict):
                    raise TranscriptionServiceError(
                        "無法取得 YouTube 影片音訊。"
                    )
                audio_path = Path(downloader.prepare_filename(video_info))

            if not audio_path.is_file():
                raise TranscriptionServiceError(
                    "YouTube 音訊下載未產生可用檔案。"
                )
            if progress_callback:
                progress_callback(10)

            model = WhisperModel(
                model_name,
                device="cpu",
                compute_type="int8",
            )
            generated_segments, transcription_info = model.transcribe(
                str(audio_path),
                beam_size=1,
                vad_filter=True,
            )
            duration_sec = float(
                video_info.get("duration")
                or getattr(transcription_info, "duration", 0)
                or 0
            )
            segments: list[dict[str, Any]] = []
            last_progress = 10
            for generated in generated_segments:
                start_sec = max(0.0, float(generated.start))
                end_sec = float(generated.end)
                text = str(generated.text).strip()
                if end_sec <= start_sec or not text:
                    continue
                segments.append({
                    "seq": len(segments),
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "text": text,
                })
                duration_sec = max(duration_sec, end_sec)
                if progress_callback and duration_sec > 0:
                    progress = min(
                        95,
                        10 + int(85 * end_sec / duration_sec),
                    )
                    if progress > last_progress:
                        progress_callback(progress)
                        last_progress = progress

    except TranscriptionServiceError:
        raise
    except Exception as error:
        raise TranscriptionServiceError(
            "無法下載或轉錄此 YouTube 影片，請稍後重試。"
        ) from error

    if not segments:
        raise TranscriptionServiceError("此影片未產生可用的逐字稿內容。")
    if duration_sec <= 0:
        duration_sec = max(segment["end_sec"] for segment in segments)
    if progress_callback:
        progress_callback(98)
    return duration_sec, segments
