from __future__ import annotations

import logging
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("weishu.compose")

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_LEADING_PUNCTUATION = set("，。、；：！？,.;:!?）》」』】])}…—")
_MARK_RE = re.compile(r"\*\*(.+?)\*\*")

# 样例：黑字 + 暗红关键词（可带下划线）+ 暖纸底
_INK = (28, 26, 24)
_ACCENT = (168, 48, 42)
_PAPER = (252, 247, 238)

# 无 **标记** 时自动标红：至少 2 字，避免「刀/灯」碎标；最长优先、互不重叠
_AUTO_KEYWORDS = sorted(
    {
        "切洋葱",
        "创可贴",
        "指甲盖",
        "还留着",
        "铁皮盒",
        "压岁钱",
        "语音",
        "电话",
        "水果",
        "盒子",
        "饼干",
        "柜子",
        "柜顶",
        "竹床",
        "门口",
        "门缝",
        "暖灯",
        "亮着",
        "手套",
        "围巾",
        "饭盒",
        "钥匙",
        "车票",
        "照片",
        "药箱",
        "甘蔗",
        "剩菜",
        "布鞋",
        "拖鞋",
        "枕头",
        "阳台",
        "院子",
        "苹果",
        "工位",
        "书包",
        "洋葱",
        "菜刀",
        "药瓶",
    },
    key=len,
    reverse=True,
)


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
    """优先项目内手写/楷体；找不到可用字体直接报错，避免画出横线残影。"""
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


def strip_caption_marks(text: str) -> str:
    """去掉 **关键词** 标记，得到纯旁白。"""
    return _MARK_RE.sub(r"\1", text or "")


def parse_caption_spans(text: str) -> list[tuple[str, bool]]:
    """解析旁白为 (片段, 是否标红) 列表。"""
    raw = text or ""
    spans: list[tuple[str, bool]] = []
    pos = 0
    for m in _MARK_RE.finditer(raw):
        if m.start() > pos:
            spans.append((raw[pos : m.start()], False))
        spans.append((m.group(1), True))
        pos = m.end()
    if pos < len(raw):
        spans.append((raw[pos:], False))
    if not spans:
        spans = [("", False)]
    return spans


def ensure_caption_marks(text: str, *, max_hits: int = 3) -> str:
    """
    若已有 **标记** 则原样返回；否则按物件词库自动包 1～max_hits 处。
    旧卡补压旁白时也能有暗红关键词。
    """
    raw = (text or "").strip()
    if not raw:
        return raw
    if "**" in raw:
        return raw
    occupied = [False] * len(raw)
    hits: list[tuple[int, int]] = []
    for kw in _AUTO_KEYWORDS:
        if len(kw) < 2:
            continue
        if len(hits) >= max_hits:
            break
        start = 0
        while True:
            i = raw.find(kw, start)
            if i < 0:
                break
            j = i + len(kw)
            if not any(occupied[i:j]):
                hits.append((i, j))
                for k in range(i, j):
                    occupied[k] = True
                break
            start = i + 1
    if not hits:
        return raw
    hits.sort()
    out: list[str] = []
    cursor = 0
    for i, j in hits:
        out.append(raw[cursor:i])
        out.append(f"**{raw[i:j]}**")
        cursor = j
    out.append(raw[cursor:])
    return "".join(out)


def _plain_and_flags(text: str) -> tuple[str, list[bool]]:
    plain_parts: list[str] = []
    flags: list[bool] = []
    for seg, hi in parse_caption_spans(text):
        plain_parts.append(seg)
        flags.extend([hi] * len(seg))
    return "".join(plain_parts), flags


def _trim_line_flags(line: str, lf: list[bool]) -> tuple[str, list[bool]]:
    while line.startswith((" ", "\t")):
        line = line[1:]
        lf = lf[1:]
    while line.endswith((" ", "\t")):
        line = line[:-1]
        lf = lf[:-1]
    return line, lf


