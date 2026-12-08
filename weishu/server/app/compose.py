from __future__ import annotations

import logging
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("weishu.compose")

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_LEADING_PUNCTUATION = set("，。、；：！？,.;:!?）》」』】])}…—")


def _font_renders_cjk(font: ImageFont.ImageFont) -> bool:
    img = Image.new("L", (420, 96), 255)
    draw = ImageDraw.Draw(img)
    draw.text((8, 16), "中文旁白测试", font=font, fill=0)
    dark = sum(1 for px in img.getdata() if px < 200)
    return dark > 80


def load_cjk_font(size: int) -> ImageFont.FreeTypeFont:
    """对外：加载可用中文字体（项目内优先）。"""
    return _load_handwriting_font(size)


def _load_handwriting_font(size: int) -> ImageFont.FreeTypeFont:
    """优先项目内手写体；找不到可用字体直接报错，避免画出横线残影。"""
    candidates = [
        str(_FONTS_DIR / "LXGWWenKai-Regular.ttf"),
        str(_FONTS_DIR / "LXGWWenKai-Medium.ttf"),
        str(_FONTS_DIR / "MaShanZheng-Regular.ttf"),
        str(_FONTS_DIR / "ZhiMangXing-Regular.ttf"),
        str(_FONTS_DIR / "LongCang-Regular.ttf"),
        str(_FONTS_DIR / "simkai.ttf"),
        str(_FONTS_DIR / "simhei.ttf"),
        str(_FONTS_DIR / "NotoSansSC-Regular.otf"),
        str(_FONTS_DIR / "NotoSansCJKsc-Regular.otf"),
        "C:/Windows/Fonts/simkai.ttf",
        "C:/Windows/Fonts/STKAITI.TTF",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/msyh.ttc",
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
        f"未找到可用中文字体，无法压旁白。请将 LXGWWenKai-Regular.ttf 放到 {_FONTS_DIR}"
    )


def _wrap_caption(text: str, max_chars_per_line: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            continue
        lines.extend(
            textwrap.wrap(
                para,
                width=max_chars_per_line,
                break_long_words=True,
                break_on_hyphens=False,
            )
            or [para]
        )

    fixed: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if fixed and line[0] in _LEADING_PUNCTUATION:
            fixed[-1] += line[0]
            line = line[1:].lstrip()
            if not line:
                continue
        fixed.append(line)
    return fixed


def _layout_caption(
    lines: list[str],
    *,
    canvas_w: int,
    draw: ImageDraw.ImageDraw,
) -> tuple[ImageFont.FreeTypeFont, int, int, int]:
    """返回字体、字号、行距、文字区高度。"""
    count = len(lines)
    if count <= 2:
        font_size = 64
    elif count == 3:
        font_size = 58
    elif count == 4:
        font_size = 52
    elif count <= 6:
        font_size = 46
    else:
        font_size = 40

    side_pad = int(canvas_w * 0.085)
    max_text_w = canvas_w - side_pad * 2
    font = _load_handwriting_font(font_size)
    while font_size > 34:
        widest = max(draw.textbbox((0, 0), line, font=font)[2] for line in lines)
        if widest <= max_text_w:
            break
        font_size -= 2
        font = _load_handwriting_font(font_size)

    line_gap = int(font_size * 0.28)
    block_h = (font_size + line_gap) * count - line_gap
    pad_y = max(28, int(font_size * 0.5))
    text_area_h = min(max(block_h + pad_y * 2, 220), 360)
    return font, font_size, line_gap, text_area_h


def compose_caption(
    src: Path,
    dest: Path,
    caption: str,
    *,
    max_chars_per_line: int = 13,
) -> Path:
    """上字下图：上方旁白，下方插画。禁止在文字区留下横线残影。"""
    img = Image.open(src).convert("RGB")
    iw, ih = img.size

    canvas_w = 1080
    canvas_h = 1350
    bg = (255, 255, 255)
    canvas = Image.new("RGB", (canvas_w, canvas_h), bg)
    draw = ImageDraw.Draw(canvas)

    text = (caption or "").replace("\r", "").strip()
    # 清掉无意义占位，避免压出「--」「——」一类残影
    if text in {"-", "--", "---", "—", "——", "…", "...", "……"}:
        text = ""

    lines = _wrap_caption(text, max_chars_per_line)
    text_area_h = 0
    if lines:
        font, _font_size, line_gap, text_area_h = _layout_caption(
            lines,
            canvas_w=canvas_w,
            draw=draw,
        )
        line_h = font.size + line_gap
        block_h = line_h * len(lines) - line_gap
        y = max(24, (text_area_h - block_h) // 2)
        ink = (18, 18, 18)
        side_pad = int(canvas_w * 0.085)

        for line in lines:
            draw.text((side_pad, y), line, font=font, fill=ink)
            y += line_h

    # 插画完整放入下半区
    img_area_h = canvas_h - text_area_h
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
        # 补压旁白不得把失败卡「复活」成 ready
        if str(card.get("status") or "") == "failed":
            card["status"] = "failed"
        else:
            card["status"] = "ready"
            card.pop("error", None)
        done += 1
        out.append(card)
    if done == 0:
        raise ValueError("没有底图可压字（卡片 raw 文件不存在），请先完成出图")
    return out
