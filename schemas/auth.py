from pydantic import BaseModel, ConfigDict


class MemberProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    mid: int
    name: str | None
    email: str
    picture: str | None
    can_access_experiments: bool
