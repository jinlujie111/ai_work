from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import require_token
from .config import WORKS_DIR, get_settings
from .db import init_db
from .media_sign import verify_card_signature
from .routers import auth, prompts, works
from .sessions import is_session_valid

logger = logging.getLogger("weishu")

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


def _configure_logging() -> None:
    if logging.getLogger().handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


def _run_stale_recovery() -> None:
    from .db import SessionLocal
    from .job_control import recover_stale_generating

    db = SessionLocal()
    try:
        n = recover_stale_generating(db)
        if n:
            logger.warning("recovered %s stale generating works", n)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _configure_logging()
    settings = get_settings()
    settings.validate_startup()
    init_db()
    try:
        _run_stale_recovery()
    except Exception:  # noqa: BLE001
        logger.exception("stale generating recovery failed")

    stop_event = asyncio.Event()

    async def _stale_loop() -> None:
        # 进程不重启时也能回收卡住的 generating
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=300)
                break
            except asyncio.TimeoutError:
                try:
                    await asyncio.to_thread(_run_stale_recovery)
                except Exception:  # noqa: BLE001
                    logger.exception("periodic stale recovery failed")

    sweep_task = asyncio.create_task(_stale_loop(), name="weishu-stale-sweep")
    logger.info("weishu startup ok port=%s env=%s", settings.app_port, settings.app_env)
    try:
        yield
    finally:
        stop_event.set()
        sweep_task.cancel()
        try:
            await sweep_task
        except asyncio.CancelledError:
            pass


settings = get_settings()
origins = settings.cors_origin_list()
allow_credentials = origins != ["*"]

app = FastAPI(title="微述 API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=allow_credentials,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(works.router)
app.include_router(prompts.router)

WORKS_DIR.mkdir(parents=True, exist_ok=True)

_MEDIA_CARD_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _bearer_ok(request: Request) -> bool:
    import secrets

    auth = (request.headers.get("authorization") or "").strip()
    if not auth.lower().startswith("bearer "):
        return False
    got = auth[7:].strip()
    if not got:
        return False
    if is_session_valid(got):
        return True
    master = (get_settings().weishu_token or "").strip()
    if not master:
        return False
    a, b = got.encode("utf-8"), master.encode("utf-8")
    if len(a) != len(b):
        return False
    return secrets.compare_digest(a, b)


@app.get("/media/works/{work_id}/cards/{filename}")
def media_work_card(
    work_id: int,
    filename: str,
    request: Request,
    exp: int | None = Query(default=None),
    sig: str | None = Query(default=None),
    thumb: int | None = Query(default=None),
):
    """仅暴露成片图片；需签名 URL（给 <img>）或 Bearer（脚本下载）。"""
    safe_name = Path(filename).name
    if safe_name != filename or ".." in filename:
        raise HTTPException(404, "not found")
    suffix = Path(safe_name).suffix.lower()
    if suffix not in _MEDIA_CARD_EXT:
        raise HTTPException(404, "not found")

    if not verify_card_signature(work_id, safe_name, exp=exp, sig=sig) and not _bearer_ok(
        request
    ):
        raise HTTPException(401, "未授权访问成片")

    path = (WORKS_DIR / str(work_id) / "cards" / safe_name).resolve()
    root = (WORKS_DIR / str(work_id) / "cards").resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise HTTPException(404, "not found") from exc
    if not path.is_file():
        raise HTTPException(404, "not found")
    media = "image/jpeg" if suffix in {".jpg", ".jpeg"} else f"image/{suffix.lstrip('.')}"
    serve = path
    if thumb:
        from .compose import ensure_jpeg_thumb

        serve = ensure_jpeg_thumb(path)
        media = "image/jpeg"
    return FileResponse(
        serve,
        media_type=media,
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.get("/api/health")
@app.get("/health")
def health():
    """公网探针：不泄露模型/密钥配置。"""
    settings = get_settings()
    return {
        "ok": True,
        "service": "weishu",
        "app_env": settings.app_env,
    }


@app.get("/api/health/detail")
def health_detail(_token: str = Depends(require_token)):
    """需登录：返回生图配置细节，供运维排查。"""
    from . import image_gen

    settings = get_settings()
    mode = settings.resolve_image_mode()
    use_seq = (
        image_gen.uses_wan27()
        and mode != "single"
        and bool(settings.image_api_key())
        and settings.supports_sequential_images()
    )
    return {
        "ok": True,
        "service": "weishu",
        "app_env": settings.app_env,
        "image_provider": settings.image_provider_name(),
        "image_model": settings.resolve_wanx_model(),
        "image_quality": settings.resolve_mao88888_quality()
        if settings.uses_mao88888()
        else "",
        "image_key_configured": bool(settings.image_api_key()),
        "image_sequential": use_seq,
        "media_sign_hours": float(getattr(settings, "weishu_media_sign_hours", 24) or 24),
        "session_hours": float(getattr(settings, "weishu_session_hours", 168) or 168),
    }


if WEB_DIR.is_dir():
    # 工作台直接挂在站点根，对外即 https://instockdetail.com/ai_work/weishu/
    # 不要 /ops 路径；/ 必须最后 mount，以免吃掉 /api、/health
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="web_static")
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
