from sqlalchemy import text
from sqlalchemy.orm import Session


def get_subclasses_by_pcid(
    db: Session,
    pcid: int,
    *,
    include_restricted: bool = True,
) -> list[dict[str, object]]:
    statement = text(
        """
        SELECT
            directory.pcid,
            directory.parent_name,
            directory.cid,
            directory.child_name,
            directory.requires_experiment_access,
            EXISTS (
                SELECT 1
                FROM public.vd_subclass AS child
                WHERE child.pcid = directory.cid
                    AND (:include_restricted
                        OR child.requires_experiment_access IS FALSE)
            ) AS has_children
        FROM public.vd_subclass AS directory
        WHERE directory.pcid = :pcid
        ORDER BY directory.cid
        """
    )
    rows = db.execute(
        statement, {"pcid": pcid, "include_restricted": include_restricted}
    ).mappings()
    return [dict(row) for row in rows]


def create_annotation_playlist(
    db: Session,
    pcid: int,
    child_name: str,
) -> dict[str, object]:
    cid = db.execute(
        text(
            """
            SELECT public.create_annotation_playlist(
                :pcid,
                CAST(:child_name AS varchar)
            )
            """
        ),
        {
            "pcid": pcid,
            "child_name": child_name,
        },
    ).scalar_one()
    row = db.execute(
        text(
            """
            SELECT
                pcid,
                parent_name,
                cid,
                child_name,
                requires_experiment_access
            FROM public.vd_subclass
            WHERE pcid = :pcid AND cid = :cid
            """
        ),
        {"pcid": pcid, "cid": cid},
    ).mappings().one()
    db.commit()
    return dict(row)


def delete_annotation_playlist(db: Session, pcid: int, cid: int) -> bool:
    deleted = db.execute(
        text(
            """
            SELECT public.delete_annotation_playlist(
                :pcid,
                :cid
            )
            """
        ),
        {"pcid": pcid, "cid": cid},
    ).scalar_one()
    if deleted:
        db.commit()
    return deleted


def get_class_requires_experiment_access(
    db: Session,
    cid: int,
) -> bool | None:
    statement = text(
        """
        SELECT requires_experiment_access
        FROM public.class
        WHERE cid = :cid
        """
    )
    return db.execute(statement, {"cid": cid}).scalar_one_or_none()
