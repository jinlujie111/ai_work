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
from ..schemas import (
    CreateWorkBody,
    RejectBody,
    UpdateCardPromptBody,
    UpdateStoryBody,
    WorkListItem,
    WorkListOut,
    WorkOut,
)
from ..story import FREEFORM_INSPIRATION, normalize_manual_story
from ..cards_util import count_failed, count_ready
from ..job_control import claim_work_status, clear_cancel, maybe_recover_stale, request_cancel
from ..service import (
    lookbook_raw_path,
    prepare_publish,
    recompose_captions,
    run_generate_cards,
    run_generate_story,
    run_regen_card,
    run_regen_lookbook,
    run_render_card_images,
)

router = APIRouter(prefix="/api/works", tags=["works"], dependencies=[Depends(require_token)])


def _get_work(db: Session, work_id: int) -> Work:
    work = db.get(Work, work_id)
    if not work:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "作品不存在")
    return work


@router.get("", response_model=WorkListOut)
def list_works(db: Session = Depends(get_db), limit: int = 30) -> WorkListOut:
    maybe_recover_stale(db)
    rows = db.execute(
        select(Work.id, Work.status, Work.title, Work.inspiration)
        .order_by(Work.id.desc())
        .limit(min(limit, 100))
    ).all()
    return WorkListOut(
        items=[
            WorkListItem(
                id=row.id,
                status=row.status,
                title=row.title or "",
                inspiration=(row.inspiration or "")[:80],
            )
            for row in rows
        ]
    )


def _apply_manual_story(work: Work, title: str, story: str, topics: list[str] | None) -> None:
    try:
        packed = normalize_manual_story(title, story, topics)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    changed = (work.story or "").strip() != packed["story"] or (work.title or "").strip() != packed["title"]
    work.title = packed["title"]
    work.story = packed["story"]
    work.set_topics(packed["topics"])
    if (work.source or "") == "manual":
        work.inspiration = packed["story"][:200]
    if changed or not (work.hook or "").strip():
        work.hook = (
            packed["hook"]
            if (work.source or "") == "manual"
            else "已手工修改，请按正文审核"
        )
    work.error_message = ""
    work.progress_message = "故事已录入，请审核"
    work.status = "story_ready"


