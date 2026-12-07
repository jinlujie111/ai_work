from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class CreateWorkBody(BaseModel):
    inspiration: str = Field(..., min_length=2, max_length=2000)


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
    title: str
    story: str
    characters: str = ""
    topics: list[str] = []
    cards: list[CardOut] = []
    progress_message: str = ""
    error_message: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @classmethod
    def from_orm_work(cls, work: Any) -> WorkOut:
        cards_raw = work.get_cards()
        cards: list[CardOut] = []
        for i, c in enumerate(cards_raw):
            if not isinstance(c, dict):
                continue
            idx = int(c.get("index", i + 1))
            cards.append(
                CardOut(
                    index=idx,
                    caption=str(c.get("caption") or ""),
                    image_prompt=str(c.get("image_prompt") or ""),
                    scene_prompt=str(c.get("scene_prompt") or c.get("image_prompt") or ""),
                    image_url=c.get("image_url"),
                    raw_image_url=f"/media/works/{work.id}/cards/{idx:02d}_raw.png",
                    status=str(c.get("status") or "pending"),
                )
            )
        return cls(
            id=work.id,
            status=work.status,
            inspiration=work.inspiration or "",
            title=work.title or "",
            story=work.story or "",
            characters=getattr(work, "characters", None) or "",
            topics=work.get_topics(),
            cards=cards,
            progress_message=work.progress_message or "",
            error_message=work.error_message or "",
            created_at=work.created_at,
            updated_at=work.updated_at,
        )


class WorkListOut(BaseModel):
    items: list[WorkOut]
