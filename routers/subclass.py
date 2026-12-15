from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy.orm import Session

from core.db import get_db
from core.security import get_current_member, has_experiment_access
from models.member import Member
from repositories.subclasses import (
    get_class_requires_experiment_access,
    get_subclasses_by_pcid,
)

router = APIRouter(
    prefix="/subclass",
    tags=["subclass"],
    dependencies=[Depends(get_current_member)],
)


@router.get("/pcid/{id}")
def read_subclasses_by_pcid(
    id: int = Path(ge=0),
    member: Member = Depends(get_current_member),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Return all child classes for a parent class ID."""

    parent_requires_access = get_class_requires_experiment_access(db, id)
    if parent_requires_access is None:
        return []
    can_access_experiments = has_experiment_access(member.id)
    if parent_requires_access is True and not can_access_experiments:
        raise HTTPException(
            status_code=403,
            detail="This account does not have access to experiment data.",
        )

    rows = get_subclasses_by_pcid(db, id)
    if can_access_experiments:
        return rows
    return [
        row for row in rows
        if row["requires_experiment_access"] is not True
    ]
