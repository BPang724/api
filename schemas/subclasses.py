from pydantic import BaseModel, Field, field_validator


class PlaylistCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name", mode="before")
    @classmethod
    def strip_name(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not value:
                raise ValueError("Playlist name must not be blank.")
        return value


class DirectoryResponse(BaseModel):
    pcid: int
    parent_name: str
    cid: int
    child_name: str
    requires_experiment_access: bool
