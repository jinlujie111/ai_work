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

LOOKBOOK_RAW_NAME = "lookbook_raw.png"
# mao / media 通道常见上限约 9 张参考图；定妆常驻占 1 席，其余给最近成功分镜
MAX_REF_IMAGES = 9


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


def lookbook_raw_path(work_id: int) -> Path:
    return cards_dir(work_id) / LOOKBOOK_RAW_NAME


def _card_raw_path(work_id: int, card: dict) -> Path | None:
    """解析一张已落盘的 raw 路径。"""
    root = work_dir(work_id)
    rel = card.get("image_path")
    if rel:
        p = root / str(rel)
        if p.exists():
            return p
    idx = int(card.get("index") or 0)
    if idx > 0:
        alt = cards_dir(work_id) / f"{idx:02d}_raw.png"
        if alt.exists():
            return alt
    return None


def collect_ref_paths(
    work_id: int,
    cards: list[dict],
    *,
    for_index: int,
    max_refs: int = MAX_REF_IMAGES,
) -> list[Path]:
    """定妆图常驻 + 当前镜之前最近成功卡，总数不超过 max_refs。

    例：for_index=4 → lookbook + 1..3；for_index=9 → lookbook + 1..8；
    for_index=15 → lookbook + 7..14（最近 8 张 + 定妆 = 9）。
    """
    refs: list[Path] = []
    lookbook = lookbook_raw_path(work_id)
    if lookbook.exists():
        refs.append(lookbook)

    prev: list[tuple[int, Path]] = []
    for c in cards:
        if not isinstance(c, dict):
            continue
        idx = int(c.get("index") or 0)
        if idx <= 0 or idx >= for_index:
            continue
        if not card_is_ready(c):
            continue
        path = _card_raw_path(work_id, c)
        if path is not None:
            prev.append((idx, path))
    prev.sort(key=lambda x: x[0])
    slots = max(0, int(max_refs) - len(refs))
    if slots and prev:
        chosen = prev[-slots:]
        refs.extend(p for _, p in chosen)
    return refs


def _ref_paths(work_id: int, cards: list[dict]) -> list[Path]:
    """组图批次：定妆 + 已就绪分镜（截断到上限）。"""
    return collect_ref_paths(work_id, cards, for_index=10**9)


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


def _clear_card_image_files(work_id: int, *, keep_lookbook: bool = False) -> None:
    cdir = cards_dir(work_id)
    if not cdir.is_dir():
        return
    for p in cdir.iterdir():
        if not p.is_file():
            continue
        if p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        if keep_lookbook and p.name.lower().startswith("lookbook"):
            continue
        try:
            p.unlink()
        except OSError:
            logger.warning("failed to remove stale card image %s", p)


def _lookbook_prompt(characters: str) -> str:
    chars = (characters or "").strip() or "保持故事主要人物外貌一致"
    return (
        "绘本角色定妆设定图（character lookbook）。浅色干净中性背景，"
        "一次性画出本故事全部主要人物；每人面部清晰可辨，半身或全身站姿，"
        "服装发型年龄与定妆描述严格一致；可并排或自然分组。"
        "不要剧情动作、不要具体故事场景、画面上不要出现文字或旁白。\n"
        f"人物外观设定：{chars}\n"
        "统一插画风格，竖构图4:5。"
    )


async def _generate_lookbook(work_id: int, characters: str) -> Path:
    dest = lookbook_raw_path(work_id)
    settings = get_settings()
    key = settings.image_api_key()
    if not key:
        await image_gen.generate_placeholder(
            _lookbook_prompt(characters),
            dest,
            caption="定妆",
        )
        return dest
    await image_gen.generate_image(
        "角色定妆设定图",
        dest,
        characters=characters,
        action="并排站立展示全身/半身",
        mood="中性、无剧情",
        composition="浅色背景，人物清晰可辨，竖构图4:5",
        ref_image_paths=None,
        final_prompt_override=_lookbook_prompt(characters),
    )
    return dest


