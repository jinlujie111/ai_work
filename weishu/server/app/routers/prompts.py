from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..auth import require_token
from .. import prompts as prompt_sys
from ..image_gen import compose_card_prompt
from ..prompt_store import CATALOG, is_custom, reset, resolve, save
from ..story import (
    CAPTION_END_REWRITE_SYSTEM,
    CAPTION_OPEN_REWRITE_SYSTEM,
    SCENE_ENRICH_SYSTEM,
    SPLIT_SYSTEM,
    SPLIT_USER_RULES,
    STORY_SYSTEM,
    TITLE_REWRITE_SYSTEM,
)

router = APIRouter(prefix="/api/prompts", tags=["prompts"], dependencies=[Depends(require_token)])


def _defaults() -> dict[str, str]:
    return {
        "story_system": STORY_SYSTEM,
        "title_rewrite": TITLE_REWRITE_SYSTEM,
        "split_system": SPLIT_SYSTEM,
        "split_user_rules": SPLIT_USER_RULES,
        "caption_open": CAPTION_OPEN_REWRITE_SYSTEM,
        "caption_end": CAPTION_END_REWRITE_SYSTEM,
        "scene_enrich": SCENE_ENRICH_SYSTEM,
        "image_style": prompt_sys.BASE_STYLE_PROMPT,
        "image_shot": prompt_sys.SHOT_FOLLOW_PROMPT,
        "image_shot_still": prompt_sys.STILL_SHOT_PROMPT,
        "image_cast": prompt_sys.CAST_CONTROL_PROMPT,
        "image_composition": prompt_sys.COMPOSITION_DEFAULT,
        "image_negative": prompt_sys.NEGATIVE_PROMPT,
        "lookbook": prompt_sys.LOOKBOOK_TEMPLATE,
    }


def _known(key: str) -> str:
    defaults = _defaults()
    if key not in defaults:
        raise HTTPException(404, "没有这条提示词")
    return defaults[key]


class PromptBody(BaseModel):
    text: str = Field(default="", max_length=20000)


@router.get("/templates")
def get_templates() -> dict:
    return prompt_sys.default_templates()


@router.get("/catalog")
def catalog() -> dict:
    defaults = _defaults()
    items = []
    for row in CATALOG:
        key = row["id"]
        default = defaults[key]
        items.append(
            {
                **row,
                "text": resolve(key, default),
                "default_text": default,
                "customized": is_custom(key),
            }
        )
    return {"items": items}


@router.put("/{key}")
def update_prompt(key: str, body: PromptBody) -> dict:
    default = _known(key)
    save(key, body.text)
    return {
        "id": key,
        "text": resolve(key, default),
        "customized": is_custom(key),
    }


@router.post("/{key}/reset")
def reset_prompt(key: str) -> dict:
    default = _known(key)
    reset(key)
    return {"id": key, "text": default, "customized": False}


@router.post("/preview")
def preview_prompt(body: dict) -> dict:
    return compose_card_prompt(
        characters=str(body.get("characters") or ""),
        scene=str(body.get("scene") or body.get("scene_prompt") or ""),
        action=str(body.get("action") or ""),
        mood=str(body.get("mood") or ""),
        composition=str(body.get("composition") or ""),
    )
