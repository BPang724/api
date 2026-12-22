from unittest import TestCase
from unittest.mock import Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import main
from core.db import get_db
from core.security import get_current_member, get_experiment_member
from repositories.experiments import get_experiment, save_run_results
import routers.experiments as experiment_routes
from schemas.experiments import RunCreate, WorkerVideoResult
from services.config_hash import compute_config_hash
from services.worker import WorkerError


class ExperimentRunApiTests(TestCase):
    def setUp(self) -> None:
        self.db = Mock()
        self.config = {
            "schema_version": "1.0",
            "video_source": "playlist",
            "tolerance_seconds": 2,
            "pre_scan": {"interval_seconds": 15, "nullable": None},
            "frame_detection": {"frame_sample_step": 3},
        }
        self.experiment = {
            "experiment_id": "exp_test",
            "experiment_name": "Test",
            **self.config,
            "config_hash": compute_config_hash(self.config),
        }

    def test_experiment_routes_have_a_dedicated_openapi_tag(self) -> None:
        schema = main.app.openapi()
        for path, operations in schema["paths"].items():
            if "/experiments" not in path and "/runs" not in path:
                continue
            for operation in operations.values():
                if isinstance(operation, dict) and "responses" in operation:
                    self.assertIn("experiments", operation["tags"])

    def test_duplicate_check_uses_server_computed_hash(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        with patch(
            "routers.experiments.find_experiments_by_hash",
            return_value=[],
        ) as find_matches:
            response = TestClient(main.app).post(
                "/api/experiments/check-duplicates",
                json=self.config,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["config_hash"], self.experiment["config_hash"])
        find_matches.assert_called_once_with(self.db, self.experiment["config_hash"])

    def test_experiment_object_validate_and_create(self) -> None:
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_experiment_member] = lambda: Mock()
        self.addCleanup(main.app.dependency_overrides.clear)
        payload = {"class": "experiment", "data": {
            "experiment_name": "Test", **self.config,
        }}
        created = {
            **self.experiment, "experiment_id": "31",
            "created_at": "2025-01-01T00:00:00Z",
        }
        with (
            patch("routers.experiments.experiment_object_ids_enabled", return_value=True),
            patch("routers.experiments.find_experiments_by_hash", return_value=[]) as find,
            patch("routers.experiments.create_experiment", return_value=created) as create,
        ):
            client = TestClient(main.app)
            checked = client.post("/api/object?validate_only=true", json=payload)
            self.assertEqual(checked.status_code, 200)
            self.assertEqual(checked.json()["config_hash"], self.experiment["config_hash"])
            find.assert_called_once_with(self.db, self.experiment["config_hash"])
            create.assert_not_called()
            saved = client.post("/api/object", json=payload)

        self.assertEqual(saved.status_code, 201)
        self.assertEqual(saved.json()["experiment_id"], "31")
        self.assertEqual(create.call_args.args[4], self.experiment["config_hash"])

    def test_experiment_object_is_gated_and_requires_access(self) -> None:
        payload = {"class": "experiment", "data": {
            "experiment_name": "Test", **self.config,
        }}
        main.app.dependency_overrides[get_db] = lambda: self.db
        main.app.dependency_overrides[get_experiment_member] = lambda: Mock()
        self.addCleanup(main.app.dependency_overrides.clear)
        with patch("routers.experiments.experiment_object_ids_enabled", return_value=False):
            self.assertEqual(TestClient(main.app).post("/api/object", json=payload).status_code, 503)
        del main.app.dependency_overrides[get_experiment_member]
        self.assertEqual(TestClient(main.app).post("/api/object", json=payload).status_code, 401)
        main.app.dependency_overrides[get_current_member] = lambda: Mock(id=100)
        with patch("core.security.has_experiment_access", return_value=False):
            self.assertEqual(TestClient(main.app).post("/api/object", json=payload).status_code, 403)

    def test_object_eid_rejects_noncanonical_values(self) -> None:
        with patch("repositories.experiments.experiment_object_ids_enabled", return_value=True):
            for value in ("exp_test", "01", "0", "2147483648"):
                with self.subTest(value=value):
                    self.assertIsNone(get_experiment(self.db, value))
        self.db.execute.assert_not_called()

    def test_object_eid_is_sent_to_the_worker_as_a_string(self) -> None:
        experiment = {**self.experiment, "experiment_id": "31"}
        video = {
            "video_id": 41,
            "source_url": "https://youtube.com/watch?v=Abcdefgh_12",
            "ground_truth_timestamps": [12],
        }
        worker_response = {
            "run_id": "worker-run-1",
            "experiment_id": "31",
            "config_hash": experiment["config_hash"],
            "hash_match": True,
            "status": "queued",
        }
        with (
            patch("routers.experiments.get_experiment", return_value=experiment),
            patch("routers.experiments.is_annotation_playlist", return_value=True),
            patch("routers.experiments.get_playlist_videos", return_value=[video]),
            patch("routers.experiments.create_run") as create_run,
            patch("routers.experiments.start_worker_run", return_value=worker_response) as worker,
            patch("routers.experiments.attach_worker_run"),
        ):
            result = experiment_routes.create_experiment_run(
                RunCreate(experiment_id="31", playlist_id=21), db=self.db
            )

        self.assertEqual(result["experiment_id"], "31")
        self.assertEqual(worker.call_args.args[0]["experiment_id"], "31")
        self.assertEqual(create_run.call_args.kwargs["experiment_id"], "31")

    def test_completed_run_retry_does_not_replace_newer_shared_result(self) -> None:
        results = [
            {"video_id": 31, "metrics": {"precision": 0.5}},
            {"video_id": 32, "metrics": {"precision": 0.8}},
        ]
        self.db.execute.return_value.mappings.return_value.one.return_value = {
            "experiment_id": "exp_test",
            "playlist_id": 21,
            "request_payload": {"videos": [{"video_id": 31}, {"video_id": 32}]},
            "status": "succeeded",
            "results": results,
        }
        save_run_results(
            self.db, run_id="run_1", status="succeeded",
            results=list(reversed(results)), error=None,
        )
        self.assertEqual(self.db.execute.call_count, 1)
        self.db.commit.assert_called_once_with()

        with self.assertRaises(RuntimeError):
            save_run_results(
                self.db, run_id="run_1", status="succeeded",
                results=[
                    {"video_id": 31, "metrics": {"precision": 1.0}},
                    {"video_id": 32, "metrics": {"precision": 0.8}},
                ],
                error=None,
            )

    def test_run_rejects_non_playlist_experiment_before_worker_call(self) -> None:
        experiment = {**self.experiment, "video_source": "folder"}
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        with (
            patch("routers.experiments.get_experiment", return_value=experiment),
            patch("routers.experiments.start_worker_run") as start_worker,
        ):
            response = TestClient(main.app).post(
                "/api/runs",
                json={"experiment_id": "exp_test", "playlist_id": 21},
            )

        self.assertEqual(response.status_code, 400)
        start_worker.assert_not_called()

    def test_run_sends_database_videos_and_ground_truth_to_worker(self) -> None:
        video = {
            "video_id": 31,
            "source_url": "https://youtube.com/watch?v=Abcdefgh_12",
            "ground_truth_timestamps": [12, 45],
        }
        worker_response = {
            "run_id": "worker-run-1",
            "experiment_id": "exp_test",
            "config_hash": self.experiment["config_hash"],
            "hash_match": True,
            "status": "queued",
            "results": None,
            "error": None,
        }
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        with (
            patch("routers.experiments.get_experiment", return_value=self.experiment),
            patch("routers.experiments.is_annotation_playlist", return_value=True),
            patch("routers.experiments.get_playlist_videos", return_value=[video]),
            patch("routers.experiments.create_run") as create_run,
            patch(
                "routers.experiments.start_worker_run",
                return_value=worker_response,
            ) as start_worker,
            patch("routers.experiments.attach_worker_run") as attach_run,
        ):
            response = TestClient(main.app).post(
                "/api/runs",
                json={"experiment_id": "exp_test", "playlist_id": 21},
            )

        self.assertEqual(response.status_code, 202)
        payload = start_worker.call_args.args[0]
        self.assertEqual(payload["video_source"], "playlist")
        self.assertEqual(payload["playlist_id"], "21")
        self.assertEqual(
            payload["videos"],
            [{
                "video_id": "31",
                "url_or_path": video["source_url"],
                "ground_truth_timestamps": [12, 45],
            }],
        )
        self.assertEqual(payload["config_hash"], self.experiment["config_hash"])
        self.assertEqual(create_run.call_args.kwargs["playlist_id"], 21)
        self.assertEqual(
            create_run.call_args.kwargs["request_payload"]["videos"],
            [video],
        )
        attach_run.assert_called_once()

    def test_worker_error_is_recorded_and_returned(self) -> None:
        video = {
            "video_id": 31,
            "source_url": "https://youtube.com/watch?v=Abcdefgh_12",
            "ground_truth_timestamps": [12],
        }
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        with (
            patch("routers.experiments.get_experiment", return_value=self.experiment),
            patch("routers.experiments.is_annotation_playlist", return_value=True),
            patch("routers.experiments.get_playlist_videos", return_value=[video]),
            patch("routers.experiments.create_run"),
            patch(
                "routers.experiments.start_worker_run",
                side_effect=WorkerError("Worker rejected request."),
            ),
            patch("routers.experiments.save_run_results") as save_results,
        ):
            response = TestClient(main.app).post(
                "/api/runs",
                json={"experiment_id": "exp_test", "playlist_id": 21},
            )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], "Worker rejected request.")
        self.assertEqual(save_results.call_args.kwargs["status"], "failed")

    def test_run_rejects_hash_mismatch_in_persisted_experiment(self) -> None:
        invalid_experiment = {**self.experiment, "config_hash": "0" * 64}
        with (
            patch("routers.experiments.get_experiment", return_value=invalid_experiment),
            patch("routers.experiments.is_annotation_playlist", return_value=True),
            patch("routers.experiments.get_playlist_videos") as get_videos,
        ):
            with self.assertRaises(HTTPException) as raised:
                experiment_routes.create_experiment_run(
                    RunCreate(experiment_id="exp_test", playlist_id=21),
                    db=self.db,
                )

        self.assertEqual(raised.exception.status_code, 409)
        get_videos.assert_not_called()

    def test_succeeded_status_persists_results_for_all_submitted_videos(self) -> None:
        video_result = {
            "video_id": "31",
            "slides_detected": 4,
            "predicted_timestamps": [12.5, 45.0],
            "metrics": {
                "tp": 2,
                "fp": 0,
                "fn": 0,
                "tolerance_seconds": 2,
                "precision": 1,
                "recall": 1,
                "f1_score": 1,
            },
            "csv_path": "runs/worker-run-1/31.csv",
        }
        stored_run = {
            "run_id": "run_local-1",
            "worker_run_id": "worker-run-1",
            "experiment_id": "exp_test",
            "playlist_id": 21,
            "config_hash": self.experiment["config_hash"],
            "status": "running",
            "results": None,
            "error": None,
        }
        normalized_result = {**video_result, "video_id": 31}
        completed_run = {
            **stored_run,
            "status": "succeeded",
            "results": [normalized_result],
        }
        worker_response = {
            "run_id": "worker-run-1",
            "experiment_id": "exp_test",
            "config_hash": self.experiment["config_hash"],
            "hash_match": True,
            "status": "succeeded",
            "results": [video_result],
            "error": None,
        }
        main.app.dependency_overrides[get_db] = lambda: self.db
        self.addCleanup(main.app.dependency_overrides.clear)

        with (
            patch("routers.experiments.get_run", side_effect=[stored_run, completed_run]),
            patch("routers.experiments.get_worker_run_status", return_value=worker_response),
            patch("routers.experiments.save_run_results") as save_results,
        ):
            response = TestClient(main.app).get("/api/runs/run_local-1")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "succeeded")
        self.assertEqual(response.json()["results"], [normalized_result])
        save_results.assert_called_once()
        self.assertEqual(save_results.call_args.kwargs["status"], "succeeded")
        self.assertEqual(save_results.call_args.kwargs["results"], [normalized_result])

    def test_worker_rejects_non_numeric_video_id(self) -> None:
        result = {
            "video_id": "not-an-object-id",
            "slides_detected": 0,
            "predicted_timestamps": [],
            "metrics": {
                "tp": 0,
                "fp": 0,
                "fn": 0,
                "tolerance_seconds": 2,
                "precision": 0,
                "recall": 0,
                "f1_score": 0,
            },
            "csv_path": "output.csv",
        }
        with self.assertRaises(ValidationError):
            WorkerVideoResult.model_validate(result)

