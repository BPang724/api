"""Database queries for class-object relationships."""

from sqlalchemy import text
from sqlalchemy.orm import Session


def get_co_by_cid(db: Session, cid: int) -> list[dict[str, object]]:
    class_row = db.execute(
        text("SELECT des FROM public.eer_subclass WHERE cid = :cid"),
        {"cid": cid},
    ).mappings().first()
    if class_row is None:
        return []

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
