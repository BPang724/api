from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import main
from core.db import get_db
from core.security import get_experiment_member
from repositories.outlines import get_latest_viewer_outline


class ViewerOutlineRepositoryTests(TestCase):
    def test_selects_latest_outline_for_matching_video_url(self) -> None:
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.execute(text("ATTACH DATABASE ':memory:' AS public"))
            connection.execute(text(
                "CREATE TABLE public.object "
                "(oid INTEGER PRIMARY KEY, class TEXT, sourceurl TEXT)"
            ))
            connection.execute(text(
                "CREATE TABLE public.outline_experiments "
                "(outline_id TEXT, video_oid INTEGER, sections TEXT, created_at TEXT)"
            ))
            connection.execute(text(
                "INSERT INTO public.object VALUES "
                "(1, 'video', 'https://www.youtube.com/watch?v=Abcdefgh_12'), "
                "(2, 'video', 'https://www.youtube.com/watch?v=OtherVideo1'), "
                "(3, 'other', 'https://www.youtube.com/watch?v=Abcdefgh_12')"
            ))
            connection.execute(text(
                "INSERT INTO public.outline_experiments VALUES "
                "('old', 1, 'old sections', '2025-01-01'), "
                "('a', 1, 'earlier tie', '2025-01-02'), "
                "('b', 1, 'latest sections', '2025-01-02'), "
                "('other video', 2, 'wrong video', '2025-01-03'), "
                "('other class', 3, 'wrong class', '2025-01-04')"
            ))

        with Session(engine) as db:
            self.assertEqual(
                get_latest_viewer_outline(
                    db, "https://www.youtube.com/watch?v=Abcdefgh_12"
                ),
                {"sections": "latest sections"},
            )
            self.assertIsNone(get_latest_viewer_outline(
                db, "https://www.youtube.com/watch?v=Missing0001"
            ))


class ViewerOutlineApiTests(TestCase):
    def setUp(self) -> None:
        self.db = Mock()
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

    def test_public_outline_contains_only_sections(self) -> None:
        saved = {
            "sections": [{
                "start_sec": 0,
                "end_sec": 60,
                "title": "Introduction",
                "summary": "Overview",
                "private_field": "ignored",
            }],
            "prompt": "private",
            "model": "private",
        }
        with patch(
            "routers.outlines.get_latest_viewer_outline",
            return_value=saved,
        ) as lookup:
            response = TestClient(main.app).get(
                "/api/videos/Abcdefgh_12/outline"
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "sections": [{
                "start_sec": 0,
                "end_sec": 60,
                "title": "Introduction",
                "summary": "Overview",
            }],
        })
        lookup.assert_called_once_with(
            self.db,
            "https://www.youtube.com/watch?v=Abcdefgh_12",
        )

    def test_missing_outline_and_invalid_video_id(self) -> None:
        with patch(
            "routers.outlines.get_latest_viewer_outline",
            return_value=None,
        ) as lookup:
            client = TestClient(main.app)
            self.assertEqual(
                client.get("/api/videos/Abcdefgh_12/outline").status_code,
                404,
            )
            self.assertEqual(
                client.get("/api/videos/invalid/outline").status_code,
                422,
            )
        self.assertEqual(lookup.call_count, 1)


