from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


def _engine():
    url = get_settings().resolve_database_url()
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, future=True)


engine = _engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def init_db() -> None:
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    # SQLite 轻量迁移：补缺列
    url = get_settings().resolve_database_url()
    if url.startswith("sqlite"):
        with engine.begin() as conn:
            cols = conn.execute(text("PRAGMA table_info(works)")).fetchall()
            names = {c[1] for c in cols}
            if "characters" not in names:
                conn.execute(text("ALTER TABLE works ADD COLUMN characters TEXT DEFAULT ''"))
            if "hook" not in names:
                conn.execute(text("ALTER TABLE works ADD COLUMN hook VARCHAR(300) DEFAULT ''"))
            if "source" not in names:
                conn.execute(
                    text(
                        "ALTER TABLE works ADD COLUMN source VARCHAR(16) "
                        "DEFAULT 'inspiration'"
                    )
                )


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
