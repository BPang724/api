from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch
from urllib.error import HTTPError

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app import main
from core.db import get_db
from core.security import get_current_member
from repositories.co import (
    create_annotation_video,
    get_co_by_cid,
    set_annotation_video_ground_truth,
)
from schemas.videos import (
    AnnotationVideoCreate,
    AnnotationVideoGroundTruthResponse,
    AnnotationVideoGroundTruthUpdate,
    AnnotationVideoResponse,
)
from services.youtube import (
    YouTubeMetadataError,
    YouTubeVideoUnavailableError,
    fetch_youtube_title,
    normalize_youtube_url,
)


class YouTubeURLTests(TestCase):
    def test_normalizes_supported_youtube_urls(self) -> None:
        urls = [
            "https://www.youtube.com/watch?v=Abcdefgh_12&list=PL123",
            "https://youtu.be/Abcdefgh_12?t=45",
            "https://www.youtube.com/shorts/Abcdefgh_12",
            "https://www.youtube-nocookie.com/embed/Abcdefgh_12",
        ]

        for source_url in urls:
            with self.subTest(source_url=source_url):
                self.assertEqual(
                    normalize_youtube_url(source_url),
                    (
                        "Abcdefgh_12",
                        "https://www.youtube.com/watch?v=Abcdefgh_12",
                    ),
                )

    def test_rejects_non_youtube_and_malformed_urls(self) -> None:
        for source_url in (
            "https://youtube.com.evil.example/watch?v=Abcdefgh_12",
            "https://www.youtube.com/watch?v=short-id",
            "https://example.com/watch?v=Abcdefgh_12",
        ):
            with self.subTest(source_url=source_url):
                with self.assertRaises(ValueError):
                    normalize_youtube_url(source_url)

    def test_fetches_title_from_oembed(self) -> None:
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"title": "  A lesson  "}'

        with patch("services.youtube.urlopen", return_value=response) as open_url:
            title = fetch_youtube_title("Abcdefgh_12")

        self.assertEqual(title, "A lesson")
        self.assertIn("youtube.com/oembed", open_url.call_args.args[0].full_url)

    def test_unavailable_video_raises_specific_error(self) -> None:
        error = HTTPError(
            "https://www.youtube.com/oembed",
            404,
            "Not found",
            None,
            None,
        )
        with patch("services.youtube.urlopen", side_effect=error):
            with self.assertRaises(YouTubeVideoUnavailableError):
                fetch_youtube_title("Abcdefgh_12")


