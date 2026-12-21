"""Database queries for class-object relationships."""

import json

from sqlalchemy import text
from sqlalchemy.orm import Session


def _get_video_objects_by_cid(
    db: Session,
    cid: int,
) -> list[dict[str, object]]:
    rows = db.execute(
        text(
            """
            SELECT
                relation.cid,
                entity.oid AS vid,
                relation.rank,
                relation.mg,
                entity.title,
                entity.class,
                entity.sourceurl,
                entity.ground_truth
            FROM public.co AS relation
            JOIN public.object AS entity ON entity.oid = relation.oid
            WHERE relation.cid = :cid
                AND entity.class = 'video'
            ORDER BY relation.rank NULLS LAST, entity.oid
            """
        ),
        {"cid": cid},
    ).mappings()
    return [dict(row) for row in rows]


def get_co_by_cid(db: Session, cid: int) -> list[dict[str, object]]:
    if is_annotation_playlist(db, cid):
        return _get_video_objects_by_cid(db, cid)

    class_row = db.execute(
        text("SELECT des FROM public.eer_subclass WHERE cid = :cid"),
        {"cid": cid},
    ).mappings().first()
    if class_row is None:
        return _get_video_objects_by_cid(db, cid)

    view_name = class_row["des"]
    if not isinstance(view_name, str) or not view_name.strip():
        raise RuntimeError(f"Class {cid} does not have a view name in des")
    view_name = view_name.strip()

    relation = db.execute(
        text(
            """
            SELECT relation.relname
            FROM pg_catalog.pg_class AS relation
            JOIN pg_catalog.pg_namespace AS namespace
                ON namespace.oid = relation.relnamespace
            WHERE namespace.nspname = 'public'
                AND relation.relkind IN ('v', 'm')
                AND relation.relname IN (
                    CAST(:view_name AS name),
                    CAST(:lower_view_name AS name)
                )
            ORDER BY (
                relation.relname = CAST(:view_name AS name)
            ) DESC
            LIMIT 1
            """
        ),
        {
            "view_name": view_name,
            "lower_view_name": view_name.lower(),
        },
    ).mappings().first()
    if relation is None:
        raise RuntimeError(
            f"View public.{view_name} configured for class {cid} does not exist"
        )

    quoted_view_name = db.get_bind().dialect.identifier_preparer.quote(
        relation["relname"]
    )
    statement = text(
        f"SELECT * FROM public.{quoted_view_name} WHERE cid = :cid"
    )
    rows = db.execute(statement, {"cid": cid}).mappings()
    return [dict(row) for row in rows]


def is_annotation_playlist(db: Session, cid: int) -> bool:
    result = db.execute(
        text(
            """
            SELECT EXISTS (
                SELECT 1
                FROM public.vd_subclass AS playlist
                JOIN public.vd_subclass AS annotation
                    ON annotation.cid = playlist.pcid
                WHERE annotation.pcid = 0
                    AND annotation.child_name = '影片標註'
                    AND annotation.requires_experiment_access IS TRUE
                    AND playlist.cid = :cid
                    AND playlist.requires_experiment_access IS TRUE
            )
            """
        ),
        {"cid": cid},
    ).scalar_one()
    return bool(result)


def create_annotation_video(
    db: Session,
    cid: int,
    title: str,
    source_url: str,
) -> dict[str, object]:
    row = db.execute(
        text(
            """
            SELECT cid, oid AS vid, title, class, sourceurl, rank, mg
            FROM public.create_annotation_video(
                :cid,
                CAST(:title AS varchar),
                CAST(:source_url AS varchar)
            )
            """
        ),
        {
            "cid": cid,
            "title": title,
            "source_url": source_url,
        },
    ).mappings().one()
    db.commit()
    return dict(row)


def set_annotation_video_ground_truth(
    db: Session,
    cid: int,
    oid: int,
    ground_truth: list[int],
) -> dict[str, object]:
    row = db.execute(
        text(
            """
            SELECT public.set_annotation_video_ground_truth(
                :cid,
                :oid,
                CAST(:ground_truth AS jsonb)
            ) AS ground_truth
            """
        ),
        {
            "cid": cid,
            "oid": oid,
            "ground_truth": json.dumps(ground_truth),
        },
    ).mappings().one()
    db.commit()
    return {"vid": oid, "ground_truth": row["ground_truth"]}
