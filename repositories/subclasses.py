from sqlalchemy import text
from sqlalchemy.orm import Session


def get_subclasses_by_pcid(db: Session, pcid: int) -> list[dict[str, object]]:
    statement = text(
        """
        SELECT pcid, parent_name, cid, child_name
        FROM public.vd_subclass
        WHERE pcid = :pcid
        ORDER BY cid
        """
    )
    rows = db.execute(statement, {"pcid": pcid}).mappings()
    return [dict(row) for row in rows]