def _wrap_caption_flags(
    plain: str,
    flags: list[bool],
    max_chars_per_line: int,
) -> list[tuple[str, list[bool]]]:
    """按字数换行，保留每字是否标红；行首标点粘回上一行。"""
    if len(flags) < len(plain):
        flags = list(flags) + [False] * (len(plain) - len(flags))

    lines: list[tuple[str, list[bool]]] = []
    buf = ""
    buf_f: list[bool] = []
    i = 0
    n = len(plain)
    while i < n:
        ch = plain[i]
        fl = flags[i]
        if ch == "\n":
            line, lf = _trim_line_flags(buf, buf_f)
            if line:
                lines.append((line, lf))
            buf, buf_f = "", []
            i += 1
            continue
        buf += ch
        buf_f.append(fl)
        if len(buf) >= max_chars_per_line:
            cut = len(buf)
            for j in range(len(buf) - 1, max(0, len(buf) - 6), -1):
                if buf[j] in "，。、；：！？,.;:!?…— ":
                    cut = j + 1
                    break
            lines.append((buf[:cut], buf_f[:cut]))
            buf = buf[cut:]
            buf_f = buf_f[cut:]
        i += 1
    line, lf = _trim_line_flags(buf, buf_f)
    if line:
        lines.append((line, lf))

    fixed: list[tuple[str, list[bool]]] = []
    for line, lf in lines:
        line, lf = _trim_line_flags(line, lf)
        if not line:
            continue
        if fixed and line[0] in _LEADING_PUNCTUATION:
            prev_t, prev_f = fixed[-1]
            fixed[-1] = (prev_t + line[0], prev_f + [lf[0]])
            line, lf = _trim_line_flags(line[1:], lf[1:])
            if not line:
                continue
        fixed.append((line, lf))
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


def _draw_line_spans(
    draw: ImageDraw.ImageDraw,
    *,
    x: int,
    y: int,
    line: str,
    flags: list[bool],
    font: ImageFont.FreeTypeFont,
    font_size: int,
) -> None:
    """按字分色绘制一行；标红片段加暗红下划线。"""
    cx = x
    i = 0
    n = len(line)
    underline_w = max(2, font_size // 20)
    while i < n:
        hi = flags[i] if i < len(flags) else False
        j = i + 1
        while j < n and (flags[j] if j < len(flags) else False) == hi:
            j += 1
        seg = line[i:j]
        fill = _ACCENT if hi else _INK
        draw.text((cx, y), seg, font=font, fill=fill)
        if hi and seg.strip():
            bbox = draw.textbbox((cx, y), seg, font=font)
            uy = bbox[3] + max(1, font_size // 28)
            draw.line((bbox[0], uy, bbox[2], uy), fill=_ACCENT, width=underline_w)
        cx = draw.textbbox((cx, y), seg, font=font)[2]
        i = j


def compose_caption(
    src: Path,
    dest: Path,
    caption: str,
    *,
    max_chars_per_line: int = 13,
) -> Path:
    """上字下图：上方旁白（黑字+暗红关键词），下方插画。暖纸底，无横线残影。"""
    img = Image.open(src).convert("RGB")
    iw, ih = img.size

    canvas_w = 1080
    canvas_h = 1350
    canvas = Image.new("RGB", (canvas_w, canvas_h), _PAPER)
    draw = ImageDraw.Draw(canvas)

    text = (caption or "").replace("\r", "").strip()
    if text in {"-", "--", "---", "—", "——", "…", "...", "……"}:
        text = ""
    text = ensure_caption_marks(text)

    plain, flags = _plain_and_flags(text)
    wrapped = _wrap_caption_flags(plain, flags, max_chars_per_line) if plain.strip() else []
    text_area_h = 0
    if wrapped:
        line_texts = [t for t, _ in wrapped]
        font, font_size, line_gap, text_area_h = _layout_caption(
            line_texts,
            canvas_w=canvas_w,
            draw=draw,
        )
        line_h = font.size + line_gap
        block_h = line_h * len(wrapped) - line_gap
        y = max(24, (text_area_h - block_h) // 2)
        side_pad = int(canvas_w * 0.085)

        for line, lf in wrapped:
            _draw_line_spans(
                draw,
                x=side_pad,
                y=y,
                line=line,
                flags=lf,
                font=font,
                font_size=font_size,
            )
            y += line_h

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
    """仅重压字，不重新出图；顺带把方图 raw 裁成 4:5。"""
    # 延迟导入，避免 compose ↔ image_gen 环依赖
    from .image_gen import normalize_portrait_45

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
        normalize_portrait_45(raw)
        compose_caption(raw, composed, caption)
        card["composed_path"] = f"cards/{idx:02d}.jpg"
        card["image_url"] = f"/media/works/{work_id}/cards/{idx:02d}.jpg"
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
