from __future__ import annotations

import json
import logging
import os
import threading
import zipfile
from pathlib import Path

from .compose import strip_caption_marks
from .config import WORKS_DIR
from .models import Work

logger = logging.getLogger("weishu.publish")


def _plain_caption(caption: object) -> str:
    return strip_caption_marks(str(caption or "")).strip()

PUBLISH_README = """# 微述发文步骤（半自动）

本包图片顺序：**01 = 封面（末卡共鸣问）**，其后按故事 第1张→倒数第2张。
请在手机上打开抖音 / 今日头条 App，手动确认发布。

## 通用准备

1. 在微述 H5 点「复制标题」「复制正文」（或从本包 `meta.json` 读取）。
2. 确认图片顺序：`01.jpg`（封面/末问）→ `02.jpg`（故事第1张）→ … → 末张。
3. 若平台要求，勾选「AI 生成」声明（文案见 meta.ai_disclosure）。

## 抖音（图文）

1. 打开抖音 → 发布 → 选择「图文」。
2. 按序号多选上传本目录全部 JPG（第 1 张会作封面，已是共鸣问末卡）。
3. 粘贴标题与正文；可加话题（meta.topics）。
4. 预览无误后点发布。

## 今日头条（微头条 · 手机推荐）

1. 微述 H5 点「一键复制头条文案」。
2. 点「一键导出全部」存到相册（顺序同 ZIP：封面末问在前）。
3. 打开今日头条 App → 发微头条。
4. 从相册按序号多选图片，粘贴刚才的文案。
5. 如需勾选 AI 声明请勾选；预览后发布。

## 注意

- 本工具不自动登录、不模拟点击，避免封号。
- 同一组素材建议抖音与头条错开时段，文案可微调一句避免完全重复判定。
"""


def cover_first_card_order(cards: list) -> list[dict]:
    """发布/导出顺序：末卡（共鸣问）作封面排第一，再故事 1→n-1。"""
    ready: list[dict] = []
    for card in cards or []:
        if not isinstance(card, dict):
            continue
        if str(card.get("status") or "") == "failed":
            continue
        ready.append(card)
    if len(ready) <= 1:
        return ready
    last = ready[-1]
    return [last] + ready[:-1]

_locks_guard = threading.Lock()
_work_locks: dict[int, threading.Lock] = {}


def _lock_for(work_id: int) -> threading.Lock:
    with _locks_guard:
        lock = _work_locks.get(work_id)
        if lock is None:
            lock = threading.Lock()
            _work_locks[work_id] = lock
        return lock


def work_dir(work_id: int) -> Path:
    path = WORKS_DIR / str(work_id)
    path.mkdir(parents=True, exist_ok=True)
    return path


def cards_dir(work_id: int) -> Path:
    path = work_dir(work_id) / "cards"
    path.mkdir(parents=True, exist_ok=True)
    return path


def build_publish_zip(work: Work) -> Path:
    """按 work_id 加锁；ZIP 先写临时文件再替换，避免读到半成品。失败卡不打入包内。"""
    with _lock_for(work.id):
        return _build_publish_zip_locked(work)


def _build_publish_zip_locked(work: Work) -> Path:
    root = work_dir(work.id)
    publish = root / "publish"
    publish.mkdir(parents=True, exist_ok=True)

    for old in publish.glob("*.jpg"):
        old.unlink(missing_ok=True)

    cards = work.get_cards()
    copied = 0
    included_indices: list[int] = []
    missing_indices: list[int] = []
    failed_indices: list[int] = []
    export_order: list[int] = []
    story_indices = [
        int(c.get("index") or 0)
        for c in cards
        if isinstance(c, dict) and str(c.get("status") or "") != "failed"
    ]
    for card in cards:
        if not isinstance(card, dict):
            continue
        idx = int(card.get("index") or 0)
        if str(card.get("status") or "") == "failed":
            failed_indices.append(idx)
            continue
        src_name = card.get("composed_path") or card.get("image_path")
        if not src_name:
            missing_indices.append(idx)
            continue
        src = Path(src_name)
        if not src.is_absolute():
            src = root / src_name
        if not src.exists():
            alt = cards_dir(work.id) / Path(src_name).name
            if alt.exists():
                src = alt
            else:
                missing_indices.append(idx)
                continue
        # 暂存为 story_{index}.jpg，稍后按封面优先重命名
        dest = publish / f"_story_{idx:02d}.jpg"
        dest.write_bytes(src.read_bytes())
        copied += 1
        included_indices.append(idx)

    # 01=末卡封面，其后故事 1→n-1
    ordered = cover_first_card_order(
        [c for c in cards if isinstance(c, dict) and int(c.get("index") or 0) in included_indices]
    )
    seq = 0
    for card in ordered:
        idx = int(card.get("index") or 0)
        src = publish / f"_story_{idx:02d}.jpg"
        if not src.exists():
            continue
        seq += 1
        final = publish / f"{seq:02d}.jpg"
        final.write_bytes(src.read_bytes())
        export_order.append(idx)
        src.unlink(missing_ok=True)
    for leftover in publish.glob("_story_*.jpg"):
        leftover.unlink(missing_ok=True)

    expected = len([c for c in cards if isinstance(c, dict)])
    warning = ""
    if missing_indices or failed_indices or copied < expected:
        warning = (
            f"发布包仅含 {copied}/{expected} 张。"
            f"缺失序号={missing_indices or []}；失败序号={failed_indices or []}（未打包）。"
            "请单卡重画或补压旁白后再打包。"
        )

    cover_story_index = export_order[0] if export_order else None
    meta = {
        "id": work.id,
        "title": work.title,
        "story": work.story,
        "topics": work.get_topics(),
        "inspiration": work.inspiration,
        "card_count": copied,
        "card_count_expected": expected,
        "included_indices": included_indices,
        "missing_indices": missing_indices,
        "failed_indices": failed_indices,
        "export_order_story_indices": export_order,
        "cover_story_index": cover_story_index,
        "cover_note": "01.jpg 为末卡共鸣问（作封面）；其后为故事第1张起",
        "story_indices": story_indices,
        "warning": warning,
        "ai_disclosure": "本内容含 AI 辅助生成的文案与插画，请按平台要求声明。",
        "caption_join": "\n\n".join(
            _plain_caption(c.get("caption")) for c in cards if c.get("caption")
        ),
    }
    (publish / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (publish / "README_发文步骤.md").write_text(PUBLISH_README, encoding="utf-8")

    zip_path = root / "publish.zip"
    tmp_path = root / f"publish.zip.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for f in sorted(publish.iterdir()):
                zf.write(f, arcname=f.name)
        os.replace(tmp_path, zip_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                logger.warning("failed to remove temp zip %s", tmp_path)
    return zip_path
