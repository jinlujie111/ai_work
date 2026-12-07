from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_token
from ..db import get_db
from ..models import Work, utcnow
from .. import prompts as prompt_sys
from ..image_gen import compose_card_prompt
from ..schemas import CreateWorkBody, RejectBody, UpdateCardPromptBody, WorkListOut, WorkOut
from ..service import (
    prepare_publish,
    recompose_captions,
    run_generate_cards,
    run_generate_story,
    run_regen_card,
)

router = APIRouter(prefix="/api/works", tags=["works"], dependencies=[Depends(require_token)])


def _get_work(db: Session, work_id: int) -> Work:
    work = db.get(Work, work_id)
    if not work:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作品不存在")
    return work


@router.get("", response_model=WorkListOut)
def list_works(db: Session = Depends(get_db), limit: int = 30) -> WorkListOut:
    rows = db.scalars(select(Work).order_by(Work.id.desc()).limit(min(limit, 100))).all()
    return WorkListOut(items=[WorkOut.from_orm_work(w) for w in rows])


@router.post("", response_model=WorkOut)
async def create_work(
    body: CreateWorkBody,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    work = Work(
        status="draft",
        inspiration=body.inspiration.strip(),
        progress_message="已提交，准备生成故事…",
    )
    db.add(work)
    db.commit()
    db.refresh(work)
    bg.add_task(run_generate_story, work.id)
    return WorkOut.from_orm_work(work)


@router.get("/{work_id}", response_model=WorkOut)
def get_work(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    return WorkOut.from_orm_work(_get_work(db, work_id))


@router.post("/{work_id}/story/regen", response_model=WorkOut)
async def regen_story(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候")
    work.status = "draft"
    work.progress_message = "重新生成故事…"
    work.error_message = ""
    work.updated_at = utcnow()
    db.commit()
    bg.add_task(run_generate_story, work.id)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/story/approve", response_model=WorkOut)
async def approve_story(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
    with_images: bool = True,
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候再审")
    if work.status not in {"story_ready", "story_failed", "cards_failed", "cards_ready"}:
        raise HTTPException(400, f"当前状态不可审故事: {work.status}")
    if not work.story.strip():
        raise HTTPException(400, "故事为空")
    work.status = "story_approved"
    work.progress_message = "故事已通过，开始分镜…"
    work.error_message = ""
    work.updated_at = utcnow()
    db.commit()
    bg.add_task(run_generate_cards, work.id, with_images=with_images)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/story/reject", response_model=WorkOut)
async def reject_story(
    work_id: int,
    body: RejectBody,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    work = _get_work(db, work_id)
    work.status = "draft"
    work.progress_message = "已打回，重新生成…"
    work.error_message = body.reason or ""
    work.updated_at = utcnow()
    db.commit()
    bg.add_task(run_generate_story, work.id)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cards/generate", response_model=WorkOut)
async def generate_cards(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
    with_images: bool = True,
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中")
    if not work.story.strip():
        raise HTTPException(400, "请先有故事")
    work.status = "story_approved"
    work.progress_message = "重新分镜出图…"
    work.error_message = ""
    db.commit()
    bg.add_task(run_generate_cards, work.id, with_images=with_images)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.get("/{work_id}/cards/{index}/prompt")
def get_card_prompt(work_id: int, index: int, db: Session = Depends(get_db)) -> dict:
    work = _get_work(db, work_id)
    card = next((c for c in work.get_cards() if int(c.get("index") or 0) == index), None)
    if not card:
        raise HTTPException(404, "卡片不存在")
    scene = str(card.get("scene_prompt") or card.get("image_prompt") or "")
    packed = compose_card_prompt(
        characters=work.characters or "",
        scene=scene,
        action=str(card.get("action") or ""),
        mood=str(card.get("mood") or ""),
        composition=str(card.get("composition") or ""),
    )
    if str(card.get("final_prompt") or "").strip():
        packed["final_prompt"] = str(card.get("final_prompt")).strip()
        packed["final_prompt_overridden"] = True
    else:
        packed["final_prompt_overridden"] = False
    packed["index"] = index
    packed["caption"] = str(card.get("caption") or "")
    return packed


@router.put("/{work_id}/cards/{index}/prompt", response_model=WorkOut)
def update_card_prompt(
    work_id: int,
    index: int,
    body: UpdateCardPromptBody,
    db: Session = Depends(get_db),
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status == "cards_generating":
        raise HTTPException(400, "整组出图中，请稍候再改提示词")
    cards = work.get_cards()
    found = False
    for c in cards:
        if int(c.get("index") or 0) != index:
            continue
        found = True
        if body.scene_prompt is not None:
            c["scene_prompt"] = body.scene_prompt.strip()
        if body.image_prompt is not None:
            c["image_prompt"] = body.image_prompt.strip()
            if body.scene_prompt is None:
                c["scene_prompt"] = body.image_prompt.strip()
        if body.action is not None:
            c["action"] = body.action.strip()
        if body.mood is not None:
            c["mood"] = body.mood.strip()
        if body.composition is not None:
            c["composition"] = body.composition.strip()
        if body.final_prompt is not None:
            c["final_prompt"] = body.final_prompt.strip()
        if body.caption is not None:
            c["caption"] = body.caption.strip()
        break
    if not found:
        raise HTTPException(404, "卡片不存在")
    work.set_cards(cards)
    work.updated_at = utcnow()
    db.commit()
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cards/{index}/regen", response_model=WorkOut)
async def regen_card(
    work_id: int,
    index: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status == "cards_generating":
        raise HTTPException(400, "整组出图中，请稍候")
    cards = work.get_cards()
    if not any(int(c.get("index") or 0) == index for c in cards):
        raise HTTPException(404, "卡片不存在")
    bg.add_task(run_regen_card, work.id, index)
    work.progress_message = f"排队重画第 {index} 张…"
    db.commit()
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cards/recompose", response_model=WorkOut)
def recompose_cards(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    """仅重压旁白到图片上（不重跑生图）。用于字体缺失修复后批量补字。"""
    work = _get_work(db, work_id)
    if work.status == "cards_generating":
        raise HTTPException(400, "整组出图中，请稍候")
    try:
        work = recompose_captions(db, work)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cards/approve", response_model=WorkOut)
def approve_cards(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status not in {"cards_ready", "publish_ready"}:
        raise HTTPException(400, f"当前状态不可审图文: {work.status}")
    cards = work.get_cards()
    if not cards:
        raise HTTPException(400, "没有卡片")
    prepare_publish(db, work)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/done", response_model=WorkOut)
def mark_done(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    work = _get_work(db, work_id)
    work.status = "done"
    work.progress_message = "已标记完成"
    work.updated_at = utcnow()
    db.commit()
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.get("/{work_id}/publish.zip")
def download_publish_zip(work_id: int, db: Session = Depends(get_db)) -> FileResponse:
    work = _get_work(db, work_id)
    if work.status not in {"publish_ready", "done", "cards_ready"}:
        # cards_ready 允许先打一次包
        pass
    zip_path = prepare_publish(db, work)
    if not zip_path.exists():
        raise HTTPException(500, "发布包生成失败")
    return FileResponse(
        path=zip_path,
        filename=f"weishu_{work_id}_{work.title[:20] or 'pack'}.zip",
        media_type="application/zip",
    )
