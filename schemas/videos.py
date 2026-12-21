from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
)

MAX_GROUND_TRUTH_SECONDS = 99 * 60 * 60 + 59 * 60 + 59


class AnnotationVideoCreate(BaseModel):
    source_url: str = Field(min_length=1, max_length=400)

    @field_validator("source_url", mode="before")
    @classmethod
    def strip_source_url(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("YouTube URL must not be blank.")
        return value


class AnnotationVideoResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    cid: int
    vid: int
    title: str
    object_class: str = Field(alias="class")
    source_url: str = Field(alias="sourceurl")
    rank: int | None
    mg: int | None


class AnnotationVideoGroundTruthUpdate(BaseModel):
    ground_truth: list[StrictInt]

    @field_validator("ground_truth")
    @classmethod
    def validate_ground_truth(cls, values: list[int]) -> list[int]:
        if any(
            value < 0 or value > MAX_GROUND_TRUTH_SECONDS
            for value in values
        ):
            raise ValueError("Ground Truth seconds are out of range.")
        if len(values) != len(set(values)):
            raise ValueError("Ground Truth seconds must be unique.")
        return sorted(values)


class AnnotationVideoGroundTruthResponse(BaseModel):
    vid: int
    ground_truth: list[int]