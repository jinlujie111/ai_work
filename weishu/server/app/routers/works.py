from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_token
from ..db import get_db
from ..models import Work, utcnow
from ..schemas import CreateWorkBody, RejectBody, WorkListOut, WorkOut
from ..service import (
    prepare_publish,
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
