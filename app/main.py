import os
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path as ApiPath
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from core.db import get_db
from core.config import experiment_object_ids_enabled
from core.security import (
    get_current_member,
    get_experiment_member,
    has_experiment_access,
)
from models.member import Member
from repositories.co import (
    create_annotation_video,
    get_co_by_cid,
    is_annotation_playlist,
    set_annotation_video_ground_truth,
)
from repositories.subclasses import (
    get_class_requires_experiment_access,
    get_subclasses_by_pcid,
)
from routers.auth import router as auth_router
from routers.experiments import router as experiments_router
from routers.notes import router as notes_router
from routers.outlines import router as outlines_router
from routers.outlines import viewer_router as viewer_outlines_router
from routers.subclass import router as subclass_router
from schemas.videos import (
    AnnotationVideoCreate,
    AnnotationVideoGroundTruthResponse,
    AnnotationVideoGroundTruthUpdate,
    AnnotationVideoResponse,
)
from services.youtube import (
    YouTubeMetadataError,
    YouTubeVideoUnavailableError,
    fetch_youtube_title,
    normalize_youtube_url,
)
from starlette.middleware.sessions import SessionMiddleware

app = FastAPI(
    title="My Backend API",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    root_path="/s115321529",
    openapi_tags=[
        {
            "name": "experiments",
            "description": "Experiment configuration and GPU runs.",
        },
        {
            "name": "outlines",
            "description": "Video transcripts, outline generation, and history.",
        }
    ],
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
api_router.include_router(experiments_router)
api_router.include_router(notes_router)
api_router.include_router(outlines_router)
api_router.include_router(viewer_outlines_router)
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


class Item(BaseModel):
    name: str
    price: float


@api_router.get("/health")
def health_check():
    return {"status": "ok"}


@api_router.get("/version")
def version_check():
    return {"version": "0.1.0"}


@api_router.post("/items", response_model=Item)
def create_item(item: Item) -> Item:
    return item


@api_router.get(
    "/root",
    tags=["subclass"],
)
def read_root_subclasses(
    member: Member = Depends(get_current_member),
    db: Session = Depends(get_db),
) -> list[dict[str, object]]:
    """Return classes directly below the root class (pcid=0)."""

    can_access_experiments = has_experiment_access(member.id)
    rows = get_subclasses_by_pcid(
        db, 0, include_restricted=can_access_experiments
    )
    if experiment_object_ids_enabled():
        rows = [{**row, "experiment_object_ids": True} for row in rows]
    if can_access_experiments:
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


@api_router.post(
    "/root/co/{cid}",
    tags=["root"],
    response_model=AnnotationVideoResponse,
    status_code=201,
    dependencies=[Depends(get_experiment_member)],
)
def create_root_co_video(
    video: AnnotationVideoCreate,
    cid: int = ApiPath(ge=0),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Create a YouTube video object and associate it with an annotation playlist."""

    if not is_annotation_playlist(db, cid):
        raise HTTPException(status_code=404, detail="Playlist not found.")

    try:
        video_id, canonical_url = normalize_youtube_url(video.source_url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        title = fetch_youtube_title(video_id)
    except YouTubeVideoUnavailableError as exc:
        raise HTTPException(
            status_code=422,
            detail="無法取得影片標題；請確認影片公開且網址有效。",
        ) from exc
    except YouTubeMetadataError as exc:
        raise HTTPException(
            status_code=502,
            detail="目前無法向 YouTube 取得影片標題，請稍後再試。",
        ) from exc

    try:
        return create_annotation_video(db, cid, title, canonical_url)
    except IntegrityError as exc:
        db.rollback()
        diagnostics = getattr(exc.orig, "diag", None)
        if (
            getattr(diagnostics, "constraint_name", None)
            != "uq_annotation_playlist_video"
        ):
            raise
        raise HTTPException(
            status_code=409,
            detail="此影片已存在於所選 Playlist。",
        ) from exc


@api_router.put(
    "/root/co/{cid}/{vid}/ground-truth",
    tags=["root"],
    response_model=AnnotationVideoGroundTruthResponse,
    dependencies=[Depends(get_experiment_member)],
)
def update_root_co_video_ground_truth(
    update: AnnotationVideoGroundTruthUpdate,
    cid: int = ApiPath(ge=0),
    vid: int = ApiPath(gt=0),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    """Replace the shared Ground Truth seconds for a playlist video object."""

    if not is_annotation_playlist(db, cid):
        raise HTTPException(status_code=404, detail="Playlist not found.")

    try:
        return set_annotation_video_ground_truth(
            db,
            cid,
            vid,
            update.ground_truth,
        )
    except DBAPIError as exc:
        db.rollback()
        original_error = exc.orig
        sqlstate = (
            getattr(original_error, "sqlstate", None)
            or getattr(original_error, "pgcode", None)
        )
        diagnostics = getattr(original_error, "diag", None)
        constraint_name = getattr(diagnostics, "constraint_name", None)

        if sqlstate == "P0002":
            raise HTTPException(
                status_code=404,
                detail="Video not found in this Playlist.",
            ) from exc
        if sqlstate == "22023":
            raise HTTPException(
                status_code=422,
                detail="Ground Truth seconds are invalid.",
            ) from exc
        if constraint_name == "uq_object_ground_truth_second":
            raise HTTPException(
                status_code=409,
                detail="Ground Truth seconds must be unique.",
            ) from exc
        raise


app.include_router(api_router)
app.mount(
    "/",
    HtmlCssOnlyStaticFiles(directory=str(webui_dir), html=True),
    name="webui",
)