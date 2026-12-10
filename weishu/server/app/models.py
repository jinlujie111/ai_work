from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

# draft → story_generating → story_ready → story_approved
# → lookbook_generating → lookbook_ready → cards_generating
# → cards_ready → cards_approved → publish_ready → done
# 任一步失败：*_failed；打回：回到上一可编辑态


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Work(Base):
    __tablename__ = "works"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    inspiration: Mapped[str] = mapped_column(Text, default="")
    # inspiration | random | manual
    source: Mapped[str] = mapped_column(String(16), default="inspiration")
    title: Mapped[str] = mapped_column(String(200), default="")
    story: Mapped[str] = mapped_column(Text, default="")
    # 编辑用共鸣钩子（不进发布正文）；故事验收强制非空
    hook: Mapped[str] = mapped_column(String(300), default="")
    topics_json: Mapped[str] = mapped_column(Text, default="[]")
    cards_json: Mapped[str] = mapped_column(Text, default="[]")
    # 整组人物定妆描述，出图时每张/每批复用
    characters: Mapped[str] = mapped_column(Text, default="")
    progress_message: Mapped[str] = mapped_column(String(300), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    def get_topics(self) -> list[str]:
        try:
            data = json.loads(self.topics_json or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    def set_topics(self, topics: list[str]) -> None:
        self.topics_json = json.dumps(topics, ensure_ascii=False)

    def get_cards(self) -> list[dict]:
        try:
            data = json.loads(self.cards_json or "[]")
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []

    def set_cards(self, cards: list[dict]) -> None:
        self.cards_json = json.dumps(cards, ensure_ascii=False)
