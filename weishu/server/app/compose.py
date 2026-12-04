from __future__ import annotations

import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def _load_handwriting_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """优先手写/行楷感字体，贴近头条图文故事观感。"""
    candidates = [
        "C:/Windows/Fonts/STXINGKA.TTF",  # 华文行楷
        "C:/Windows/Fonts/STKAITI.TTF",  # 华文楷体
        "C:/Windows/Fonts/simkai.ttf",  # 楷体
        "C:/Windows/Fonts/SIMLI.TTF",  # 隶书
        "C:/Windows/Fonts/FZSTK.TTF",  # 方正舒体
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def compose_caption(
    src: Path,
    dest: Path,
    caption: str,
    *,
    max_chars_per_line: int = 15,
) -> Path:
    """上字下图：上方留白手写感旁白，下方放插画；字管情绪，图管停顿。"""
    img = Image.open(src).convert("RGB")
    iw, ih = img.size

    # 输出接近正方形，便于抖音/头条轮播
    canvas_w = max(iw, 1080)
    canvas_h = canvas_w
    text_ratio = 0.34
    text_area_h = int(canvas_h * text_ratio)
    img_area_h = canvas_h - text_area_h

    bg = (252, 250, 245)  # 微暖白底
    canvas = Image.new("RGB", (canvas_w, canvas_h), bg)
    draw = ImageDraw.Draw(canvas)

    # —— 排字 ——
    lines: list[str] = []
    for para in (caption or "").replace("\r", "").split("\n"):
        para = para.strip()
        if not para:
            continue
        lines.extend(textwrap.wrap(para, width=max_chars_per_line) or [para])
    if not lines:
        lines = [" "]

    # 字号随行数自适应，偏大、像手写标题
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

    # 测高，垂直居中于文字区
    block_h = line_h * len(lines) - line_gap
    y = max(28, (text_area_h - block_h) // 2)
    ink = (28, 24, 20)  # 近黑，略暖
    side_pad = int(canvas_w * 0.07)

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        # 略偏左，更像手写日记，不全居中死板
        x = side_pad if tw > canvas_w - side_pad * 2 else max(side_pad, (canvas_w - tw) // 2 - canvas_w // 40)
        x = max(side_pad // 2, min(x, canvas_w - tw - side_pad // 2))
        draw.text((x, y), line, font=font, fill=ink)
        y += line_h

    # —— 贴图：完整放入下半区，留白不裁切抢戏 ——
    scale = min(canvas_w / iw, img_area_h / ih)
    nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    ox = (canvas_w - nw) // 2
    oy = text_area_h + (img_area_h - nh) // 2
    canvas.paste(resized, (ox, oy))

    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, format="JPEG", quality=92)
    return dest
