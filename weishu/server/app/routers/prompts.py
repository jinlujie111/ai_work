from __future__ import annotations

from fastapi import APIRouter, Depends

from ..auth import require_token
from .. import prompts as prompt_sys
from ..image_gen import compose_card_prompt

router = APIRouter(prefix="/api/prompts", tags=["prompts"], dependencies=[Depends(require_token)])


@router.get("/templates")
def get_templates() -> dict:
    return prompt_sys.default_templates()


@router.post("/preview")
def preview_prompt(body: dict) -> dict:
    return compose_card_prompt(
        characters=str(body.get("characters") or ""),
        scene=str(body.get("scene") or body.get("scene_prompt") or ""),
        action=str(body.get("action") or ""),
        mood=str(body.get("mood") or ""),
        composition=str(body.get("composition") or ""),
    )