class AnnotationVideoApiTests(TestCase):
    def setUp(self) -> None:
        self.db = Mock()
        self.video = AnnotationVideoCreate(
            source_url=" https://youtu.be/Abcdefgh_12 "
        )
        self.created_video = {
            "cid": 21,
            "vid": 31,
            "title": "A lesson",
            "class": "video",
            "sourceurl": "https://www.youtube.com/watch?v=Abcdefgh_12",
            "rank": None,
            "mg": None,
        }

    def test_create_video_uses_youtube_title_and_canonical_url(self) -> None:
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch(
                "app.main.normalize_youtube_url",
                return_value=(
                    "Abcdefgh_12",
                    "https://www.youtube.com/watch?v=Abcdefgh_12",
                ),
            ),
            patch("app.main.fetch_youtube_title", return_value="A lesson"),
            patch(
                "app.main.create_annotation_video",
                return_value=self.created_video,
            ) as create_video,
        ):
            result = main.create_root_co_video(
                video=self.video,
                cid=21,
                db=self.db,
            )

        self.assertEqual(result, self.created_video)
        create_video.assert_called_once_with(
            self.db,
            21,
            "A lesson",
            "https://www.youtube.com/watch?v=Abcdefgh_12",
        )

    def test_rejects_non_playlist_before_fetching_metadata(self) -> None:
        with (
            patch("app.main.is_annotation_playlist", return_value=False),
            patch("app.main.fetch_youtube_title") as fetch_title,
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_root_co_video(
                    video=self.video,
                    cid=21,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 404)
        fetch_title.assert_not_called()

    def test_rejects_non_youtube_url_before_fetching_metadata(self) -> None:
        invalid_video = AnnotationVideoCreate(
            source_url="https://example.com/video"
        )
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch("app.main.fetch_youtube_title") as fetch_title,
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_root_co_video(
                    video=invalid_video,
                    cid=21,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 422)
        fetch_title.assert_not_called()

    def test_create_endpoint_requires_authentication(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        response = TestClient(main.app).post(
            "/api/root/co/21",
            json={"source_url": "https://youtu.be/Abcdefgh_12"},
        )

        self.assertEqual(response.status_code, 401)

    def test_create_endpoint_requires_experiment_member(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_current_member] = lambda: Mock(id=12)
        self.addCleanup(main.app.dependency_overrides.clear)

        with patch("core.security.has_experiment_access", return_value=False):
            response = TestClient(main.app).post(
                "/api/root/co/21",
                json={"source_url": "https://youtu.be/Abcdefgh_12"},
            )

        self.assertEqual(response.status_code, 403)

    def test_video_endpoints_expose_vid_in_responses(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_current_member] = lambda: Mock(id=12)
        self.addCleanup(main.app.dependency_overrides.clear)
        with (
            patch("core.security.has_experiment_access", return_value=True),
            patch("app.main.has_experiment_access", return_value=True),
            patch("app.main.get_class_requires_experiment_access", return_value=True),
            patch("app.main.get_co_by_cid", return_value=[self.created_video]),
            patch("app.main.is_annotation_playlist", return_value=True),
            patch("app.main.fetch_youtube_title", return_value="A lesson"),
            patch("app.main.create_annotation_video", return_value=self.created_video),
            patch(
                "app.main.set_annotation_video_ground_truth",
                return_value={"vid": 31, "ground_truth": [12, 45]},
            ),
        ):
            client = TestClient(main.app)
            listed = client.get("/api/root/co/21")
            created = client.post(
                "/api/root/co/21",
                json={"source_url": "https://youtu.be/Abcdefgh_12"},
            )
            updated = client.put(
                "/api/root/co/21/31/ground-truth",
                json={"ground_truth": [12, 45]},
            )

        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json(), [self.created_video])
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json(), self.created_video)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json(), {"vid": 31, "ground_truth": [12, 45]})

    def test_maps_unavailable_video_to_validation_error(self) -> None:
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch(
                "app.main.normalize_youtube_url",
                return_value=(
                    "Abcdefgh_12",
                    "https://www.youtube.com/watch?v=Abcdefgh_12",
                ),
            ),
            patch(
                "app.main.fetch_youtube_title",
                side_effect=YouTubeVideoUnavailableError,
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_root_co_video(
                    video=self.video,
                    cid=21,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 422)

    def test_maps_metadata_service_failure_to_bad_gateway(self) -> None:
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch(
                "app.main.normalize_youtube_url",
                return_value=(
                    "Abcdefgh_12",
                    "https://www.youtube.com/watch?v=Abcdefgh_12",
                ),
            ),
            patch(
                "app.main.fetch_youtube_title",
                side_effect=YouTubeMetadataError,
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_root_co_video(
                    video=self.video,
                    cid=21,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 502)

    def test_duplicate_video_rolls_back_and_returns_conflict(self) -> None:
        self.db.rollback = Mock()
        database_error = Mock()
        database_error.diag.constraint_name = "uq_annotation_playlist_video"
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch(
                "app.main.normalize_youtube_url",
                return_value=(
                    "Abcdefgh_12",
                    "https://www.youtube.com/watch?v=Abcdefgh_12",
                ),
            ),
            patch("app.main.fetch_youtube_title", return_value="A lesson"),
            patch(
                "app.main.create_annotation_video",
                side_effect=IntegrityError("statement", {}, database_error),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                main.create_root_co_video(
                    video=self.video,
                    cid=21,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 409)
        self.db.rollback.assert_called_once_with()

    def test_unrelated_integrity_error_is_not_reported_as_duplicate(self) -> None:
        self.db.rollback = Mock()
        database_error = Mock()
        database_error.diag.constraint_name = "object_pkey"
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch(
                "app.main.normalize_youtube_url",
                return_value=(
                    "Abcdefgh_12",
                    "https://www.youtube.com/watch?v=Abcdefgh_12",
                ),
            ),
            patch("app.main.fetch_youtube_title", return_value="A lesson"),
            patch(
                "app.main.create_annotation_video",
                side_effect=IntegrityError("statement", {}, database_error),
            ),
        ):
            with self.assertRaises(IntegrityError):
                main.create_root_co_video(
                    video=self.video,
                    cid=21,
                    db=self.db,
                )

        self.db.rollback.assert_called_once_with()

    def test_create_repository_uses_scoped_database_function(self) -> None:
        result = Mock()
        result.mappings.return_value.one.return_value = self.created_video
        self.db.execute.return_value = result

        created = create_annotation_video(
            self.db,
            21,
            "A lesson",
            "https://www.youtube.com/watch?v=Abcdefgh_12",
        )

        self.assertEqual(created, self.created_video)
        self.assertIn(
            "public.create_annotation_video",
            str(self.db.execute.call_args.args[0]),
        )
        self.assertIn("oid AS vid", str(self.db.execute.call_args.args[0]))
        self.db.commit.assert_called_once_with()

    def test_playlist_co_query_uses_object_relationships_when_unmapped(self) -> None:
        class_mapping = Mock()
        class_mapping.mappings.return_value.first.return_value = None
        object_rows = Mock()
        object_rows.mappings.return_value = [self.created_video]
        self.db.execute.side_effect = [class_mapping, object_rows]

        with patch("repositories.co.is_annotation_playlist", return_value=False):
            rows = get_co_by_cid(self.db, 21)

        self.assertEqual(rows, [self.created_video])
        self.assertIn(
            "public.co AS relation",
            str(self.db.execute.call_args.args[0]),
        )

    def test_response_model_exposes_vid(self) -> None:
        response = AnnotationVideoResponse.model_validate(self.created_video)

        self.assertEqual(response.model_dump(by_alias=True), self.created_video)

    def test_ground_truth_endpoint_requires_authentication(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        response = TestClient(main.app).put(
            "/api/root/co/21/31/ground-truth",
            json={"ground_truth": [12, 45]},
        )

        self.assertEqual(response.status_code, 401)

    def test_updates_ground_truth_for_annotation_playlist_video(self) -> None:
        update = AnnotationVideoGroundTruthUpdate(
            ground_truth=[45, 12]
        )
        expected = {"vid": 31, "ground_truth": [12, 45]}
        with (
            patch("app.main.is_annotation_playlist", return_value=True),
            patch(
                "app.main.set_annotation_video_ground_truth",
                return_value=expected,
            ) as update_ground_truth,
        ):
            result = main.update_root_co_video_ground_truth(
                update,
                cid=21,
                vid=31,
                db=self.db,
            )

        self.assertEqual(result, expected)
        update_ground_truth.assert_called_once_with(
            self.db,
            21,
            31,
            [12, 45],
        )

    def test_ground_truth_update_rejects_non_playlist(self) -> None:
        update = AnnotationVideoGroundTruthUpdate(ground_truth=[12])
        with (
            patch("app.main.is_annotation_playlist", return_value=False),
            patch(
                "app.main.set_annotation_video_ground_truth"
            ) as update_ground_truth,
        ):
            with self.assertRaises(HTTPException) as raised:
                main.update_root_co_video_ground_truth(
                    update,
                    cid=21,
                    vid=31,
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 404)
        update_ground_truth.assert_not_called()

    def test_ground_truth_update_requires_unique_in_range_seconds(self) -> None:
        update = AnnotationVideoGroundTruthUpdate(
            ground_truth=[45, 12, 0]
        )
        self.assertEqual(update.ground_truth, [0, 12, 45])

        for values in ([12, 12], [-1], [360000], [True]):
            with self.subTest(values=values):
                with self.assertRaises(ValidationError):
                    AnnotationVideoGroundTruthUpdate(ground_truth=values)

    def test_ground_truth_response_preserves_integer_seconds(self) -> None:
        response = AnnotationVideoGroundTruthResponse.model_validate(
            {"vid": 31, "ground_truth": [12, 45]}
        )

        self.assertEqual(response.ground_truth, [12, 45])

    def test_ground_truth_repository_calls_scoped_database_function(self) -> None:
        result = Mock()
        result.mappings.return_value.one.return_value = {
            "ground_truth": [12, 45]
        }
        self.db.execute.return_value = result

        updated = set_annotation_video_ground_truth(
            self.db,
            21,
            31,
            [12, 45],
        )

        self.assertEqual(
            updated,
            {"vid": 31, "ground_truth": [12, 45]},
        )
        self.assertIn(
            "public.set_annotation_video_ground_truth",
            str(self.db.execute.call_args.args[0]),
        )
        self.assertEqual(
            self.db.execute.call_args.args[1]["ground_truth"],
            "[12, 45]",
        )
        self.db.commit.assert_called_once_with()

    def test_playlist_video_query_selects_ground_truth(self) -> None:
        object_rows = Mock()
        object_rows.mappings.return_value = []
        self.db.execute.return_value = object_rows

        with patch("repositories.co.is_annotation_playlist", return_value=True):
            get_co_by_cid(self.db, 21)

        self.assertIn(
            "entity.ground_truth",
            str(self.db.execute.call_args.args[0]),
        )
        self.assertIn(
            "entity.oid AS vid",
            str(self.db.execute.call_args.args[0]),
        )