async def run_generate_cards(work_id: int, *, with_images: bool = True) -> None:
    """拆分镜；若 with_images 则先出定妆图并停在 lookbook_ready，等用户确认后再出分镜。"""
    db = SessionLocal()
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        status0 = "lookbook_generating" if with_images else "cards_generating"
        _touch(work, status=status0, progress="正在拆分镜…")
        db.commit()
        _ensure_not_cancelled(work_id)

        characters, cards = await split_story_to_cards(work.title, work.story)
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        # 整组重分镜：清掉旧成片与定妆，避免轮询仍显示上一轮
        _clear_card_image_files(work_id, keep_lookbook=False)
        work.characters = characters
        work.set_cards(cards)
        _touch(work, progress=f"已拆 {len(cards)} 镜" + ("，正在生成定妆图…" if with_images else ""))
        db.commit()

        if not with_images:
            _touch(work, status="cards_ready", progress="分镜文案已就绪（未出图）")
            db.commit()
            return

        _ensure_not_cancelled(work_id)
        await _generate_lookbook(work_id, characters)
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        if not lookbook_raw_path(work_id).exists():
            raise image_gen.ImageGenError("定妆图未生成")
        _touch(
            work,
            status="lookbook_ready",
            progress="定妆图已生成，请确认人物外观后再出分镜",
            error="",
        )
        db.commit()
    except JobCancelled:
        logger.info("prepare lookbook cancelled id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(
                work,
                status="lookbook_failed",
                progress="已取消",
                error="用户取消了定妆生成（已发出的请求可能仍计费）",
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("prepare lookbook failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="lookbook_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id)
        db.close()


async def run_regen_lookbook(work_id: int) -> None:
    """仅重画定妆图，保留已有分镜文案。"""
    db = SessionLocal()
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        characters = (work.characters or "").strip()
        if not characters:
            raise image_gen.ImageGenError("缺少人物定妆描述，请先通过故事并拆分镜")
        _touch(work, status="lookbook_generating", progress="正在重画定妆图…", error="")
        db.commit()
        _ensure_not_cancelled(work_id)
        # 去掉旧定妆文件，避免确认页仍闪旧图
        old = lookbook_raw_path(work_id)
        if old.exists():
            try:
                old.unlink()
            except OSError:
                pass
        await _generate_lookbook(work_id, characters)
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        _touch(
            work,
            status="lookbook_ready",
            progress="定妆图已更新，请确认后再出分镜",
            error="",
        )
        db.commit()
    except JobCancelled:
        work = db.get(Work, work_id)
        if work:
            _touch(
                work,
                status="lookbook_failed",
                progress="已取消重画定妆",
                error="用户取消了定妆重画（进行中请求可能仍计费）",
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("regen lookbook failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work:
            _touch(work, status="lookbook_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id)
        db.close()


async def run_render_card_images(work_id: int) -> None:
    """定妆已确认：按定妆 + 滑动窗口参考逐张/组图出分镜。"""
    db = SessionLocal()
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        cards = work.get_cards()
        if not cards:
            raise image_gen.ImageGenError("没有分镜，无法出图")
        if not lookbook_raw_path(work_id).exists():
            raise image_gen.ImageGenError("缺少定妆图，请先生成并确认定妆")

        # 保留定妆，清掉旧分镜成片再画
        _clear_card_image_files(work_id, keep_lookbook=True)
        for c in cards:
            if isinstance(c, dict):
                c["status"] = "pending"
                c.pop("error", None)
                c.pop("image_path", None)
                c.pop("composed_path", None)
                c.pop("image_url", None)
        work.set_cards(cards)

        settings = get_settings()
        mode = (settings.image_mode or "sequential").strip().lower()
        use_seq = (
            image_gen.uses_wan27()
            and mode != "single"
            and bool(settings.image_api_key())
            and settings.supports_sequential_images()
        )
        _touch(
            work,
            status="cards_generating",
            progress=f"定妆已确认，开始出图（{len(cards)} 镜）"
            + _outpaint_progress_suffix(with_images=True, use_seq=use_seq),
            error="",
        )
        db.commit()

        await _render_all_cards(db, work_id)
    except JobCancelled:
        logger.info("render card images cancelled id=%s", work_id)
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
        logger.exception("render card images failed id=%s", work_id)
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


async def _render_one_card(
    work_id: int,
    card: dict,
    *,
    characters: str = "",
    all_cards: list[dict] | None = None,
) -> dict:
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
    # 定妆常驻 + 本镜之前最近成功卡（滑动窗口，≤9）
    refs = collect_ref_paths(work_id, all_cards or [card], for_index=idx)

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
        cards[i] = await _render_one_card(
            work_id, card, characters=characters, all_cards=cards
        )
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
    """百炼组图：定妆图已存在时整组批次出图；否则退化为逐张（带滑动窗口参考）。"""
    settings = get_settings()
    batch_size = max(1, min(12, int(settings.sequential_batch_size or 12)))
    total = len(cards)
    cdir = cards_dir(work_id)
    lookbook = lookbook_raw_path(work_id)

    if not lookbook.exists():
        # 无定妆则逐张（collect_ref_paths 仍会尽量用已就绪卡）
        for i in range(total):
            _ensure_not_cancelled(work_id)
            work = db.get(Work, work_id)
            if work:
                _touch(work, progress=f"无定妆，逐张出图 {i + 1}/{total}…")
                db.commit()
            cards[i] = await _render_one_card(
                work_id, cards[i], characters=characters, all_cards=cards
            )
            work = db.get(Work, work_id)
            if work:
                work.set_cards(cards)
                db.commit()
        await _finish_cards_status(db, work_id, cards)
        return

    for start in range(0, total, batch_size):
        _ensure_not_cancelled(work_id)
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
        # 批次共享参考：定妆 + 批次开始前已就绪卡
        refs = collect_ref_paths(work_id, cards, for_index=int(batch[0]["index"]))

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
                    cards[global_i] = await _render_one_card(
                        work_id, card, characters=characters, all_cards=cards
                    )
        except Exception as exc:  # noqa: BLE001
            logger.exception("sequential batch failed work=%s start=%s", work_id, start)
            for i, card in enumerate(batch):
                global_i = start + i
                dest = dests[i]
                if dest.exists() and dest.stat().st_size > 0:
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
                    work_id, card, characters=characters, all_cards=cards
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
            work_id,
            target,
            characters=work.characters or "",
            all_cards=cards,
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
