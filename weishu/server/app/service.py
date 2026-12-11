from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from PIL import Image
from sqlalchemy.orm import Session

from . import image_gen
from .cards_util import card_is_ready, count_failed, count_ready
from .compose import compose_caption, recompose_work_cards
from .config import get_settings
from .db import SessionLocal
from .job_control import (
    begin_run,
    clear_cancel,
    clear_run_token,
    is_cancel_requested,
    is_current_run,
)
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


# 定妆称呼 ↔ 分镜常见写法；匹配时双向展开
_CAST_ALIASES: dict[str, tuple[str, ...]] = {
    "成年我": ("成年儿子", "成年的我", "长大后的我", "儿子", "我"),
    "成年儿子": ("成年我", "成年的我", "儿子", "我"),
    "童年我": ("小时候的我", "童年的我", "小我", "小孩我", "儿时我"),
    "父亲": ("爸爸", "爸", "爹", "老爸", "父"),
    "母亲": ("妈妈", "妈", "老妈", "母"),
    "主管": ("领导", "老板", "经理", "上司"),
    "HR": ("人事", "人力资源"),
}


def _character_names(characters: str) -> list[str]:
    """从定妆串拆出称呼：父亲｜…；成年我｜… → [父亲, 成年我]。"""
    names: list[str] = []
    blob = (characters or "").replace("\n", "；")
    for chunk in re.split(r"[；;]", blob):
        chunk = chunk.strip()
        if not chunk:
            continue
        name = re.split(r"[｜|]", chunk, maxsplit=1)[0].strip()
        if name and name not in names:
            names.append(name)
    return names


def _alias_bundle(name: str) -> set[str]:
    """某称呼的全部别名（含自身）。"""
    out = {name}
    for canon, alts in _CAST_ALIASES.items():
        group = {canon, *alts}
        if name in group:
            out |= group
    return out


def _token_to_canonical(token: str, names: list[str]) -> str | None:
    """把分镜里的称呼映射回定妆 canonical 名。"""
    tok = (token or "").strip()
    if not tok or tok in {"无人物", "无人", "无"}:
        return None
    # 先精确，再别名，再「定妆名是 token 子串 / token 是定妆名子串」的短匹配
    for n in names:
        if tok == n:
            return n
    for n in names:
        if tok in _alias_bundle(n) or n in _alias_bundle(tok):
            return n
    for n in names:
        if len(n) >= 2 and (n in tok or tok in n):
            return n
    return None


def _parse_cast_prefix(scene: str) -> list[str] | None:
    """解析句首「本镜仅出现：A、B」；无此前缀返回 None；无人物返回 []。"""
    text = (scene or "").strip()
    m = re.match(r"^本镜仅出现\s*[:：]\s*([^\n。；;]+)", text)
    if not m:
        return None
    raw = m.group(1).strip()
    if raw in {"无人物", "无人", "无", "无角色"}:
        return []
    parts = re.split(r"[、，,/＋+]|和|与|&", raw)
    return [p.strip() for p in parts if p.strip()]


def _is_empty_cast_scene(scene: str) -> bool:
    text = (scene or "").strip()
    prefix = _parse_cast_prefix(text)
    if prefix is not None and len(prefix) == 0:
        return True
    if re.search(r"本镜仅出现\s*[:：]\s*无人物", text):
        return True
    if text.startswith("无人物") or "静物空镜" in text[:30]:
        return True
    return False


def _names_mentioned_in_scene(scene: str, names: list[str]) -> list[str]:
    """优先解析「本镜仅出现」前缀；否则别名感知地在全文匹配。"""
    text = scene or ""
    if _is_empty_cast_scene(text):
        return []
    prefix = _parse_cast_prefix(text)
    hit: list[str] = []
    if prefix is not None:
        for tok in prefix:
            canon = _token_to_canonical(tok, names)
            if canon and canon not in hit:
                hit.append(canon)
        return hit
    for n in names:
        if not n:
            continue
        if any(alias and alias in text for alias in _alias_bundle(n)):
            if n not in hit:
                hit.append(n)
    return hit


