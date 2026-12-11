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

本包已按顺序排好图片。请在手机上打开抖音 / 今日头条 App，手动确认发布。

## 通用准备

1. 在微述 H5 点「复制标题」「复制正文」（或从本包 `meta.json` 读取）。
2. 确认图片顺序：`01.jpg` → `NN.jpg`。
3. 若平台要求，勾选「AI 生成」声明（文案见 meta.ai_disclosure）。

## 抖音（图文）

1. 打开抖音 → 发布 → 选择「图文」。
2. 按序号多选上传本目录全部 JPG。
3. 粘贴标题与正文；可加话题（meta.topics）。
4. 预览无误后点发布。

## 今日头条（微头条 · 手机推荐）

1. 微述 H5 点「一键复制头条文案」。
2. 点「分享/保存图片」存到相册（或长按缩略图逐张保存，保持 01→末张顺序）。
3. 打开今日头条 App → 发微头条。
4. 从相册按序号多选图片，粘贴刚才的文案。
5. 如需勾选 AI 声明请勾选；预览后发布。

## 注意

- 本工具不自动登录、不模拟点击，避免封号。
- 同一组素材建议抖音与头条错开时段，文案可微调一句避免完全重复判定。
"""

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
    for card in cards:
        if not isinstance(card, dict):
            continue
        idx = int(card.get("index") or 0)
        if str(card.get("status") or "") == "failed":
            failed_indices.append(idx)
            # 失败卡不打进 ZIP，避免旧图冒充成片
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
        dest = publish / f"{idx:02d}.jpg"
        dest.write_bytes(src.read_bytes())
        copied += 1
        included_indices.append(idx)

    expected = len([c for c in cards if isinstance(c, dict)])
    warning = ""
    if missing_indices or failed_indices or copied < expected:
        warning = (
            f"发布包仅含 {copied}/{expected} 张。"
            f"缺失序号={missing_indices or []}；失败序号={failed_indices or []}（未打包）。"
            "请单卡重画或补压旁白后再打包。"
        )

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
