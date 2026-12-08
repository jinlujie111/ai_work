from __future__ import annotations

import logging
from pathlib import Path

from sqlalchemy.orm import Session

from . import image_gen
from .compose import compose_caption, recompose_work_cards
from .config import get_settings
from .db import SessionLocal
from .models import Work, utcnow
from .publish_pack import build_publish_zip, cards_dir, work_dir
from .story import generate_story, split_story_to_cards

logger = logging.getLogger("weishu.service")


def _touch(work: Work, *, status: str | None = None, progress: str = "", error: str = "") -> None:
    if status:
        work.status = status
    work.progress_message = progress
    work.error_message = error
    work.updated_at = utcnow()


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
        work = db.get(Work, work_id)
        if not work:
            return
        _touch(work, status="story_generating", progress="正在生成故事…")
        db.commit()

        result = await generate_story(work.inspiration)
        work = db.get(Work, work_id)
        if not work:
            return
        work.title = result["title"]
        work.story = result["story"]
        work.set_topics(result.get("topics") or [])
        _touch(work, status="story_ready", progress="故事已生成，请审核")
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("generate story failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="story_failed", progress="", error=str(exc))
            db.commit()
    finally:
        db.close()


async def run_generate_cards(work_id: int, *, with_images: bool = True) -> None:
    db = SessionLocal()
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _touch(work, status="cards_generating", progress="正在拆分镜…")
        db.commit()

        characters, cards = await split_story_to_cards(work.title, work.story)
        work = db.get(Work, work_id)
        if not work:
            return
        work.characters = characters
        work.set_cards(cards)
        _touch(work, progress=f"已拆 {len(cards)} 镜" + ("，开始组图出图…" if with_images else ""))
        db.commit()

        if with_images:
            await _render_all_cards(db, work_id)
        else:
            work = db.get(Work, work_id)
            if work:
                _touch(work, status="cards_ready", progress="分镜文案已就绪（未出图）")
                db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("generate cards failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="cards_failed", progress="", error=str(exc))
            db.commit()
    finally:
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
        work = db.get(Work, work_id)
        if not work:
            return
        _touch(work, progress=f"出图中 {i + 1}/{total}…")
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

    for start in range(0, total, batch_size):
        batch = cards[start : start + batch_size]
        work = db.get(Work, work_id)
        if not work:
            return
        end = start + len(batch)
        _touch(work, progress=f"组图出图 {start + 1}-{end}/{total}…")
        db.commit()

        scenes = [
            str(c.get("scene_prompt") or c.get("image_prompt") or c.get("caption") or "")
            for c in batch
        ]
        dests = [cdir / f"{int(c['index']):02d}_raw.png" for c in batch]
        refs = _ref_paths(work_id, cards) if start > 0 else []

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
                global_i = start + i
                if dest.resolve() in saved_set and dest.exists():
                    cards[global_i] = await _finalize_card_file(work_id, card, dest)
                else:
                    # 组图少返回：单卡补画（带定妆参考）
                    cards[global_i] = await _render_one_card(
                        work_id, card, characters=characters
                    )
        except Exception as exc:  # noqa: BLE001
            logger.exception("sequential batch failed work=%s start=%s", work_id, start)
            # 整批失败则逐张 fallback
            for i, card in enumerate(batch):
                global_i = start + i
                work = db.get(Work, work_id)
                if work:
                    _touch(
                        work,
                        progress=f"组图失败，单卡补画 {global_i + 1}/{total}… {exc}",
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
    failed = sum(1 for c in cards if c.get("status") == "failed")
    total = len(cards)
    work = db.get(Work, work_id)
    if not work:
        return
    if failed and failed == total:
        _touch(work, status="cards_failed", error=f"全部 {total} 张出图失败")
    else:
        msg = f"图文卡已就绪（{total - failed}/{total}）"
        if failed:
            msg += f"，失败 {failed} 张可单卡重画"
        _touch(work, status="cards_ready", progress=msg)
    db.commit()


async def run_regen_card(work_id: int, index: int) -> None:
    db = SessionLocal()
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        cards = work.get_cards()
        target = None
        for c in cards:
            if int(c.get("index") or 0) == index:
                target = c
                break
        if not target:
            _touch(work, error=f"找不到第 {index} 卡")
            db.commit()
            return

        _touch(work, status="cards_generating", progress=f"重画第 {index} 张…")
        db.commit()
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
        _touch(work, status="cards_ready", progress=f"第 {index} 张已更新")
        db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("regen card failed")
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="cards_failed", error=str(exc))
            db.commit()
    finally:
        db.close()


def recompose_captions(db: Session, work: Work) -> Work:
    """只重压旁白文字，不重新调用生图模型。"""
    cards = work.get_cards()
    if not cards:
        raise ValueError("没有卡片可压字")
    updated = recompose_work_cards(work.id, cards, work_dir(work.id))
    work.set_cards(updated)
    ready_n = sum(1 for c in updated if isinstance(c, dict) and c.get("image_url"))
    _touch(work, progress=f"已重压旁白 {ready_n}/{len(updated)} 张")
    db.commit()
    db.refresh(work)
    return work


def prepare_publish(db: Session, work: Work) -> Path:
    zip_path = build_publish_zip(work)
    _touch(work, status="publish_ready", progress="发布包已生成")
    db.commit()
    return zip_path