def _card_scene_text(card: dict) -> str:
    return str(
        card.get("scene_prompt") or card.get("image_prompt") or card.get("caption") or ""
    )


def lookbook_refs_for_scene(work_id: int, characters: str, scene: str) -> list[Path]:
    """定妆图像参考：空镜/认不出人 → 不传图；能裁则裁单人；否则宁可少图也不塞全员群像。"""
    lookbook = lookbook_raw_path(work_id)
    if not lookbook.exists():
        return []
    if _is_empty_cast_scene(scene):
        return []
    names = _character_names(characters)
    mentioned = _names_mentioned_in_scene(scene, names)
    # 未点名任何定妆角色：只用文案定妆，避免全员 lookbook bleed
    if not mentioned:
        logger.info("lookbook skip image refs (no cast match) work=%s", work_id)
        return []
    if len(names) <= 1:
        return [lookbook]
    try:
        img = Image.open(lookbook).convert("RGB")
    except OSError:
        return []
    w, h = img.size
    # 横宽拼图等分裁切；竖图/过多人：仍传整张定妆（靠出场文案约束），避免零参考
    if w < int(h * 1.05) or len(names) > 6:
        logger.info(
            "lookbook use full sheet (portrait/crowd) work=%s size=%sx%s names=%s mentioned=%s",
            work_id,
            w,
            h,
            len(names),
            mentioned,
        )
        return [lookbook]
    panel_w = max(1, w // len(names))
    out_dir = cards_dir(work_id) / "lookbook_crops"
    out_dir.mkdir(parents=True, exist_ok=True)
    name_to_i = {n: i for i, n in enumerate(names)}
    crops: list[Path] = []
    for name in mentioned:
        i = name_to_i.get(name)
        if i is None:
            continue
        left = i * panel_w
        right = w if i == len(names) - 1 else (i + 1) * panel_w
        safe = re.sub(r"[^\w\u4e00-\u9fff]+", "", name)[:12] or f"p{i}"
        # 文件名必须含 lookbook，供压缩侧识别为定妆参考走更高清
        dest = out_dir / f"lookbook_crop_{i:02d}_{safe}.jpg"
        img.crop((left, 0, right, h)).save(dest, format="JPEG", quality=90, optimize=True)
        crops.append(dest)
    return crops


def collect_ref_paths(
    work_id: int,
    cards: list[dict],
    *,
    for_index: int,
    max_refs: int = MAX_REF_IMAGES,
    lookbook_paths: list[Path] | None = None,
    characters: str = "",
    scene: str = "",
    max_history: int = 3,
) -> list[Path]:
    """定妆裁片（可空）+ 与本镜出场重叠的最近成功卡，总数不超过 max_refs。

    历史参考默认最多 3 张，且要求与本镜有共同出场者，降低路人/错脸传播。
    """
    refs: list[Path] = []
    if lookbook_paths is not None:
        # 显式传入（含空列表）：空镜/未识别时故意不带定妆图
        refs.extend(p for p in lookbook_paths if p.exists())
    else:
        lookbook = lookbook_raw_path(work_id)
        if lookbook.exists():
            refs.append(lookbook)

    names = _character_names(characters)
    cur_cast = set(_names_mentioned_in_scene(scene, names)) if scene else set()

    prev: list[tuple[int, Path]] = []
    for c in cards:
        if not isinstance(c, dict):
            continue
        idx = int(c.get("index") or 0)
        if idx <= 0 or idx >= for_index:
            continue
        if not card_is_ready(c):
            continue
        # 空镜本镜：不要历史人物参考
        if not cur_cast and scene:
            continue
        if cur_cast and names:
            prev_cast = set(_names_mentioned_in_scene(_card_scene_text(c), names))
            if not (cur_cast & prev_cast):
                continue
        path = _card_raw_path(work_id, c)
        if path is not None:
            prev.append((idx, path))
    prev.sort(key=lambda x: x[0])
    hist_budget = max(0, min(int(max_history), int(max_refs) - len(refs)))
    if hist_budget and prev:
        refs.extend(p for _, p in prev[-hist_budget:])
    if len(refs) > max_refs:
        refs = refs[:max_refs]
    return refs


def _ref_paths(work_id: int, cards: list[dict]) -> list[Path]:
    """组图批次兜底：不带历史分镜，避免跨镜 bleed。"""
    return collect_ref_paths(work_id, cards, for_index=10**9, max_history=0)


def _commit_if_current(db: Session, work_id: int, run_token: str) -> bool:
    if not is_current_run(work_id, run_token):
        logger.warning("stale worker skip commit work=%s token=%s", work_id, run_token[:8])
        return False
    db.commit()
    return True


async def run_generate_story(work_id: int) -> None:
    db = SessionLocal()
    run_token = begin_run(work_id)
    try:
        # 取消标记由路由在「新开任务」时 clear；此处只检查，避免抹掉用户刚点的取消
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        _touch(work, status="story_generating", progress="正在生成故事…")
        if not _commit_if_current(db, work_id, run_token):
            return
        _ensure_not_cancelled(work_id)

        result = await generate_story(
            work.inspiration or "",
            freeform=(work.source or "") == "random",
        )
        _ensure_not_cancelled(work_id)
        work = db.get(Work, work_id)
        if not work:
            return
        work.title = result["title"]
        work.story = result["story"]
        work.hook = str(result.get("hook") or "")[:300]
        work.set_topics(result.get("topics") or [])
        _touch(work, status="story_ready", progress="故事已生成，请审核")
        _commit_if_current(db, work_id, run_token)
    except JobCancelled:
        logger.info("generate story cancelled id=%s", work_id)
        work = db.get(Work, work_id)
        if work and is_current_run(work_id, run_token):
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
        if work and is_current_run(work_id, run_token):
            _touch(work, status="story_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id, run_token=run_token)
        clear_run_token(work_id, run_token)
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


def _prev_render_dir(work_id: int) -> Path:
    return cards_dir(work_id) / "_prev_render"


def _stash_scene_card_images(work_id: int) -> Path | None:
    """出图前把旧分镜成片挪到备份目录；定妆保留。成功后可删备份，全失败可恢复。"""
    cdir = cards_dir(work_id)
    if not cdir.is_dir():
        return None
    bak = _prev_render_dir(work_id)
    if bak.exists():
        shutil.rmtree(bak, ignore_errors=True)
    moved = 0
    bak.mkdir(parents=True, exist_ok=True)
    for p in list(cdir.iterdir()):
        if not p.is_file():
            continue
        if p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        name = p.name.lower()
        if name.startswith("lookbook") or name.startswith("_"):
            continue
        try:
            shutil.move(str(p), str(bak / p.name))
            moved += 1
        except OSError:
            logger.warning("stash move failed %s", p)
    if moved == 0:
        shutil.rmtree(bak, ignore_errors=True)
        return None
    logger.info("stashed %s scene images work=%s → %s", moved, work_id, bak)
    return bak


def _restore_scene_card_images(work_id: int) -> int:
    bak = _prev_render_dir(work_id)
    if not bak.is_dir():
        return 0
    cdir = cards_dir(work_id)
    cdir.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in list(bak.iterdir()):
        if not p.is_file():
            continue
        dest = cdir / p.name
        try:
            if dest.exists():
                dest.unlink()
            shutil.move(str(p), str(dest))
            n += 1
        except OSError:
            logger.warning("restore move failed %s", p)
    shutil.rmtree(bak, ignore_errors=True)
    logger.info("restored %s scene images work=%s", n, work_id)
    return n


def _discard_stashed_scene_images(work_id: int) -> None:
    bak = _prev_render_dir(work_id)
    if bak.exists():
        shutil.rmtree(bak, ignore_errors=True)


def _lookbook_prompt(characters: str) -> str:
    from .prompts import BASE_STYLE_PROMPT, NEGATIVE_PROMPT

    chars = (characters or "").strip() or "保持故事主要人物外貌一致"
    n = max(1, len(_character_names(chars)))
    return (
        f"{BASE_STYLE_PROMPT}\n\n"
        "绘本角色定妆设定图（character lookbook / 外貌身份证）。"
        "浅色干净中性背景，左右横向一排站立，每人占独立格、间距清楚、不要重叠，"
        f"共 {n} 人按定妆串从左到右顺序排列；半身或全身，面部清晰可辨。"
        "服装发型年龄与定妆描述严格一致。"
        "不要剧情动作、不要办公室/会议室等故事场景、画面不要文字或旁白。"
        "此图仅供后续分镜借外貌，不是群戏构图。\n"
        f"人物外观设定（从左到右）：{chars}\n"
        "横向构图，宽大于高，适合裁切单人条。\n"
        f"负面约束：{NEGATIVE_PROMPT}"
    )


async def _generate_lookbook(work_id: int, characters: str) -> Path:
    dest = lookbook_raw_path(work_id)
    settings = get_settings()
    key = settings.image_api_key()
    if not key:
        raise image_gen.ImageGenError(
            "未配置 MAO88888_API_KEY（或当前渠道生图 Key），无法生成定妆图"
        )
    await image_gen.generate_image(
        "角色定妆设定图，横向一排站立",
        dest,
        characters=characters,
        action="从左到右并排站立展示半身",
        mood="中性、无剧情",
        composition="横向宽构图，浅色背景，人物清晰可辨，便于裁切",
        ref_image_paths=None,
        final_prompt_override=_lookbook_prompt(characters),
        size_override="1920x1080",
    )
    return dest


async def run_generate_cards(work_id: int, *, with_images: bool = True) -> None:
    """拆分镜；若 with_images 则先出定妆图并停在 lookbook_ready，等用户确认后再出分镜。"""
    db = SessionLocal()
    run_token = begin_run(work_id)
    try:
        work = db.get(Work, work_id)
        if not work:
            return
        _ensure_not_cancelled(work_id)
        status0 = "lookbook_generating" if with_images else "cards_generating"
        _touch(work, status=status0, progress="正在拆分镜…")
        if not _commit_if_current(db, work_id, run_token):
            return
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
        if not _commit_if_current(db, work_id, run_token):
            return

        if not with_images:
            _touch(work, status="cards_ready", progress="分镜文案已就绪（未出图）")
            _commit_if_current(db, work_id, run_token)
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
        _commit_if_current(db, work_id, run_token)
    except JobCancelled:
        logger.info("prepare lookbook cancelled id=%s", work_id)
        work = db.get(Work, work_id)
        if work and is_current_run(work_id, run_token):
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
        if work and is_current_run(work_id, run_token):
            _touch(work, status="lookbook_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id, run_token=run_token)
        clear_run_token(work_id, run_token)
        db.close()


async def run_regen_lookbook(work_id: int) -> None:
    """仅重画定妆图，保留已有分镜文案。"""
    db = SessionLocal()
    run_token = begin_run(work_id)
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
        _commit_if_current(db, work_id, run_token)
    except JobCancelled:
        work = db.get(Work, work_id)
        if work and is_current_run(work_id, run_token):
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
        if work and is_current_run(work_id, run_token):
            _touch(work, status="lookbook_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id, run_token=run_token)
        clear_run_token(work_id, run_token)
        db.close()


async def run_render_card_images(work_id: int) -> None:
    """定妆已确认：按定妆 + 滑动窗口参考逐张/组图出分镜。"""
    db = SessionLocal()
    run_token = begin_run(work_id)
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

        # 旧成片先备份再出图；全失败可回滚，有成功则丢弃备份
        _stash_scene_card_images(work_id)
        for c in cards:
            if isinstance(c, dict):
                c["status"] = "pending"
                c.pop("error", None)
                c.pop("image_path", None)
                c.pop("composed_path", None)
                c.pop("image_url", None)
        work.set_cards(cards)

        settings = get_settings()
        mode = settings.resolve_image_mode()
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
        if not _commit_if_current(db, work_id, run_token):
            return

        await _render_all_cards(db, work_id)
        if is_current_run(work_id, run_token):
            work = db.get(Work, work_id)
            cards_now = work.get_cards() if work else []
            if count_ready(cards_now) == 0:
                _restore_scene_card_images(work_id)
            else:
                _discard_stashed_scene_images(work_id)
    except JobCancelled:
        logger.info("render card images cancelled id=%s", work_id)
        work = db.get(Work, work_id)
        if work and is_current_run(work_id, run_token):
            cards = work.get_cards()
            ready = count_ready(cards)
            failed = count_failed(cards)
            total = len(cards)
            if ready == 0:
                _restore_scene_card_images(work_id)
            else:
                _discard_stashed_scene_images(work_id)
            # 未齐整一律 cards_failed，避免「待审」却缺图
            if ready > 0 and failed == 0 and ready >= total and total > 0:
                _touch(
                    work,
                    status="cards_ready",
                    progress=f"已取消（保留 {ready}/{total} 张）",
                    error="用户取消了出图；已保留已完成卡片（进行中请求可能仍计费）",
                )
            elif ready > 0:
                _touch(
                    work,
                    status="cards_failed",
                    progress=f"已取消（就绪 {ready}/{total}，未完成 {total - ready}）",
                    error="用户取消了出图；已保留已完成卡片（进行中请求可能仍计费）",
                )
            else:
                _touch(
                    work,
                    status="cards_failed",
                    progress="已取消（已尝试恢复上一组成片）",
                    error="用户取消了出图（进行中请求可能仍计费）",
                )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.exception("render card images failed id=%s", work_id)
        work = db.get(Work, work_id)
        if work and is_current_run(work_id, run_token):
            cards = work.get_cards()
            if count_ready(cards) == 0:
                _restore_scene_card_images(work_id)
            else:
                _discard_stashed_scene_images(work_id)
            _touch(work, status="cards_failed", progress="", error=str(exc))
            db.commit()
    finally:
        clear_cancel(work_id, run_token=run_token)
        clear_run_token(work_id, run_token)
        db.close()


async def _finalize_card_file(
    work_id: int,
    card: dict,
    raw_path: Path,
) -> dict:
    idx = int(card["index"])
    composed_path = cards_dir(work_id) / f"{idx:02d}.jpg"
    caption = str(card.get("caption") or "")
    # 方图/畸比例 raw 统一裁成 4:5 再压字
    image_gen.normalize_portrait_45(raw_path)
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
    # 定妆裁片（可空）+ 出场重叠的最近成功卡
    lb_refs = lookbook_refs_for_scene(work_id, characters, prompt)
    refs = collect_ref_paths(
        work_id,
        all_cards or [card],
        for_index=idx,
        lookbook_paths=lb_refs,
        characters=characters,
        scene=prompt,
    )

    key = settings.image_api_key()
    try:
        if not key:
            raise image_gen.ImageGenError("未配置生图 API Key，无法出图")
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
    mode = settings.resolve_image_mode()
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

        scenes = [_card_scene_text(c) for c in batch]
        dests = [cdir / f"{int(c['index']):02d}_raw.png" for c in batch]
        names = _character_names(characters)
        casts = [_names_mentioned_in_scene(s, names) for s in scenes]
        # 批次内出场集合不一致 → 退回逐张，避免共享错误定妆裁片
        if len(batch) > 1 and any(set(c) != set(casts[0]) for c in casts[1:]):
            for i, card in enumerate(batch):
                global_i = start + i
                cards[global_i] = await _render_one_card(
                    work_id, card, characters=characters, all_cards=cards
                )
            work = db.get(Work, work_id)
            if work:
                work.set_cards(cards)
                db.commit()
            continue

        first_scene = scenes[0]
        lb_refs = lookbook_refs_for_scene(work_id, characters, first_scene)
        refs = collect_ref_paths(
            work_id,
            cards,
            for_index=int(batch[0]["index"]),
            lookbook_paths=lb_refs,
            characters=characters,
            scene=first_scene,
            max_history=0,
        )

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
    pending = max(0, total - ready - failed)
    work = db.get(Work, work_id)
    if not work:
        return
    if failed or pending:
        # 失败或未完成 → cards_failed，避免「待审」却缺图
        msg = f"出图完成 {ready}/{total}"
        if failed:
            msg += f"，失败 {failed}"
        if pending:
            msg += f"，未完成 {pending}"
        msg += "，可单卡重画或整组重来"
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
    run_token = begin_run(work_id)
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
        clear_cancel(work_id, run_token=run_token)
        clear_run_token(work_id, run_token)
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
