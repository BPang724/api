from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, StrictInt, model_validator


class TranscriptTaskCreate(BaseModel):
    playlist_id: StrictInt = Field(gt=0)
    video_id: StrictInt = Field(gt=0)


class TranscriptTaskResponse(BaseModel):
    task_id: str
    playlist_id: int
    video_id: int
    status: Literal["queued", "running", "succeeded", "failed"]
    progress: int = Field(ge=0, le=100)
    transcript_id: str | None
    error: str | None


class TranscriptSegment(BaseModel):
    seq: StrictInt = Field(ge=0)
    start_sec: float = Field(ge=0, allow_inf_nan=False)
    end_sec: float = Field(gt=0, allow_inf_nan=False)
    text: str = Field(max_length=20_000)

    @model_validator(mode="after")
    def validate_segment_range(self) -> "TranscriptSegment":
        if self.end_sec <= self.start_sec:
            raise ValueError("Transcript segment end must be after start.")
        return self


class TranscriptResponse(BaseModel):
    transcript_id: str
    video_id: int
    source: Literal["cc", "whisper", "manual"]
    engine: str
    status: Literal["ready"]
    duration_sec: float = Field(gt=0, allow_inf_nan=False)
    segments: list[TranscriptSegment]
    created_at: datetime


class OutlineGenerateRequest(BaseModel):
    playlist_id: StrictInt = Field(gt=0)
    video_id: StrictInt = Field(gt=0)
    transcript_id: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=20_000)

    @classmethod
    def _strip_nonblank(cls, value: str, field_name: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError(f"{field_name} must not be blank.")
        return value

    @model_validator(mode="after")
    def strip_text_fields(self) -> "OutlineGenerateRequest":
        self.prompt = self._strip_nonblank(self.prompt, "Prompt")
        self.model = self._strip_nonblank(self.model, "Model")
        return self


class OutlineSection(BaseModel):
    start_sec: float = Field(ge=0, allow_inf_nan=False)
    end_sec: float = Field(gt=0, allow_inf_nan=False)
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(max_length=12_000)

    @model_validator(mode="after")
    def validate_interval(self) -> "OutlineSection":
        if self.end_sec <= self.start_sec:
            raise ValueError("Outline section end must be after start.")
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("Outline section title must not be blank.")
        return self


class OutlineGenerateResponse(BaseModel):
    playlist_id: int
    video_id: int
    transcript_id: str
    model: str
    prompt: str
    gt_timestamps: list[int]
    sections: list[OutlineSection]


class ViewerOutlineResponse(BaseModel):
    sections: list[OutlineSection]


class OutlineCreate(BaseModel):
    playlist_id: StrictInt = Field(gt=0)
    video_id: StrictInt = Field(gt=0)
    transcript_id: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1, max_length=20_000)
    sections: list[OutlineSection] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def strip_text_fields(self) -> "OutlineCreate":
        self.prompt = self.prompt.strip()
        self.model = self.model.strip()
        if not self.prompt or not self.model:
            raise ValueError("Prompt and model must not be blank.")
        return self


class OutlineHistoryItem(BaseModel):
    outline_id: str
    video_id: int
    transcript_id: str
    model: str
    prompt: str
    created_at: datetime


class OutlineResponse(OutlineHistoryItem):
    playlist_id: int
    gt_timestamps: list[int]
    sections: list[OutlineSection]
