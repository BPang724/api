import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from services.transcription import (
    TranscriptionServiceError,
    transcribe_youtube_video,
)


class TranscriptionServiceTests(TestCase):
    def test_transcribes_youtube_audio_with_cpu_int8_whisper(self) -> None:
        model_settings = {}

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options
                self.audio_path = Path(
                    options["outtmpl"].replace("%(ext)s", "webm")
                )

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, url, download):
                self.assertions = (url, download)
                self.audio_path.write_bytes(b"audio")
                return {"duration": 120}

            def prepare_filename(self, _info):
                return str(self.audio_path)

        class FakeWhisperModel:
            def __init__(self, model_name, **options):
                model_settings["model_name"] = model_name
                model_settings.update(options)

            def transcribe(self, audio_path, **options):
                model_settings["audio_path"] = audio_path
                model_settings["transcribe_options"] = options
                return iter([
                    SimpleNamespace(start=1.0, end=3.5, text=" Spoken words "),
                ]), SimpleNamespace(duration=120)

        fake_yt_dlp = SimpleNamespace(YoutubeDL=FakeYoutubeDL)
        fake_faster_whisper = SimpleNamespace(WhisperModel=FakeWhisperModel)
        progress = []
        with (
            patch.dict(
                sys.modules,
                {
                    "yt_dlp": fake_yt_dlp,
                    "faster_whisper": fake_faster_whisper,
                },
            ),
            patch.dict("os.environ", {"WHISPER_MODEL": "base"}),
        ):
            duration, segments = transcribe_youtube_video(
                "https://youtu.be/Abcdefgh_12",
                progress_callback=progress.append,
            )

        self.assertEqual(duration, 120)
        self.assertEqual(
            segments,
            [{
                "seq": 0,
                "start_sec": 1.0,
                "end_sec": 3.5,
                "text": "Spoken words",
            }],
        )
        self.assertEqual(model_settings["device"], "cpu")
        self.assertEqual(model_settings["compute_type"], "int8")
        self.assertTrue(progress)

    def test_rejects_non_youtube_urls(self) -> None:
        with self.assertRaises(TranscriptionServiceError):
            transcribe_youtube_video("https://example.com/audio.mp3")
