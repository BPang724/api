from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from core.db import get_db
from core.config import experiment_object_ids_enabled
from core.security import get_experiment_member
from repositories.co import is_annotation_playlist
from repositories.experiments import (
    attach_worker_run,
    create_experiment,
    create_run,
    find_experiments_by_hash,
    get_experiment,
    get_experiment_overview,
    get_playlist_videos,
    get_run,
    list_experiments,
    save_run_results,
)
from schemas.experiments import (
    DuplicateCheckResponse,
    ExperimentConfig,
    ExperimentCreate,
    ExperimentOverviewResponse,
    ExperimentObjectCreate,
    ExperimentResponse,
    RunCreate,
    RunExperimentRequest,
    RunResponse,
    WorkerRunResponse,
)
from services.config_hash import compute_config_hash
from services.worker import (
    WorkerError,
    get_worker_run_status,
    start_worker_run,
)

router = APIRouter(tags=["experiments"])


@router.post(
    "/object",
    response_model=DuplicateCheckResponse | ExperimentResponse,
    dependencies=[Depends(get_experiment_member)],
)
def create_experiment_object(
    payload: ExperimentObjectCreate,
    response: Response,
    validate_only: bool = False,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    if not experiment_object_ids_enabled():
        raise HTTPException(status_code=503, detail="Experiment objects are not enabled.")
    if validate_only:
        return check_experiment_duplicates(payload.data, db)
    response.status_code = 201
    return create_experiment_endpoint(payload.data, db)


@router.get(
    "/overview",
    response_model=ExperimentOverviewResponse,
    dependencies=[Depends(get_experiment_member)],
)
def read_experiment_overview(
    db: Session = Depends(get_db),
) -> dict[str, object]:
    rows = get_experiment_overview(db)
    return {
        "experiment_count": rows[0]["experiment_count"],
        "experiments": [row for row in rows if row["experiment_id"] is not None],
    }


@router.get(
    "/experiments",
    response_model=list[ExperimentResponse],
)
def read_experiments(
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    return list_experiments(db)


@router.post(
    "/experiments/check-duplicates",
    response_model=DuplicateCheckResponse,
)
def check_experiment_duplicates(
    config: ExperimentConfig,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    config_hash = config.calculate_hash()
    return {
        "config_hash": config_hash,
        "matches": find_experiments_by_hash(db, config_hash),
    }


@router.post(
    "/experiments",
    response_model=ExperimentResponse,
    status_code=201,
)
def create_experiment_endpoint(
    experiment: ExperimentCreate,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    config = experiment.hash_payload()
    config_hash = compute_config_hash(config)
    experiment_id = f"exp_{uuid4()}"
    return create_experiment(
        db,
        experiment_id,
        experiment.experiment_name,
        config,
        config_hash,
    )


def _run_response(
    run: dict[str, object],
) -> dict[str, object]:
    results = run["results"]
    return {
        "run_id": run["run_id"],
        "experiment_id": run["experiment_id"],
        "playlist_id": run["playlist_id"],
        "config_hash": run["config_hash"],
        "status": run["status"],
        "results": results,
        "error": run["error"],
    }


def _persist_worker_status(
    db: Session,
    *,
    run_id: str,
    status: str,
    results: list[dict[str, object]] | None,
    error: str | None,
) -> None:
    try:
        save_run_results(
            db,
            run_id=run_id,
            status=status,
            results=results,
            error=error,
        )
    except ValueError as exc:
        db.rollback()
        message = f"Worker results are invalid: {exc}"
        save_run_results(
            db,
            run_id=run_id,
            status="failed",
            results=None,
            error=message,
        )
        raise HTTPException(status_code=502, detail=message) from exc


@router.post(
    "/runs",
    response_model=RunResponse,
    status_code=202,
)
def create_experiment_run(
    run_request: RunCreate,
    db: Session = Depends(get_db),
) -> dict[str, object]:
    experiment = get_experiment(db, run_request.experiment_id)
    if experiment is None:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    if experiment["video_source"] != "playlist":
        raise HTTPException(
            status_code=400,
            detail="Only playlist video sources are supported.",
        )
    if not is_annotation_playlist(db, run_request.playlist_id):
        raise HTTPException(status_code=400, detail="Playlist not found.")

    try:
        experiment_config = ExperimentConfig.model_validate(
            {
                "schema_version": experiment["schema_version"],
                "video_source": experiment["video_source"],
                "tolerance_seconds": experiment["tolerance_seconds"],
                "pre_scan": experiment["pre_scan"],
                "frame_detection": experiment["frame_detection"],
            }
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=409,
            detail="Stored experiment configuration is invalid.",
        ) from exc
    config_hash = experiment_config.calculate_hash()
    if config_hash != experiment["config_hash"]:
        raise HTTPException(
            status_code=409,
            detail="Stored experiment configuration hash does not match.",
        )

    videos = get_playlist_videos(db, run_request.playlist_id)
    if not videos:
        raise HTTPException(
            status_code=400,
            detail="The selected Playlist has no videos.",
        )
    try:
        worker_request = RunExperimentRequest.model_validate(
            {
                **experiment_config.model_dump(),
                "experiment_id": run_request.experiment_id,
                "playlist_id": run_request.playlist_id,
                "config_hash": config_hash,
                "videos": [
                    {
                        **video,
                        "ground_truth_timestamps": (
                            video["ground_truth_timestamps"] or []
                        ),
                    }
                    for video in videos
                ],
            }
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=409,
            detail="Playlist contains invalid video or Ground Truth data.",
        ) from exc
    payload = worker_request.model_dump(mode="json")
    worker_payload = worker_request.model_dump(mode="json", by_alias=True)
    local_run_id = f"run_{uuid4()}"
    create_run(
        db,
        run_id=local_run_id,
        experiment_id=run_request.experiment_id,
        playlist_id=run_request.playlist_id,
        config_hash=config_hash,
        request_payload=payload,
    )
    try:
        worker_data = start_worker_run(worker_payload)
        worker_run = WorkerRunResponse.model_validate(worker_data)
    except (WorkerError, ValueError) as exc:
        save_run_results(
            db,
            run_id=local_run_id,
            status="failed",
            results=None,
            error=str(exc),
        )
        status_code = exc.status_code if isinstance(exc, WorkerError) else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    if (
        not worker_run.hash_match
        or worker_run.experiment_id != run_request.experiment_id
        or worker_run.config_hash != config_hash
    ):
        error = "Worker rejected the experiment configuration hash."
        save_run_results(
            db,
            run_id=local_run_id,
            status="failed",
            results=None,
            error=error,
        )
        raise HTTPException(status_code=502, detail=error)

    attach_worker_run(
        db,
        run_id=local_run_id,
        worker_run_id=worker_run.run_id,
        status=worker_run.status,
    )
    results = (
        [result.model_dump(mode="json") for result in worker_run.results]
        if worker_run.results is not None
        else None
    )
    if worker_run.status in {"succeeded", "failed"}:
        _persist_worker_status(
            db,
            run_id=local_run_id,
            status=worker_run.status,
            results=results,
            error=worker_run.error,
        )
    return {
        "run_id": local_run_id,
        "experiment_id": run_request.experiment_id,
        "playlist_id": run_request.playlist_id,
        "config_hash": config_hash,
        "status": worker_run.status,
        "results": results,
        "error": worker_run.error,
    }


@router.get(
    "/runs/{run_id}",
    response_model=RunResponse,
)
def read_experiment_run(
    run_id: str = Path(min_length=1, max_length=100),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    if run["status"] in {"succeeded", "failed"}:
        return _run_response(run)
    worker_run_id = run["worker_run_id"]
    if not isinstance(worker_run_id, str) or not worker_run_id:
        raise HTTPException(
            status_code=502,
            detail="Worker run has not been registered.",
        )

    try:
        worker_data = get_worker_run_status(worker_run_id)
        if worker_data.get("error") == "not_found":
            raise HTTPException(status_code=404, detail="Worker run not found.")
        worker_run = WorkerRunResponse.model_validate(worker_data)
    except WorkerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if (
        not worker_run.hash_match
        or worker_run.run_id != worker_run_id
        or worker_run.experiment_id != run["experiment_id"]
        or worker_run.config_hash != run["config_hash"]
    ):
        error = "Worker status does not match the stored run."
        save_run_results(
            db,
            run_id=run_id,
            status="failed",
            results=None,
            error=error,
        )
        raise HTTPException(status_code=502, detail=error)

    results = (
        [result.model_dump(mode="json") for result in worker_run.results]
        if worker_run.results is not None
        else None
    )
    _persist_worker_status(
        db,
        run_id=run_id,
        status=worker_run.status,
        results=results,
        error=worker_run.error,
    )
    refreshed_run = get_run(db, run_id)
    if refreshed_run is None:
        raise HTTPException(status_code=500, detail="Run disappeared after update.")
    return _run_response(refreshed_run)
