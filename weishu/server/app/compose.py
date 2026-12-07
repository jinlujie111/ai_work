from __future__ import annotations

import logging
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("weishu.compose")

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"


def _font_renders_cjk(font: ImageFont.ImageFont) -> bool:
    img = Image.new("L", (420, 96), 255)
    draw = ImageDraw.Draw(img)
    draw.text((8, 16), "中文旁白测试", font=font, fill=0)
    dark = sum(1 for px in img.getdata() if px < 200)
    return dark > 80


def _load_handwriting_font(size: int) -> ImageFont.FreeTypeFont:
    """优先项目内黑体，保证中文压字；找不到可用字体直接报错，避免画出横线残影。"""
    candidates = [
        str(_FONTS_DIR / "simhei.ttf"),
        str(_FONTS_DIR / "msyh.ttc"),
        str(_FONTS_DIR / "NotoSansSC-Regular.otf"),
        str(_FONTS_DIR / "NotoSansCJKsc-Regular.otf"),
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/STKAITI.TTF",
        "C:/Windows/Fonts/simkai.ttf",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for path in candidates:
        try:
            if not Path(path).exists():
                continue
            font = ImageFont.truetype(path, size)
            if _font_renders_cjk(font):
                return font
            logger.warning("font cannot render CJK, skip: %s", path)
        except OSError as exc:
            logger.warning("font load failed %s: %s", path, exc)
    raise RuntimeError(
        f"未找到可用中文字体，无法压旁白。请将 simhei.ttf 放到 {_FONTS_DIR}"
    )


def compose_caption(
    src: Path,
    dest: Path,
    caption: str,
    *,
    max_chars_per_line: int = 14,
) -> Path:
    """上字下图：上方旁白，下方插画。禁止在文字区留下横线残影。"""
    img = Image.open(src).convert("RGB")
    iw, ih = img.size

    canvas_w = max(iw, 1080)
    canvas_h = max(int(canvas_w * 1.25), 1350)
    text_ratio = 0.28
    text_area_h = int(canvas_h * text_ratio)
    img_area_h = canvas_h - text_area_h

    bg = (252, 250, 245)
    canvas = Image.new("RGB", (canvas_w, canvas_h), bg)
    draw = ImageDraw.Draw(canvas)

    text = (caption or "").replace("\r", "").strip()
    # 清掉无意义占位，避免压出「--」「——」一类残影
    if text in {"-", "--", "---", "—", "——", "…", "...", "……"}:
        text = ""

    lines: list[str] = []
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        lines.extend(textwrap.wrap(para, width=max_chars_per_line) or [para])

    if lines:
        n = len(lines)
        if n <= 2:
            font_size = max(44, canvas_w // 17)
        elif n <= 4:
            font_size = max(38, canvas_w // 19)
        else:
            font_size = max(32, canvas_w // 22)
        font = _load_handwriting_font(font_size)
        line_gap = int(font_size * 0.38)
        line_h = font_size + line_gap
        block_h = line_h * len(lines) - line_gap
        y = max(36, (text_area_h - block_h) // 2)
        ink = (28, 24, 20)
        side_pad = int(canvas_w * 0.08)

        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
            x = max(side_pad, (canvas_w - tw) // 2)
            draw.text((x, y), line, font=font, fill=ink)
            y += line_h

    # 插画完整放入下半区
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
    done = 0
    for card in cards:
        if not isinstance(card, dict):
            continue
        idx = int(card.get("index") or 0)
        raw = cdir / f"{idx:02d}_raw.png"
        if not raw.exists():
            out.append(card)
            continue
        composed = cdir / f"{idx:02d}.jpg"
        caption = str(card.get("caption") or "")
        compose_caption(raw, composed, caption)
        card["composed_path"] = f"cards/{idx:02d}.jpg"
        card["image_url"] = f"/media/works/{work_id}/cards/{idx:02d}.jpg"
        card["status"] = "ready"
        done += 1
        out.append(card)
    if done == 0:
        raise ValueError("没有底图可压字（卡片 raw 文件不存在），请先完成出图")
    return out
