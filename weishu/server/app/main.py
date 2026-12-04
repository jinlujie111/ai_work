from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import WORKS_DIR, get_settings
from .db import init_db
from .routers import prompts, works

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

app.include_router(works.router)
app.include_router(prompts.router)

WORKS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media/works", StaticFiles(directory=str(WORKS_DIR)), name="media_works")


@app.get("/api/health")
@app.get("/health")
def health():
    settings = get_settings()
    return {"ok": True, "service": "weishu", "app_env": settings.app_env}


if WEB_DIR.is_dir():
    @app.get("/")
    def index_page():
        return FileResponse(WEB_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="web_static")
