"""作品后台任务取消标记 + 卡住 generating 的回收。"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .cards_util import count_failed, count_ready
from .config import get_settings
from .models import Work, utcnow
from .publish_pack import work_dir

logger = logging.getLogger("weishu.job")

_last_recover_mono = 0.0


def cancel_flag_path(work_id: int):
    return work_dir(work_id) / "cancel.flag"


def run_token_path(work_id: int):
    return work_dir(work_id) / "run.token"


def begin_run(work_id: int) -> str:
    """新开后台任务代次；旧 worker 写回前应校验 is_current_run。"""
    token = uuid.uuid4().hex
    path = run_token_path(work_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    return token


def is_current_run(work_id: int, token: str | None) -> bool:
    if not token:
        return True
    path = run_token_path(work_id)
    if not path.exists():
        return False
    try:
        return path.read_text(encoding="utf-8").strip() == token
    except OSError:
        return False


def clear_run_token(work_id: int, token: str | None = None) -> None:
    """仅清理本代次 token，避免抹掉后来者的代次。"""
    path = run_token_path(work_id)
    if not path.exists():
        return
    if token and not is_current_run(work_id, token):
        return
    path.unlink(missing_ok=True)


def request_cancel(work_id: int) -> None:
    path = cancel_flag_path(work_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(utcnow().isoformat(), encoding="utf-8")


def clear_cancel(work_id: int, *, run_token: str | None = None) -> None:
    """清理取消标记；若传入 run_token 且已不是当前代次则跳过。"""
    if run_token is not None and not is_current_run(work_id, run_token):
        return
    path = cancel_flag_path(work_id)
    if path.exists():
        path.unlink(missing_ok=True)


def is_cancel_requested(work_id: int) -> bool:
    return cancel_flag_path(work_id).exists()


def recover_stale_generating(db: Session) -> int:
    """把超时仍停在 *_generating 的作品标为失败，避免前端永久忙碌。"""
    minutes = max(5, int(get_settings().generating_stale_minutes or 30))
    cutoff = utcnow() - timedelta(minutes=minutes)
    # SQLite 常存 naive datetime，统一成可比较对象
    cutoff_naive = cutoff.replace(tzinfo=None)
    rows = db.scalars(
        select(Work).where(
            Work.status.in_(("story_generating", "lookbook_generating", "cards_generating"))
        )
    ).all()
    n = 0
    for work in rows:
        updated = work.updated_at
        if updated is None:
            continue
        updated_cmp = updated.replace(tzinfo=None) if getattr(updated, "tzinfo", None) else updated
        if updated_cmp >= cutoff_naive:
            continue
        stale_status = work.status
        if stale_status == "story_generating":
            work.status = "story_failed"
            work.error_message = f"生成超时（>{minutes} 分钟未完成），已自动回收"
        elif stale_status == "lookbook_generating":
            work.status = "lookbook_failed"
            work.error_message = f"定妆生成超时（>{minutes} 分钟未完成），已自动回收"
            work.progress_message = "定妆超时已回收"
        else:
            # 有部分成片则回到可审/失败态，否则失败
            cards = work.get_cards()
            ready = count_ready(cards)
            failed = count_failed(cards)
            total = len(cards)
            # 有 pending/未齐整时不要标 cards_ready，避免「待审」但缺图
            if ready > 0 and failed == 0 and ready >= total and total > 0:
                work.status = "cards_ready"
                work.progress_message = f"出图中断已回收（完成 {ready}/{total}）"
                work.error_message = f"生成超时（>{minutes} 分钟），已保留已完成卡片"
            elif ready > 0:
                work.status = "cards_failed"
                work.progress_message = (
                    f"出图中断已回收（就绪 {ready}/{total}，失败 {failed}）"
                )
                work.error_message = f"生成超时（>{minutes} 分钟），已保留已完成卡片"
            else:
                work.status = "cards_failed"
                work.error_message = f"生成超时（>{minutes} 分钟未完成），已自动回收"
        work.progress_message = work.progress_message or "已超时回收"
        work.updated_at = utcnow()
        clear_cancel(work.id)
        clear_run_token(work.id)
        n += 1
        logger.warning(
            "recovered stale work id=%s from=%s minutes=%s",
            work.id,
            stale_status,
            minutes,
        )
    if n:
        db.commit()
    return n


def maybe_recover_stale(db: Session, *, min_interval_sec: float = 60.0) -> int:
    """列表/详情等热路径上的轻量超时回收（带节流，避免每次请求扫库）。"""
    global _last_recover_mono
    now = time.monotonic()
    if now - _last_recover_mono < max(15.0, float(min_interval_sec)):
        return 0
    _last_recover_mono = now
    try:
        return recover_stale_generating(db)
    except Exception:  # noqa: BLE001
        logger.exception("maybe_recover_stale failed")
        return 0


def claim_work_status(
    db: Session,
    work_id: int,
    *,
    from_status: str,
    to_status: str,
    progress: str,
    error: str = "",
) -> bool:
    """乐观条件更新：仅当当前状态仍是 from_status 时抢占成功。"""
    from sqlalchemy import update

    result = db.execute(
        update(Work)
        .where(Work.id == work_id, Work.status == from_status)
        .values(
            status=to_status,
            progress_message=progress,
            error_message=error,
            updated_at=utcnow(),
        )
    )
    db.commit()
    return int(result.rowcount or 0) == 1
