from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy.orm import Session

from . import image_gen
from .cards_util import card_is_ready, count_failed, count_ready
from .compose import compose_caption, recompose_work_cards
from .config import get_settings
from .db import SessionLocal
from .job_control import clear_cancel, is_cancel_requested
from .models import Work, utcnow
from .publish_pack import build_publish_zip, cards_dir, work_dir
from .story import generate_story, split_story_to_cards

logger = logging.getLogger("weishu.service")


class JobCancelled(Exception):
    """用户请求取消后台任务。"""


def _touch(work: Work, *, status: str | None = None, progress: str = "", error: str = "") -> None:
    if status:
        work.status = status
    work.progress_message = progress
    work.error_message = error
    work.updated_at = utcnow()


def _ensure_not_cancelled(work_id: int) -> None:
    if is_cancel_requested(work_id):
        raise JobCancelled(f"work {work_id} cancelled")


def _ref_paths(work_id: int, cards: list[dict]) -> list[Path]:
    """取已就绪的第 1 张 raw 作为定妆参考（若有）。"""
    root = work_dir(work_id)
    for c in cards:
        if int(c.get("index") or 0) != 1:
            continue
        rel = c.get("image_path")
        if rel:
            p = root / rel
            if p.exists():
                return [p]
        alt = cards_dir(work_id) / "01_raw.png"
        if alt.exists():
            return [alt]
    return []