@router.post("", response_model=WorkOut)
async def create_work(
    body: CreateWorkBody,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    mode = (body.mode or "inspiration").strip()
    if mode == "manual":
        work = Work(status="draft", source="manual", inspiration="手工录入")
        _apply_manual_story(work, body.title, body.story, body.topics)
        db.add(work)
        db.commit()
        db.refresh(work)
        return WorkOut.from_orm_work(work)

    if mode == "random":
        # 不写死灵感列表：直接让模型按 STORY_SYSTEM 成稿
        inspiration = FREEFORM_INSPIRATION
        source = "random"
        progress = "正在由模型直接写故事…"
    elif mode == "inspiration":
        inspiration = body.inspiration.strip()
        if len(inspiration) < 2:
            raise HTTPException(400, "请先写一句灵感")
        source = "inspiration"
        progress = "已提交，正在生成故事…"
    else:
        raise HTTPException(400, "不支持的创建方式")

    work = Work(
        status="story_generating",
        source=source,
        inspiration=inspiration,
        progress_message=progress,
    )
    db.add(work)
    db.commit()
    db.refresh(work)
    clear_cancel(work.id)
    bg.add_task(run_generate_story, work.id)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/story", response_model=WorkOut)
def update_story(
    work_id: int,
    body: UpdateStoryBody,
    db: Session = Depends(get_db),
) -> WorkOut:
    """审故事前把手稿或生成稿改成自己写的正文。"""
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候")
    if work.status not in {"story_ready", "story_failed"}:
        raise HTTPException(400, "当前状态不可改故事")
    topics = body.topics if body.topics else work.get_topics()
    _apply_manual_story(work, body.title, body.story, topics)
    work.updated_at = utcnow()
    db.commit()
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.get("/{work_id}", response_model=WorkOut)
def get_work(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    maybe_recover_stale(db)
    return WorkOut.from_orm_work(_get_work(db, work_id))


@router.post("/{work_id}/story/regen", response_model=WorkOut)
async def regen_story(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候")
    from_status = work.status
    if not claim_work_status(
        db,
        work.id,
        from_status=from_status,
        to_status="story_generating",
        progress="重新生成故事…",
    ):
        raise HTTPException(409, "状态已变化，请刷新后重试")
    clear_cancel(work.id)
    bg.add_task(run_generate_story, work.id)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/story/approve", response_model=WorkOut)
async def approve_story(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
    with_images: bool = True,
    force: bool = False,
) -> WorkOut:
    """通过故事 → 拆分镜并生成定妆图（lookbook_ready），不出分镜成片。"""
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候再审")
    if work.status not in {
        "story_ready",
        "story_failed",
        "lookbook_ready",
        "lookbook_failed",
        "cards_failed",
        "cards_ready",
        "publish_ready",
    }:
        raise HTTPException(400, f"当前状态不可审故事: {work.status}")
    if not work.story.strip():
        raise HTTPException(400, "故事为空")
    existing = work.get_cards()
    if existing and not force:
        raise HTTPException(
            409,
            "已有分镜/定妆/出图结果。再次通过将整组重分镜并覆盖；请确认后带 force=1 重试",
        )
    from_status = work.status
    next_status = "lookbook_generating" if with_images else "cards_generating"
    if not claim_work_status(
        db,
        work.id,
        from_status=from_status,
        to_status=next_status,
        progress="故事已通过，正在拆分镜并生成定妆…" if with_images else "故事已通过，正在拆分镜…",
    ):
        raise HTTPException(409, "状态已变化，请刷新后重试")
    clear_cancel(work.id)
    bg.add_task(run_generate_cards, work.id, with_images=with_images)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/lookbook/approve", response_model=WorkOut)
async def approve_lookbook(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    """确认定妆图 → 按定妆 + 滑动窗口参考出全部分镜。"""
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候")
    if work.status not in {"lookbook_ready", "lookbook_failed", "cards_ready", "cards_failed"}:
        raise HTTPException(400, f"当前状态不可确认定妆: {work.status}")
    if not lookbook_raw_path(work.id).exists():
        raise HTTPException(400, "定妆图不存在，请先重画定妆")
    if not work.get_cards():
        raise HTTPException(400, "没有分镜，请先通过故事")
    from_status = work.status
    if not claim_work_status(
        db,
        work.id,
        from_status=from_status,
        to_status="cards_generating",
        progress="定妆已确认，开始分镜出图…",
    ):
        raise HTTPException(409, "状态已变化，请刷新后重试")
    clear_cancel(work.id)
    bg.add_task(run_render_card_images, work.id)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/lookbook/regen", response_model=WorkOut)
async def regen_lookbook(
    work_id: int,
    bg: BackgroundTasks,
    db: Session = Depends(get_db),
) -> WorkOut:
    """仅重画定妆图。"""
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请稍候")
    if work.status not in {
        "lookbook_ready",
        "lookbook_failed",
        "cards_ready",
        "cards_failed",
        "publish_ready",
    }:
        raise HTTPException(400, f"当前状态不可重画定妆: {work.status}")
    if not (work.characters or "").strip():
        raise HTTPException(
            400,
            "还没有人物定妆描述：上次停在拆分镜，定妆图还没生成。请重新拆分镜，或打回故事。",
        )
    from_status = work.status
    if not claim_work_status(
        db,
        work.id,
        from_status=from_status,
        to_status="lookbook_generating",
        progress="正在重画定妆图…",
    ):
        raise HTTPException(409, "状态已变化，请刷新后重试")
    clear_cancel(work.id)
    bg.add_task(run_regen_lookbook, work.id)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cancel", response_model=WorkOut)
def cancel_work(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    """请求取消进行中的后台任务（不保证已发出的上游 API 不计费）。"""
    work = _get_work(db, work_id)
    if work.status not in {
        "story_generating",
        "lookbook_generating",
        "cards_generating",
        "draft",
        "story_approved",
    }:
        raise HTTPException(400, f"当前状态无需取消: {work.status}")
    request_cancel(work.id)
    work.progress_message = "正在取消…（服务端将在下一检查点停止）"
    work.updated_at = utcnow()
    db.commit()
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
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中，请先取消或稍候再打回")
    if work.status not in {
        "story_ready",
        "story_failed",
        "lookbook_ready",
        "lookbook_failed",
        "cards_ready",
        "cards_failed",
        "publish_ready",
    }:
        raise HTTPException(400, f"当前状态不可打回: {work.status}")
    from_status = work.status
    if not claim_work_status(
        db,
        work.id,
        from_status=from_status,
        to_status="story_generating",
        progress="已打回，重新生成…",
        error=body.reason or "",
    ):
        raise HTTPException(409, "状态已变化，请刷新后重试")
    clear_cancel(work.id)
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
    """整组重来：重新拆分镜并生成定妆（需再次确认定妆后才出分镜）。"""
    work = _get_work(db, work_id)
    if work.status in {"story_generating", "lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "正在生成中")
    if not work.story.strip():
        raise HTTPException(400, "请先有故事")
    from_status = work.status
    next_status = "lookbook_generating" if with_images else "cards_generating"
    if not claim_work_status(
        db,
        work.id,
        from_status=from_status,
        to_status=next_status,
        progress="重新拆分镜并生成定妆…" if with_images else "重新拆分镜…",
    ):
        raise HTTPException(409, "状态已变化，请刷新后重试")
    clear_cancel(work.id)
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
    if work.status in {"lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "整组出图中，请稍候再改提示词")
    cards = work.get_cards()
    found = False
    for c in cards:
        if int(c.get("index") or 0) != index:
            continue
        found = True
        scene_changed = False
        if body.scene_prompt is not None:
            c["scene_prompt"] = body.scene_prompt.strip()
            scene_changed = True
        if body.image_prompt is not None:
            c["image_prompt"] = body.image_prompt.strip()
            if body.scene_prompt is None:
                c["scene_prompt"] = body.image_prompt.strip()
            scene_changed = True
        if body.action is not None:
            c["action"] = body.action.strip()
            scene_changed = True
        if body.mood is not None:
            c["mood"] = body.mood.strip()
            scene_changed = True
        if body.composition is not None:
            c["composition"] = body.composition.strip()
            scene_changed = True
        if body.final_prompt is not None:
            c["final_prompt"] = body.final_prompt.strip()
        elif scene_changed:
            # 改了场景/动作后丢弃旧最终提示，避免静默覆盖新场景与出场约束
            c.pop("final_prompt", None)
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
    if work.status in {"lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "整组出图中，请稍候")
    if work.status not in {"cards_ready", "cards_failed", "publish_ready", "done"}:
        raise HTTPException(400, f"当前状态不可单卡重画: {work.status}")
    cards = work.get_cards()
    if not any(int(c.get("index") or 0) == index for c in cards):
        raise HTTPException(404, "卡片不存在")
    # 记下原状态并以条件更新占位，防止连点排两个任务；抢占成功后再清取消标记
    resume_status = work.status
    if not claim_work_status(
        db,
        work.id,
        from_status=resume_status,
        to_status="cards_generating",
        progress=f"排队重画第 {index} 张…",
    ):
        raise HTTPException(409, "状态已变化或已在生成，请刷新后重试")
    clear_cancel(work.id)
    bg.add_task(run_regen_card, work.id, index, resume_status)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cards/recompose", response_model=WorkOut)
def recompose_cards(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    """仅重压旁白到图片上（不重跑生图）。用于字体缺失修复后批量补字。"""
    work = _get_work(db, work_id)
    if work.status in {"lookbook_generating", "cards_generating"}:
        raise HTTPException(400, "整组出图中，请稍候")
    try:
        work = recompose_captions(db, work)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/cards/approve", response_model=WorkOut)
def approve_cards(
    work_id: int,
    db: Session = Depends(get_db),
    force: bool = False,
) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status not in {"cards_ready", "publish_ready", "cards_failed"}:
        raise HTTPException(400, f"当前状态不可审图文: {work.status}")
    cards = work.get_cards()
    if not cards:
        raise HTTPException(400, "没有卡片")
    ready = count_ready(cards)
    failed = count_failed(cards)
    if (failed or ready < len(cards)) and not force:
        raise HTTPException(
            409,
            f"尚有未完成/失败卡片（就绪 {ready}/{len(cards)}，失败 {failed}）。"
            "确认只用现有成片打包请带 force=1",
        )
    prepare_publish(db, work, promote=True)
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.post("/{work_id}/done", response_model=WorkOut)
def mark_done(work_id: int, db: Session = Depends(get_db)) -> WorkOut:
    work = _get_work(db, work_id)
    if work.status not in {"publish_ready", "done"}:
        raise HTTPException(400, f"请先完成图文审核并生成发布包，当前: {work.status}")
    work.status = "done"
    work.progress_message = "已标记完成"
    work.updated_at = utcnow()
    db.commit()
    db.refresh(work)
    return WorkOut.from_orm_work(work)


@router.get("/{work_id}/publish.zip")
def download_publish_zip(
    work_id: int,
    db: Session = Depends(get_db),
    force: bool = False,
) -> FileResponse:
    work = _get_work(db, work_id)
    allowed = {"publish_ready", "done", "cards_ready", "cards_failed"}
    if work.status not in allowed:
        raise HTTPException(
            400,
            f"当前状态不可下载发布包: {work.status}（需图文就绪或已发布）",
        )
    if work.status in {"cards_ready", "cards_failed"} and not force:
        cards = work.get_cards()
        ready = count_ready(cards)
        failed = count_failed(cards)
        if ready < len(cards) or failed:

            raise HTTPException(
                409,
                f"成片不完整（{ready}/{len(cards)}）。确认仍要打包请加 force=1，或先在工作台点「图文通过」",
            )
    # 仅重建 ZIP，不回退 done / publish_ready
    zip_path = prepare_publish(db, work, promote=False)
    if not zip_path.exists():
        raise HTTPException(500, "发布包生成失败")
    return FileResponse(
        path=zip_path,
        filename=f"weishu_{work_id}_{work.title[:20] or 'pack'}.zip",
        media_type="application/zip",
    )
