from datetime import datetime
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializationInfo,
    StrictInt,
    field_serializer,
    field_validator,
)

from services.config_hash import (
    JsonValue,
    canonical_config_json,
    compute_config_hash,
    experiment_config,
)


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(min_length=1, max_length=32)
    video_source: Literal["playlist"]
    tolerance_seconds: float = Field(ge=0, allow_inf_nan=False)
    pre_scan: dict[str, Any]
    frame_detection: dict[str, Any]

    @field_validator("pre_scan", "frame_detection", mode="after")
    @classmethod
    def reject_non_json_numbers(cls, value: dict[str, Any]) -> dict[str, Any]:
        canonical_config_json(value)
        return value

    @field_validator("tolerance_seconds")
    @classmethod
    def validate_tolerance_for_hash(cls, value: float) -> float:
        canonical_config_json(value)
        return value

    def hash_payload(self) -> dict[str, JsonValue]:
        return experiment_config(
            schema_version=self.schema_version,
            video_source=self.video_source,
            tolerance_seconds=self.tolerance_seconds,
            pre_scan=self.pre_scan,
            frame_detection=self.frame_detection,
        )

    def calculate_hash(self) -> str:
        return compute_config_hash(self.hash_payload())


class ExperimentCreate(ExperimentConfig):
    experiment_name: str = Field(min_length=1, max_length=200)

    @field_validator("experiment_name")
    @classmethod
    def strip_experiment_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Experiment name must not be blank.")
        return value


class ExperimentObjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    object_class: Literal["experiment"] = Field(alias="class")
    data: ExperimentCreate


class ExperimentResponse(ExperimentConfig):
    experiment_id: str
    experiment_name: str
    config_hash: str
    created_at: datetime


class DuplicateCheckResponse(BaseModel):
    config_hash: str
    matches: list[ExperimentResponse]


class OverviewExperiment(BaseModel):
    experiment_id: str
    experiment_name: str
    playlist_id: int | None
    playlist_name: str | None
    precision: float | None = Field(ge=0, le=1, allow_inf_nan=False)
    recall: float | None = Field(ge=0, le=1, allow_inf_nan=False)
    f1: float | None = Field(ge=0, le=1, allow_inf_nan=False)


class ExperimentOverviewResponse(BaseModel):
    experiment_count: int = Field(ge=0)
    experiments: list[OverviewExperiment]


class RunCreate(BaseModel):
    experiment_id: str = Field(min_length=1, max_length=100)
    playlist_id: StrictInt = Field(gt=0)


class WorkerVideo(BaseModel):
    video_id: StrictInt = Field(gt=0)
    source_url: str = Field(
        min_length=1,
        max_length=400,
        serialization_alias="url_or_path",
    )
    ground_truth_timestamps: list[StrictInt]

    @field_serializer("video_id")
    def serialize_video_id(self, value: int, info: SerializationInfo) -> int | str:
        return str(value) if info.by_alias else value

    @field_validator("source_url")
    @classmethod
    def strip_source_url(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Video source URL must not be blank.")
        return value

    @field_validator("ground_truth_timestamps")
    @classmethod
    def validate_ground_truth(cls, values: list[int]) -> list[int]:
        if any(value < 0 for value in values):
            raise ValueError("Ground Truth timestamps must be nonnegative.")
        if len(values) != len(set(values)):
            raise ValueError("Ground Truth timestamps must be unique.")
        return sorted(values)


class WorkerVideoMetrics(BaseModel):
    tp: StrictInt = Field(ge=0)
    fp: StrictInt = Field(ge=0)
    fn: StrictInt = Field(ge=0)
    tolerance_seconds: float = Field(ge=0, allow_inf_nan=False)
    precision: float = Field(ge=0, le=1, allow_inf_nan=False)
    recall: float = Field(ge=0, le=1, allow_inf_nan=False)
    f1_score: float = Field(ge=0, le=1, allow_inf_nan=False)


class WorkerVideoResult(BaseModel):
    video_id: StrictInt = Field(gt=0)
    slides_detected: StrictInt = Field(ge=0)
    predicted_timestamps: list[float]
    metrics: WorkerVideoMetrics
    csv_path: str

    @field_validator("video_id", mode="before")
    @classmethod
    def parse_worker_video_id(cls, value: Any) -> Any:
        if isinstance(value, str) and value.isascii() and value.isdecimal():
            return int(value)
        return value


class RunExperimentRequest(ExperimentConfig):
    experiment_id: str
    playlist_id: StrictInt
    config_hash: str
    videos: list[WorkerVideo] = Field(min_length=1)

    @field_serializer("playlist_id")
    def serialize_playlist_id(self, value: int, info: SerializationInfo) -> int | str:
        return str(value) if info.by_alias else value


class WorkerRunResponse(BaseModel):
    run_id: str
    experiment_id: str
    config_hash: str
    hash_match: bool
    status: Literal["queued", "running", "succeeded", "failed"]
    results: list[WorkerVideoResult] | None = None
    error: str | None = None


class RunResponse(BaseModel):
    run_id: str
    experiment_id: str
    playlist_id: int
    config_hash: str
    status: str
    results: list[WorkerVideoResult] | None = None
    error: str | None = None