async def run_generate_story(work_id: int) -> None:
    db = SessionLocal()
    try:
        # 取消标记由路由在「新开任务」时 clear；此处只检查，避免抹掉用户刚点的取消
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        _touch(work, status="story_generating", progress="正在生成故事…")
        db.commit()
        _ensure_not_cancelled(work_id)

        result = await generate_story(work.inspiration)
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        work.title = result["title"]
        work.story = result["story"]
        work.set_topics(result.get("topics") or [])
        _touch(work, status="story_ready", progress="故事已生成，请审核")
        db.commit()
    except JobCancelled:
        logger.info("generate story cancelled id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(
                work,
                status="story_failed",
                progress="已取消",
                error="用户取消了故事生成（已发出的请求可能仍计费）",
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("generate story failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="story_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id)
        db.close()


def _outpaint_progress_suffix(*, with_images: bool, use_seq: bool) -> str:
    if not with_images:
        return ""
    return "，开始组图出图…" if use_seq else "，开始逐张出图…"


def _clear_card_image_files(work_id: int) -> None:
    cdir = cards_dir(work_id)
    if not cdir.is_dir():
        return
    for p in cdir.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        try:
            p.unlink()
        except OSError:
            logger.warning("failed to remove stale card image %s", p)


async def run_generate_cards(work_id: int, *, with_images: bool = True) -> None:
    db = SessionLocal()
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        _touch(work, status="cards_generating", progress="正在拆分镜…")
        db.commit()
        _ensure_not_cancelled(work_id)

        characters, cards = await split_story_to_cards(work.title, work.story)
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        # 整组重分镜：清掉旧成片，避免轮询时仍显示上一轮图片
        _clear_card_image_files(work_id)
        work.characters = characters
        work.set_cards(cards)
        settings = get_settings()
        mode = (settings.image_mode or "sequential").strip().lower()
        use_seq = (
            with_images
            and image_gen.uses_wan27()
            and mode != "single"
            and bool(settings.image_api_key())
            and settings.supports_sequential_images()
        )
        _touch(
            work,
            progress=f"已拆 {len(cards)} 镜"
            + _outpaint_progress_suffix(with_images=with_images, use_seq=use_seq),
        )
        db.commit()

        if with_images:
            await _render_all_cards(db, work_id)
        else:
            work = db.get(Work, work_id)
            if work:
                _touch(work, status="cards_ready", progress="分镜文案已就绪（未出图）")
                db.commit()
    except JobCancelled:
        logger.info("generate cards cancelled id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            cards = work.get_cards()
            ready = count_ready(cards)
            failed = count_failed(cards)
            if ready > 0 and failed == 0:
                _touch(
                    work,
                    status="cards_ready",
                    progress=f"已取消（保留 {ready}/{len(cards)} 张）",
                    error="用户取消了出图；已保留已完成卡片（进行中请求可能仍计费）",
                )
            elif ready > 0:
                _touch(
                    work,
                    status="cards_failed",
                    progress=f"已取消（就绪 {ready}/{len(cards)}，失败 {failed}）",
                    error="用户取消了出图；已保留已完成卡片（进行中请求可能仍计费）",
                )
            else:
                _touch(
                    work,
                    status="cards_failed",
                    progress="已取消",
                    error="用户取消了出图（进行中请求可能仍计费）",
                )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("generate cards failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="cards_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id)
        db.close()


async def _finalize_card_file(
    work_id: int,
    card: dict,
    raw_path: Path,
) -> dict:
    idx = int(card["index"])
    composed_path = cards_dir(work_id) / f"{idx:02d}.jpg"
    caption = str(card.get("caption") or "")
    compose_caption(raw_path, composed_path, caption)
    card["image_path"] = str(raw_path.relative_to(work_dir(work_id)).as_posix())
    card["composed_path"] = str(composed_path.relative_to(work_dir(work_id)).as_posix())
    card["image_url"] = f"/media/works/{work_id}/cards/{idx:02d}.jpg"
    card["status"] = "ready"
    card.pop("error", None)
    return card


async def _render_one_card(work_id: int, card: dict, *, characters: str = "") -> dict:
    settings = get_settings()
    idx = int(card["index"])
    cdir = cards_dir(work_id)
    raw_path = cdir / f"{idx:02d}_raw.png"
    prompt = str(card.get("scene_prompt") or card.get("image_prompt") or "")
    caption = str(card.get("caption") or "")
    action = str(card.get("action") or "")
    mood = str(card.get("mood") or "")
    composition = str(card.get("composition") or "")
    final_override = str(card.get("final_prompt") or "").strip() or None
    # 重画非首卡时用第 1 张 raw 作定妆参考
    ref1 = cards_dir(work_id) / "01_raw.png"
    refs = [ref1] if idx != 1 and ref1.exists() else []

    key = settings.image_api_key()
    try:
        if key:
            await image_gen.generate_image(
                prompt,
                raw_path,
                characters=characters,
                action=action,
                mood=mood,
                composition=composition,
                ref_image_paths=refs or None,
                final_prompt_override=final_override,
            )
        else:
            await image_gen.generate_placeholder(prompt, raw_path, caption=caption)
        return await _finalize_card_file(work_id, card, raw_path)
    except Exception as exc:  # noqa: BLE001
        logger.exception("card render failed work=%s idx=%s", work_id, idx)
        card["status"] = "failed"
        card["error"] = str(exc)
        return card


async def _render_all_cards(db: Session, work_id: int) -> None:
    settings = get_settings()
    work = db.get(Work, work_id)
    if not work:
        return
    cards = work.get_cards()
    characters = work.characters or ""
    total = len(cards)
    mode = (settings.image_mode or "sequential").strip().lower()
    use_seq = (
        image_gen.uses_wan27()
        and mode != "single"
        and bool(settings.image_api_key())
        and settings.supports_sequential_images()
    )

    if use_seq:
        await _render_sequential_batches(db, work_id, cards, characters)
        return

    for i, card in enumerate(cards):
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        _touch(work, progress=f"逐张出图 {i + 1}/{total}…")
        db.commit()
        cards[i] = await _render_one_card(work_id, card, characters=characters)
        work = db.get(Work, work_id)
        if not work:
            return
        work.set_cards(cards)
        db.commit()

    await _finish_cards_status(db, work_id, cards)


async def _render_sequential_batches(
    db: Session,
    work_id: int,
    cards: list[dict],
    characters: str,
) -> None:
    settings = get_settings()
    batch_size = max(1, min(12, int(settings.sequential_batch_size or 12)))
    total = len(cards)
    cdir = cards_dir(work_id)

    # 先出第 1 张定妆参考，后续所有批次都带参考图
    if cards:
        _ensure_not_cancelled(work_id)
        lookbook = cdir / "01_raw.png"
        if not lookbook.exists() or cards[0].get("status") != "ready":
            work = db.get(Work, work_id)
            if work:
                _touch(work, progress=f"定妆出图 1/{total}…")
                db.commit()
            cards[0] = await _render_one_card(work_id, cards[0], characters=characters)
            work = db.get(Work, work_id)
            if work:
                work.set_cards(cards)
                db.commit()
        if not lookbook.exists():
            # 定妆失败则退化为逐张（仍尽量用已有参考）
            for i in range(1, total):
                _ensure_not_cancelled(work_id)
                work = db.get(Work, work_id)
                if work:
                    _touch(work, progress=f"定妆失败，逐张出图 {i + 1}/{total}…")
                    db.commit()
                cards[i] = await _render_one_card(work_id, cards[i], characters=characters)
                work = db.get(Work, work_id)
                if work:
                    work.set_cards(cards)
                    db.commit()
            await _finish_cards_status(db, work_id, cards)
            return

    # 从第 2 张起组图；每批都带定妆参考
    rest = cards[1:]
    for start in range(0, len(rest), batch_size):
        _ensure_not_cancelled(work_id)
        batch = rest[start : start + batch_size]
        work = db.get(Work, work_id)
        if not work:
            return
        abs_start = start + 1  # 全局下标（跳过第 1 张）
        end = abs_start + len(batch)
        _touch(work, progress=f"组图出图 {abs_start + 1}-{end}/{total}…")
        db.commit()

        scenes = [
            str(c.get("scene_prompt") or c.get("image_prompt") or c.get("caption") or "")
            for c in batch
        ]
        dests = [cdir / f"{int(c['index']):02d}_raw.png" for c in batch]
        refs = _ref_paths(work_id, cards)

        try:
            saved = await image_gen.generate_sequential_images(
                scenes=scenes,
                characters=characters,
                dest_paths=dests,
                ref_image_paths=refs or None,
            )
            saved_set = {p.resolve() for p in saved}
            for i, card in enumerate(batch):
                dest = dests[i]
                global_i = abs_start + i
                if dest.resolve() in saved_set and dest.exists():
                    cards[global_i] = await _finalize_card_file(work_id, card, dest)
                else:
                    # 仅补缺失卡，不重画已成功落盘的
                    cards[global_i] = await _render_one_card(
                        work_id, card, characters=characters
                    )
        except Exception as exc:  # noqa: BLE001
            logger.exception("sequential batch failed work=%s start=%s", work_id, abs_start)
            for i, card in enumerate(batch):
                global_i = abs_start + i
                dest = dests[i]
                if dest.exists() and dest.stat().st_size > 0:
                    # 已扣费且已落盘：只压字，绝不重生成
                    try:
                        cards[global_i] = await _finalize_card_file(work_id, card, dest)
                        continue
                    except Exception:  # noqa: BLE001
                        logger.exception("finalize after batch error failed idx=%s", global_i)
                work = db.get(Work, work_id)
                if work:
                    _touch(
                        work,
                        progress=f"组图部分失败，补画缺失卡 {global_i + 1}/{total}… {exc}",
                    )
                    db.commit()
                cards[global_i] = await _render_one_card(
                    work_id, card, characters=characters
                )

        work = db.get(Work, work_id)
        if not work:
            return
        work.set_cards(cards)
        db.commit()

    await _finish_cards_status(db, work_id, cards)


async def _finish_cards_status(db: Session, work_id: int, cards: list[dict]) -> None:
    failed = count_failed(cards)
    ready = count_ready(cards)
    total = len(cards)
    work = db.get(Work, work_id)
    if not work:
        return
    if failed:
        # 任一失败 → cards_failed，避免「部分失败仍像完全就绪」
        msg = f"出图完成 {ready}/{total}，失败 {failed} 张可单卡重画"
        _touch(
            work,
            status="cards_failed",
            progress=msg,
            error=f"{failed} 张出图失败" if failed == total else msg,
        )
    else:
        _touch(work, status="cards_ready", progress=f"图文卡已就绪（{ready}/{total}）", error="")
    db.commit()


async def run_regen_card(work_id: int, index: int, resume_status: str | None = None) -> None:
    db = SessionLocal()
    allowed_resume = {"cards_ready", "cards_failed", "publish_ready", "done"}
    prev_status = resume_status if resume_status in allowed_resume else "cards_ready"
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        cards = work.get_cards()
        target = None
        for c in cards:
            if int(c.get("index") or 0) == index:
                target = c
                break
        if not target:
            _touch(work, status=prev_status, error=f"找不到第 {index} 卡")
            db.commit()
            return

        _touch(work, status="cards_generating", progress=f"重画第 {index} 张…")
        db.commit()
        _ensure_not_cancelled(work_id)
        updated = await _render_one_card(
            work_id, target, characters=work.characters or ""
        )
        work = db.get(Work, work_id)
        if not work:
            return
        cards = work.get_cards()
        for i, c in enumerate(cards):
            if int(c.get("index") or 0) == index:
                cards[i] = updated
                break
        work.set_cards(cards)
        any_failed = count_failed(cards) > 0
        render_failed = updated.get("status") == "failed" or any_failed

        if render_failed:
            _touch(
                work,
                status="cards_failed",
                progress=f"第 {index} 张重画失败，其余卡片保留",
                error=str(updated.get("error") or "单卡重画失败"),
            )
            db.commit()
        else:
            # 先落成片状态，再单独重建 ZIP——ZIP 失败不得把成功图标成 failed
            next_status = (
                prev_status
                if prev_status in {"publish_ready", "done"}
                else "cards_ready"
            )
            _touch(
                work,
                status=next_status,
                progress=f"第 {index} 张已更新",
                error="",
            )
            db.commit()
            if prev_status in {"publish_ready", "done"}:
                try:
                    _, zip_progress = _publish_progress(work)
                    work = db.get(Work, work_id)
                    if work:
                        _touch(
                            work,
                            status=prev_status,
                            progress=f"第 {index} 张已更新；{zip_progress}",
                            error="",
                        )
                        db.commit()
                except Exception as zip_exc:  # noqa: BLE001
                    logger.exception(
                        "publish zip rebuild failed after regen work=%s idx=%s",
                        work_id,
                        index,
                    )
                    work = db.get(Work, work_id)
                    if work:
                        _touch(
                            work,
                            status=prev_status,
                            progress=f"第 {index} 张已更新；发布包重建失败，请稍后重新下载 ZIP",
                            error=f"发布包重建失败（成片已保存，无需重画）：{zip_exc}",
                        )
                        db.commit()
    except JobCancelled:
        work = db.get(Work, work_id)
        if work:
            cards = work.get_cards()
            ready = count_ready(cards)
            failed = count_failed(cards)
            if failed:
                resume = "cards_failed"
            elif ready:
                resume = "cards_ready"
            else:
                resume = (
                    prev_status if prev_status in {"cards_ready", "cards_failed"} else "cards_ready"
                )
            _touch(
                work,
                status=resume,
                progress=f"已取消重画第 {index} 张",
                error="用户取消了单卡重画（进行中请求可能仍计费）",
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("regen card failed")
        work = db.get(Work, work_id)
        if work:
            cards = work.get_cards()
            for i, c in enumerate(cards):
                if int(c.get("index") or 0) == index:
                    # 若成片已成功写入 ready，勿被后续异常改回 failed
                    if str(c.get("status") or "") == "ready":
                        break
                    c["status"] = "failed"
                    c["error"] = str(exc)
                    cards[i] = c
                    break
            work.set_cards(cards)
            if count_ready(cards) and not count_failed(cards):
                resume = (
                    prev_status
                    if prev_status in {"publish_ready", "done", "cards_ready"}
                    else "cards_ready"
                )
                _touch(
                    work,
                    status=resume,
                    progress=f"第 {index} 张成片已保留（后续步骤异常）",
                    error=str(exc),
                )
            else:
                _touch(
                    work,
                    status="cards_failed",
                    progress=f"第 {index} 张重画异常，其余卡片保留",
                    error=str(exc),
                )
            db.commit()
    finally:
        clear_cancel(work_id)
        db.close()


def _publish_progress(work: Work) -> tuple[Path, str]:
    """重建 ZIP，返回路径与进度文案（不改状态）。"""
    zip_path = build_publish_zip(work)
    warning = ""
    try:
        import json

        meta_path = work_dir(work.id) / "publish" / "meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            warning = str(meta.get("warning") or "").strip()
    except Exception:  # noqa: BLE001
        warning = ""
    progress = "发布包已生成"
    if warning:
        progress = f"发布包已生成（不完整：{warning}）"
    return zip_path, progress


def recompose_captions(db: Session, work: Work) -> Work:
    """只重压旁白文字，不重新调用生图模型。"""
    cards = work.get_cards()
    if not cards:
        raise ValueError("没有卡片可压字")
    updated = recompose_work_cards(work.id, cards, work_dir(work.id))
    work.set_cards(updated)
    ready_n = count_ready(updated)
    failed_n = count_failed(updated)
    pressed = sum(1 for c in updated if isinstance(c, dict) and c.get("composed_path"))
    progress = f"已重压旁白 {pressed}/{len(updated)} 张（就绪 {ready_n}"
    if failed_n:
        progress += f"，失败 {failed_n} 保持失败态"
    progress += "）"
    # 仍有失败卡时不要留在 publish_ready/done
    if failed_n and work.status in {"publish_ready", "done", "cards_ready"}:
        _touch(work, status="cards_failed", progress=progress, error=f"{failed_n} 张仍为失败")
    elif work.status in {"publish_ready", "done"}:
        _, zip_progress = _publish_progress(work)
        progress = f"{progress}；{zip_progress}"
        _touch(work, progress=progress, error="")
    else:
        _touch(work, progress=progress)
    db.commit()
    db.refresh(work)
    return work


def prepare_publish(db: Session, work: Work, *, promote: bool = True) -> Path:
    """重建发布包。

    promote=True：审核通过路径，推进到 publish_ready（已是 done 则保持）。
    promote=False：仅重建 ZIP（下载/补压），绝不把 done 打回 publish_ready。
    """
    zip_path, progress = _publish_progress(work)
    if promote:
        next_status = "done" if work.status == "done" else "publish_ready"
        _touch(work, status=next_status, progress=progress, error="")
    else:
        _touch(work, progress=progress, error="")
    db.commit()
    return zip_path
