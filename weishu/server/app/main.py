from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import WORKS_DIR, get_settings
from .db import init_db
from .routers import auth, prompts, works

logger = logging.getLogger("weishu")

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


def _configure_logging() -> None:
    if logging.getLogger().handlers:
        return
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _configure_logging()
    settings = get_settings()
    settings.validate_startup()
    init_db()
    try:
        from .db import SessionLocal
        from .job_control import recover_stale_generating

        db = SessionLocal()
        try:
            n = recover_stale_generating(db)
            if n:
                logger.warning("recovered %s stale generating works", n)
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        logger.exception("stale generating recovery failed")
    logger.info("weishu startup ok port=%s env=%s", settings.app_port, settings.app_env)
    yield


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
app.mount("/media/works", StaticFiles(directory=str(WORKS_DIR)), name="media_works")


@app.get("/api/health")
@app.get("/health")
def health():
    settings = get_settings()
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
        "image_sequential": settings.supports_sequential_images()
        and (settings.image_mode or "").strip().lower() != "single",
    }


if WEB_DIR.is_dir():
    # 工作台直接挂在站点根，对外即 https://instockdetail.com/ai_work/weishu/
    # 不要 /ops 路径；/ 必须最后 mount，以免吃掉 /api、/health
    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="web_static")
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
