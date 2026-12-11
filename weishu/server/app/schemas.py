from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .media_sign import signed_card_url
from .publish_pack import cards_dir


class CreateWorkBody(BaseModel):
    mode: str = "inspiration"  # inspiration | random | manual
    inspiration: str = Field(default="", max_length=2000)
    title: str = Field(default="", max_length=80)
    story: str = Field(default="", max_length=8000)
    topics: list[str] = Field(default_factory=list, max_length=8)


class UpdateStoryBody(BaseModel):
    title: str = Field(default="", max_length=80)
    story: str = Field(default="", max_length=8000)
    topics: list[str] = Field(default_factory=list, max_length=8)


class RejectBody(BaseModel):
    reason: str = ""


class CardOut(BaseModel):
    index: int
    caption: str = ""
    image_prompt: str = ""
    scene_prompt: str = ""
    image_url: str | None = None
    raw_image_url: str | None = None
    status: str = "pending"


class UpdateCardPromptBody(BaseModel):
    scene_prompt: str | None = None
    image_prompt: str | None = None
    action: str | None = None
    mood: str | None = None
    composition: str | None = None
    final_prompt: str | None = None
    caption: str | None = None


class WorkOut(BaseModel):
    id: int
    status: str
    inspiration: str
    source: str = "inspiration"
    title: str
    story: str
    hook: str = ""
    characters: str = ""
    topics: list[str] = []
    cards: list[CardOut] = []
    lookbook_url: str | None = None
    progress_message: str = ""
    error_message: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_orm_work(cls, work: Any) -> WorkOut:
        cards_raw = work.get_cards()
        cdir = cards_dir(work.id)
        cards: list[CardOut] = []
        for i, c in enumerate(cards_raw):
            if not isinstance(c, dict):
                continue
            idx = int(c.get("index", i + 1))
            composed = cdir / f"{idx:02d}.jpg"
            raw = cdir / f"{idx:02d}_raw.png"
            status = str(c.get("status") or "pending")
            # 磁盘可补 URL，但绝不能把 failed 抬成 ready（避免重画失败仍显示成功）
            image_url = None
            if composed.exists():
                image_url = signed_card_url(work.id, f"{idx:02d}.jpg")
                if status in {"pending", "text_ready"}:
                    status = "ready"
            elif c.get("image_url"):
                # DB 有相对路径时也签发（文件可能刚写入、exists 竞态）
                image_url = signed_card_url(work.id, f"{idx:02d}.jpg")
            raw_image_url = (
                signed_card_url(work.id, f"{idx:02d}_raw.png") if raw.exists() else None
            )
            cards.append(
                CardOut(
                    index=idx,
                    caption=str(c.get("caption") or ""),
                    image_prompt=str(c.get("image_prompt") or ""),
                    scene_prompt=str(c.get("scene_prompt") or c.get("image_prompt") or ""),
                    image_url=image_url,
                    raw_image_url=raw_image_url,
                    status=status,
                )
            )
        lookbook = cdir / "lookbook_raw.png"
        lookbook_url = (
            signed_card_url(work.id, "lookbook_raw.png") if lookbook.exists() else None
        )
        return cls(
            id=work.id,
            status=work.status,
            inspiration=work.inspiration or "",
            source=getattr(work, "source", None) or "inspiration",
            title=work.title or "",
            story=work.story or "",
            hook=getattr(work, "hook", None) or "",
            characters=getattr(work, "characters", None) or "",
            topics=work.get_topics(),
            cards=cards,
            lookbook_url=lookbook_url,
            progress_message=work.progress_message or "",
            error_message=work.error_message or "",
            created_at=work.created_at,
            updated_at=work.updated_at,
        )


class WorkListItem(BaseModel):
    id: int
    status: str
    title: str = ""
    inspiration: str = ""


class WorkListOut(BaseModel):
    items: list[WorkListItem]
