import os
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path as ApiPath
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from core.db import get_db
from core.security import get_current_member, has_experiment_access
from models.member import Member
from repositories.co import get_co_by_cid
from repositories.subclasses import (
    get_class_requires_experiment_access,
    get_subclasses_by_pcid,
)
from routers.auth import router as auth_router
from routers.notes import router as notes_router
from routers.subclass import router as subclass_router
from starlette.middleware.sessions import SessionMiddleware

app = FastAPI(
    title="My Backend API",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    root_path="/s115321529",
)
api_router = APIRouter(prefix="/api")

session_secret = os.getenv("SESSION_SECRET_KEY")
if session_secret:
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_secret,
        max_age=600,
        same_site="lax",
        https_only=os.getenv("AUTH_COOKIE_SECURE", "true").lower() != "false",
    )

api_router.include_router(auth_router)
api_router.include_router(notes_router)
api_router.include_router(subclass_router)

# 取得 main.py 的路徑，並往上退三層找到專案根目錄，再指向 webui
# main.py -> app/ -> api/ -> 專案根目錄 -> webui
BASE_DIR = Path(__file__).resolve().parent.parent.parent
webui_dir = BASE_DIR / "webui"


class HtmlCssOnlyStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        is_root = path.strip("/") in {"", "."}
        if not is_root and Path(path).suffix.lower() not in {".html", ".css", ".js"}:
            return PlainTextResponse("Not Found", status_code=404)
        response = await super().get_response(
            "index.html" if is_root else path,
            scope,
        )
        if is_root or Path(path).suffix.lower() == ".js":
            response.headers["Cache-Control"] = "no-store"
        return response


@api_router.get("/health")
def health_check():
    return {"status": "ok"}


@api_router.get("/version")
def version_check():
    return {"version": "0.1.0"}


@api_router.get(
    "/root",
    tags=["subclass"],
)
def read_root_subclasses(
    member: Member = Depends(get_current_member),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Return classes directly below the root class (pcid=0)."""

    rows = get_subclasses_by_pcid(db, 0)
    if has_experiment_access(member.id):
        return rows
    return [
        row for row in rows
        if row["requires_experiment_access"] is not True
    ]


@api_router.get(
    "/root/co/{cid}",
    tags=["root"],
)
def read_root_co_by_cid(
    cid: int = ApiPath(ge=0),
    member: Member = Depends(get_current_member),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Return objects associated with a class through CO."""

    requires_experiment_access = get_class_requires_experiment_access(db, cid)
    if requires_experiment_access is None:
        return []
    if (
        requires_experiment_access is True
        and not has_experiment_access(member.id)
    ):
        raise HTTPException(
            status_code=403,
            detail="This account does not have access to experiment data.",
        )
    return get_co_by_cid(db, cid)


app.include_router(api_router)
app.mount(
    "/",
    HtmlCssOnlyStaticFiles(directory=str(webui_dir), html=True),
    name="webui",
)