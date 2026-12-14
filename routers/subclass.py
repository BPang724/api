from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from core.db import get_db
from core.security import get_current_member
from repositories.subclasses import get_subclasses_by_pcid

router = APIRouter(
    prefix="/subclass",
    tags=["subclass"],
    dependencies=[Depends(get_current_member)],
)


@router.get("/pcid/{id}")
def read_subclasses_by_pcid(
    id: int = Path(ge=0),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Return all child classes for a parent class ID."""

    return get_subclasses_by_pcid(db, id)