class OutlineApiTests(TestCase):
    def setUp(self) -> None:
        self.db = Mock()
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_experiment_member] = lambda: Mock()
        self.addCleanup(main.app.dependency_overrides.clear)

    def test_models_endpoint_returns_configured_models(self) -> None:
        with patch(
            "routers.outlines.get_available_outline_models",
            return_value=["gemini-3.8-flash"],
        ):
            response = TestClient(main.app).get("/api/outlines/models")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), ["gemini-3.8-flash"])

    def test_transcription_endpoint_creates_a_pollable_background_task(self) -> None:
        video = {
            "source_url": "https://www.youtube.com/watch?v=Abcdefgh_12",
        }
        with (
            patch("routers.outlines.is_annotation_playlist", return_value=True),
            patch("routers.outlines.get_annotation_video", return_value=video),
            patch("routers.outlines.create_transcription_task") as create_task,
            patch("routers.outlines.process_transcription_task") as process_task,
        ):
            response = TestClient(main.app).post(
                "/api/transcripts/generate",
                json={"playlist_id": 21, "video_id": 31},
            )

        self.assertEqual(response.status_code, 202)
        result = response.json()
        self.assertEqual(result["status"], "queued")
        self.assertEqual(result["playlist_id"], 21)
        create_task.assert_called_once()
        process_task.assert_called_once_with(result["task_id"])

    def test_outline_generation_uses_database_ground_truth(self) -> None:
        video = {"gt_timestamps": [0, 50]}
        transcript = {
            "duration_sec": 100,
            "segments": [
                {"start_sec": 0, "end_sec": 30, "text": "Opening"},
                {"start_sec": 50, "end_sec": 90, "text": "Details"},
            ],
        }
        sections = [
            {
                "start_sec": 0,
                "end_sec": 50,
                "title": "Introduction",
                "summary": "Introduce the topic.",
            },
            {
                "start_sec": 50,
                "end_sec": 100,
                "title": "Details",
                "summary": "Explain the details.",
            },
        ]
        with (
            patch("routers.outlines.is_annotation_playlist", return_value=True),
            patch("routers.outlines.get_annotation_video", return_value=video),
            patch(
                "routers.outlines.get_outline_transcript",
                return_value=transcript,
            ),
            patch(
                "routers.outlines.generate_outline_sections",
                return_value=sections,
            ) as generate_sections,
        ):
            response = TestClient(main.app).post(
                "/api/outlines/generate",
                json={
                    "playlist_id": 21,
                    "video_id": 31,
                    "transcript_id": "tr_test",
                    "model": "gemini-3.8-flash",
                    "prompt": "Make a concise outline.",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["gt_timestamps"], [0, 50])
        self.assertEqual(len(response.json()["sections"]), 2)
        self.assertEqual(
            generate_sections.call_args.kwargs["ground_truth"],
            [0, 50],
        )

    def test_outline_generation_rejects_an_empty_ground_truth(self) -> None:
        with (
            patch("routers.outlines.is_annotation_playlist", return_value=True),
            patch(
                "routers.outlines.get_annotation_video",
                return_value={"gt_timestamps": []},
            ),
            patch(
                "routers.outlines.get_outline_transcript",
                return_value={
                    "duration_sec": 100,
                    "segments": [{"start_sec": 0, "end_sec": 10, "text": "Text"}],
                },
            ),
        ):
            response = TestClient(main.app).post(
                "/api/outlines/generate",
                json={
                    "playlist_id": 21,
                    "video_id": 31,
                    "transcript_id": "tr_test",
                    "model": "gemini-3.8-flash",
                    "prompt": "Make a concise outline.",
                },
            )

        self.assertEqual(response.status_code, 422)

    def test_save_outline_persists_a_ground_truth_snapshot(self) -> None:
        video = {"gt_timestamps": [0, 50]}
        transcript = {
            "duration_sec": 100,
            "segments": [{"start_sec": 0, "end_sec": 90, "text": "Text"}],
        }
        saved = {
            "outline_id": "out_exp_test",
            "playlist_id": 21,
            "video_id": 31,
            "transcript_id": "tr_test",
            "model": "gemini-3.8-flash",
            "prompt": "Make a concise outline.",
            "gt_timestamps": [0, 50],
            "sections": [
                {
                    "start_sec": 0,
                    "end_sec": 50,
                    "title": "Intro",
                    "summary": "Introduction.",
                },
                {
                    "start_sec": 50,
                    "end_sec": 100,
                    "title": "Details",
                    "summary": "Details.",
                },
            ],
            "created_at": "2026-01-01T00:00:00Z",
        }
        with (
            patch.dict("os.environ", {"OUTLINE_MODELS": "gemini-3.8-flash"}),
            patch("routers.outlines.is_annotation_playlist", return_value=True),
            patch("routers.outlines.get_annotation_video", return_value=video),
            patch(
                "routers.outlines.get_outline_transcript",
                return_value=transcript,
            ),
            patch(
                "routers.outlines.create_outline",
                return_value=saved,
            ) as create_outline,
        ):
            response = TestClient(main.app).post(
                "/api/outlines",
                json={
                    "playlist_id": 21,
                    "video_id": 31,
                    "transcript_id": "tr_test",
                    "model": "gemini-3.8-flash",
                    "prompt": "Make a concise outline.",
                    "sections": saved["sections"],
                },
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["gt_timestamps"], [0, 50])
        self.assertEqual(
            create_outline.call_args.kwargs["gt_timestamps"],
            [0, 50],
        )

    def test_save_outline_rejects_sections_not_matching_ground_truth(self) -> None:
        with (
            patch.dict("os.environ", {"OUTLINE_MODELS": "gemini-3.8-flash"}),
            patch("routers.outlines.is_annotation_playlist", return_value=True),
            patch(
                "routers.outlines.get_annotation_video",
                return_value={"gt_timestamps": [0, 50]},
            ),
            patch(
                "routers.outlines.get_outline_transcript",
                return_value={"duration_sec": 100, "segments": []},
            ),
            patch("routers.outlines.create_outline") as create_outline,
        ):
            response = TestClient(main.app).post(
                "/api/outlines",
                json={
                    "playlist_id": 21,
                    "video_id": 31,
                    "transcript_id": "tr_test",
                    "model": "gemini-3.8-flash",
                    "prompt": "Make a concise outline.",
                    "sections": [{
                        "start_sec": 0,
                        "end_sec": 100,
                        "title": "One section",
                        "summary": "Incorrect intervals.",
                    }],
                },
            )

        self.assertEqual(response.status_code, 422)
        create_outline.assert_not_called()
