from __future__ import annotations

import logging
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("weishu.compose")

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"


def _load_handwriting_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """优先项目内字体，再系统手写/黑体，保证中文压字在 Linux 也能出。"""
    candidates = [
        str(_FONTS_DIR / "simhei.ttf"),
        str(_FONTS_DIR / "msyh.ttc"),
        str(_FONTS_DIR / "NotoSansSC-Regular.otf"),
        str(_FONTS_DIR / "NotoSansCJKsc-Regular.otf"),
        "C:/Windows/Fonts/STXINGKA.TTF",
        "C:/Windows/Fonts/STKAITI.TTF",
        "C:/Windows/Fonts/simkai.ttf",
        "C:/Windows/Fonts/SIMLI.TTF",
        "C:/Windows/Fonts/FZSTK.TTF",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for path in candidates:
        try:
            if not Path(path).exists():
                continue
            font = ImageFont.truetype(path, size)
            # 抽样确认能画中文，避免落到 default bitmap 字体导致空白/方框
            probe = Image.new("RGB", (64, 64), (255, 255, 255))
            draw = ImageDraw.Draw(probe)
            draw.text((2, 2), "字", font=font, fill=(0, 0, 0))
            if probe.getbbox() is not None:
                return font
        except OSError:
            continue
    logger.error("no usable CJK font found; caption will be blank. put simhei.ttf under %s", _FONTS_DIR)
    return ImageFont.load_default()


def compose_caption(
    src: Path,
    dest: Path,
    caption: str,
    *,
    max_chars_per_line: int = 15,
) -> Path:
    """上字下图：上方留白旁白，下方放插画；字管情绪，图管停顿。"""
    img = Image.open(src).convert("RGB")
    iw, ih = img.size

    # 输出接近 4:5 竖图画幅（1080x1350），文字区在上
    canvas_w = max(iw, 1080)
    canvas_h = max(int(canvas_w * 1.25), 1350)
    text_ratio = 0.28
    text_area_h = int(canvas_h * text_ratio)
    img_area_h = canvas_h - text_area_h

    bg = (252, 250, 245)  # 微暖白底
    canvas = Image.new("RGB", (canvas_w, canvas_h), bg)
    draw = ImageDraw.Draw(canvas)

    lines: list[str] = []
    for para in (caption or "").replace("\r", "").split("\n"):
        para = para.strip()
        if not para:
            continue
        lines.extend(textwrap.wrap(para, width=max_chars_per_line) or [para])
    if not lines:
        lines = ["（暂无旁白）"]

    n = len(lines)
    if n <= 2:
        font_size = max(42, canvas_w // 18)
    elif n <= 4:
        font_size = max(36, canvas_w // 20)
    else:
        font_size = max(30, canvas_w // 24)
    font = _load_handwriting_font(font_size)
    line_gap = int(font_size * 0.42)
    line_h = font_size + line_gap

    block_h = line_h * len(lines) - line_gap
    y = max(28, (text_area_h - block_h) // 2)
    ink = (28, 24, 20)
    side_pad = int(canvas_w * 0.07)

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        x = side_pad if tw > canvas_w - side_pad * 2 else max(side_pad, (canvas_w - tw) // 2 - canvas_w // 40)
        x = max(side_pad // 2, min(x, canvas_w - tw - side_pad // 2))
        draw.text((x, y), line, font=font, fill=ink)
        y += line_h

    scale = min(canvas_w / iw, img_area_h / ih)
    nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    ox = (canvas_w - nw) // 2
    oy = text_area_h + (img_area_h - nh) // 2
    canvas.paste(resized, (ox, oy))

    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, format="JPEG", quality=92)
    return dest


def recompose_work_cards(work_id: int, cards: list[dict], work_root: Path) -> list[dict]:
    """仅重压字，不重新出图。"""
    cdir = work_root / "cards"
    out: list[dict] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        idx = int(card.get("index") or 0)
        raw = cdir / f"{idx:02d}_raw.png"
        if not raw.exists():
            # 兼容只有成品图的情况：跳过
            out.append(card)
            continue
        composed = cdir / f"{idx:02d}.jpg"
        caption = str(card.get("caption") or "")
        compose_caption(raw, composed, caption)
        card["composed_path"] = f"cards/{idx:02d}.jpg"
        card["image_url"] = f"/media/works/{work_id}/cards/{idx:02d}.jpg"
        if card.get("status") in {"ready", "text_ready", "failed"} or card.get("image_url"):
            card["status"] = "ready"
        out.append(card)
    return out
