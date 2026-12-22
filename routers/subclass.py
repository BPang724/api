from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.db import get_db
from core.security import (
    get_current_member,
    get_experiment_member,
    has_experiment_access,
)
from models.member import Member
from repositories.subclasses import (
    create_annotation_playlist,
    delete_annotation_playlist,
    get_class_requires_experiment_access,
    get_subclasses_by_pcid,
)
from schemas.subclasses import DirectoryResponse, PlaylistCreate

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

    rows = get_subclasses_by_pcid(
        db, id, include_restricted=can_access_experiments
    )
    if can_access_experiments:
        return rows
    return [
        row for row in rows
        if row["requires_experiment_access"] is not True
    ]


def _get_annotation_directory(
    db: Session,
) -> dict[str, object] | None:
    return next(
        (
            row for row in get_subclasses_by_pcid(db, 0)
            if row["child_name"] == "影片標註"
        ),
        None,
    )


@router.post(
    "/pcid/{id}",
    response_model=DirectoryResponse,
    status_code=201,
    dependencies=[Depends(get_experiment_member)],
)
def create_playlist(
    playlist: PlaylistCreate,
    id: int = Path(ge=0),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Create a playlist class under the root-level annotation directory."""

    annotation_directory = _get_annotation_directory(db)
    if annotation_directory is None:
        raise HTTPException(
            status_code=503,
            detail="The annotation directory is not configured.",
        )
    if id != annotation_directory["cid"]:
        raise HTTPException(
            status_code=404,
            detail="Annotation directory not found.",
        )

    children = get_subclasses_by_pcid(db, id)
    if any(row["child_name"] == playlist.name for row in children):
        raise HTTPException(
            status_code=409,
            detail="A playlist with this name already exists.",
        )

    try:
        return create_annotation_playlist(
            db,
            id,
            playlist.name,
        )
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A playlist with this name already exists.",
        ) from exc


@router.delete(
    "/pcid/{id}/{cid}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(get_experiment_member)],
)
def delete_playlist(
    id: int = Path(ge=0),
    cid: int = Path(ge=0),
    db: Session = Depends(get_db),
) -> Response:
    """Delete an empty playlist class without deleting shared objects."""

    annotation_directory = _get_annotation_directory(db)
    if annotation_directory is None:
        raise HTTPException(
            status_code=503,
            detail="The annotation directory is not configured.",
        )
    if id != annotation_directory["cid"]:
        raise HTTPException(
            status_code=404,
            detail="Annotation directory not found.",
        )

    playlists = get_subclasses_by_pcid(db, id)
    if not any(row["cid"] == cid for row in playlists):
        raise HTTPException(status_code=404, detail="Playlist not found.")
    if get_subclasses_by_pcid(db, cid):
        raise HTTPException(
            status_code=409,
            detail="Remove child directories before deleting this playlist.",
        )

    try:
        deleted = delete_annotation_playlist(db, id, cid)
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Playlist is still referenced and cannot be deleted.",
        ) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Playlist not found.")

    return Response(status_code=status.HTTP_204_NO_CONTENT)
