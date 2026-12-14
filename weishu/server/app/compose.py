from __future__ import annotations

import logging
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("weishu.compose")

_FONTS_DIR = Path(__file__).resolve().parent / "fonts"
_LEADING_PUNCTUATION = set("，。、；：！？,.;:!?）》」』】])}…—")
# 不宜落在行首的方位/后缀；断行时并入上一行
_STICKY_LINE_START = set("里上下中边面头尾着了过吗呢吧啊呀")
# 不宜落在行尾的介词/连动；尽量提前断开
_WEAK_LINE_END = set("往把被从在给向对和与并再又")
_SOFT_BREAK_AFTER = set("，。、；：！？,.;:!?…—的了着呢吗吧啊呀")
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
    """对外：加载霞鹜文楷（唯一旁白字体）。"""
    return _load_handwriting_font(size)


def _load_handwriting_font(size: int) -> ImageFont.FreeTypeFont:
    """只使用霞鹜文楷；缺文件或无法渲染中文直接报错，禁止回退到其它字体。"""
    candidates = [
        _FONTS_DIR / "LXGWWenKai-Regular.ttf",
        _FONTS_DIR / "LXGWWenKai-Medium.ttf",
    ]
    last_err: Exception | None = None
    for path in candidates:
        try:
            if not path.exists():
                continue
            font = ImageFont.truetype(str(path), size)
            if _font_renders_cjk(font):
                return font
            logger.warning("霞鹜文楷无法渲染中文，skip: %s", path)
        except OSError as exc:
            last_err = exc
            logger.warning("霞鹜文楷加载失败 %s: %s", path, exc)
    detail = f"（{last_err}）" if last_err else ""
    raise RuntimeError(
        f"必须使用霞鹜文楷压旁白，未找到可用文件。请将 LXGWWenKai-Regular.ttf 放到 {_FONTS_DIR}{detail}"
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


def _pick_wrap_cut(buf: str, max_chars: int) -> int:
    """在接近行宽处选语义断点，避免「包/里」「往/我」这类拆法。"""
    hard = min(len(buf), max_chars)
    if hard <= 0:
        return len(buf)
    # 1) 标点 / 语气助词
    for j in range(hard - 1, max(0, hard - 8), -1):
        if buf[j] in _SOFT_BREAK_AFTER:
            return j + 1
    # 2) 方位收尾（包里 / 柜上）比卡在动词「塞」更自然
    for j in range(hard - 1, max(0, hard - 5), -1):
        if buf[j] in "里上下中":
            return j + 1
    cut = hard
    # 3) 行尾落在弱断开词上则再往前找
    while cut > max(1, hard - 4) and buf[cut - 1] in _WEAK_LINE_END:
        cut -= 1
    return max(1, cut)


def _wrap_caption_flags(
    plain: str,
    flags: list[bool],
    max_chars_per_line: int,
) -> list[tuple[str, list[bool]]]:
    """按字数换行，保留每字是否标红；语义断行 + 行首标点粘回上一行。"""
    if len(flags) < len(plain):
        flags = list(flags) + [False] * (len(plain) - len(flags))

    lines: list[tuple[str, list[bool]]] = []
    buf = ""
    buf_f: list[bool] = []
    i = 0
    n = len(plain)
    # 允许略超 1～2 字，把「里/上」粘在上一行
    soft_max = max_chars_per_line + 2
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
            # 若刚好卡在「包|里」，把后缀并进本行（不超过 soft_max）
            while (
                i + 1 < n
                and len(buf) < soft_max
                and plain[i + 1] in _STICKY_LINE_START
                and plain[i + 1] != "\n"
            ):
                i += 1
                buf += plain[i]
                buf_f.append(flags[i])
            cut = _pick_wrap_cut(buf, max_chars_per_line)
            # 切开后若下一行会以 sticky 开头，尽量再多吃
            while cut < len(buf) and cut < soft_max and buf[cut] in _STICKY_LINE_START:
                cut += 1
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
        # 行首 sticky 粘回上一行（如误断成「里塞…」）
        if fixed and line[0] in _STICKY_LINE_START:
            prev_t, prev_f = fixed[-1]
            if len(prev_t) < soft_max:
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
    canvas_h: int,
    draw: ImageDraw.ImageDraw,
) -> tuple[ImageFont.FreeTypeFont, int, int, int, int]:
    """返回字体、字号、行距、文字区高度、左右边距。文楷大字，字区约 1/3。"""
    count = len(lines)
    # 字区压到约 1/3：字号略收，行距仍透气
    if count <= 2:
        font_size = 96
    elif count == 3:
        font_size = 88
    elif count == 4:
        font_size = 80
    elif count <= 6:
        font_size = 70
    else:
        font_size = 60

    side_pad = int(canvas_w * 0.06)
    max_text_w = canvas_w - side_pad * 2
    font = _load_handwriting_font(font_size)
    # 先保证不超宽
    while font_size > 50:
        widest = max(draw.textbbox((0, 0), line, font=font)[2] for line in lines)
        if widest <= max_text_w:
            break
        font_size -= 2
        font = _load_handwriting_font(font_size)
    # 再适度放大，但别把字区撑破
    while font_size < 96:
        trial = font_size + 2
        trial_font = _load_handwriting_font(trial)
        widest = max(draw.textbbox((0, 0), line, font=trial_font)[2] for line in lines)
        if widest > max_text_w:
            break
        font_size = trial
        font = trial_font

    line_gap = int(font_size * 0.4)
    block_h = (font_size + line_gap) * count - line_gap
    pad_top = max(26, int(font_size * 0.26))
    pad_bottom = max(20, int(font_size * 0.2))
    need_h = block_h + pad_top + pad_bottom
    # 上区目标 ≤36%，给下半图更多高度
    text_area_h = min(max(need_h, 240), int(canvas_h * 0.36))
    if need_h > text_area_h and font_size > 50:
        while font_size > 50:
            line_gap = int(font_size * 0.36)
            block_h = (font_size + line_gap) * count - line_gap
            pad_top = max(22, int(font_size * 0.22))
            pad_bottom = max(16, int(font_size * 0.16))
            if block_h + pad_top + pad_bottom <= text_area_h:
                break
            font_size -= 2
            font = _load_handwriting_font(font_size)
        line_gap = int(font_size * 0.36)
        block_h = (font_size + line_gap) * count - line_gap
        pad_top = max(22, int(font_size * 0.22))
        pad_bottom = max(16, int(font_size * 0.16))
        text_area_h = min(max(block_h + pad_top + pad_bottom, 240), int(canvas_h * 0.36))
    return font, font_size, line_gap, text_area_h, side_pad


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


def _trim_illustration_margins(img: Image.Image) -> Image.Image:
    """裁掉四周纸色留白与外框线，让下半区 cover 后左右贴边。"""
    rgb = img.convert("RGB")
    w, h = rgb.size
    if w < 32 or h < 32:
        return rgb

    def _luma(px: tuple[int, int, int]) -> float:
        return (px[0] + px[1] + px[2]) / 3.0

    # 全列/行统计深色占比（不要只采 step 网格，否则奇数边框线会被漏掉）
    sample = 2
    col_dark = [0.0] * w
    row_dark = [0.0] * h
    col_n = max(1, (h + sample - 1) // sample)
    row_n = max(1, (w + sample - 1) // sample)
    for y in range(0, h, sample):
        for x in range(w):
            if _luma(rgb.getpixel((x, y))) < 95:
                col_dark[x] += 1.0
    for x in range(0, w, sample):
        for y in range(h):
            if _luma(rgb.getpixel((x, y))) < 95:
                row_dark[y] += 1.0
    for x in range(w):
        col_dark[x] /= col_n
    for y in range(h):
        row_dark[y] /= row_n

    def _skip_border_cluster(
        dens: list[float],
        *,
        start_thresh: float,
        keep_thresh: float,
        reverse: bool = False,
        max_span: int,
        gap: int,
    ) -> int | None:
        """找到外框深线，并跳过紧贴的双层/三重描边，落到画内。"""
        n = len(dens)
        idxs = range(n - 1, -1, -1) if reverse else range(n)
        start = None
        for i in idxs:
            if dens[i] >= start_thresh:
                start = i
                break
        if start is None:
            return None
        i = start
        span = 0
        while 0 <= i < n and span < max_span:
            if dens[i] >= keep_thresh:
                i = i - 1 if reverse else i + 1
                span += 1
                continue
            look = 0
            j = i
            found = False
            while 0 <= j < n and look < gap:
                if dens[j] >= keep_thresh:
                    found = True
                    break
                j = j - 1 if reverse else j + 1
                look += 1
            if not found:
                break
            i = j
            span += look
        if reverse:
            return max(0, i)
        return min(n - 1, i)

    # 外框通常很窄；限制吞边宽度，避免把门洞竖线裁掉
    edge_span = max(16, min(w, h) // 36)
    edge_gap = max(3, min(w, h) // 160)
    left = _skip_border_cluster(
        col_dark,
        start_thresh=0.28,
        keep_thresh=0.14,
        reverse=False,
        max_span=edge_span,
        gap=edge_gap,
    )
    right = _skip_border_cluster(
        col_dark,
        start_thresh=0.28,
        keep_thresh=0.14,
        reverse=True,
        max_span=edge_span,
        gap=edge_gap,
    )
    top = _skip_border_cluster(
        row_dark,
        start_thresh=0.16,
        keep_thresh=0.12,
        reverse=False,
        max_span=edge_span,
        gap=edge_gap,
    )
    bottom = _skip_border_cluster(
        row_dark,
        start_thresh=0.16,
        keep_thresh=0.12,
        reverse=True,
        max_span=edge_span,
        gap=edge_gap,
    )

    # 回退：非纸色密度（无清晰外框时）
    if left is None or right is None or top is None or bottom is None or right - left < w * 0.35:
        corners = [
            rgb.getpixel((2, 2)),
            rgb.getpixel((w - 3, 2)),
            rgb.getpixel((2, h - 3)),
            rgb.getpixel((w - 3, h - 3)),
        ]
        pr = sum(c[0] for c in corners) // 4
        pg = sum(c[1] for c in corners) // 4
        pb = sum(c[2] for c in corners) // 4

        def _is_paper(px: tuple[int, int, int]) -> bool:
            return (
                abs(px[0] - pr) <= 22
                and abs(px[1] - pg) <= 22
                and abs(px[2] - pb) <= 22
                and min(px) >= 200
            )

        row_hits = [0] * h
        col_hits = [0] * w
        row_samples = [0] * h
        col_samples = [0] * w
        for y in range(0, h, 3):
            for x in range(0, w, 3):
                row_samples[y] += 1
                col_samples[x] += 1
                if not _is_paper(rgb.getpixel((x, y))):
                    row_hits[y] += 1
                    col_hits[x] += 1

        def _first_content(hits: list[int], samples: list[int], reverse: bool = False) -> int | None:
            idxs = range(len(hits) - 1, -1, -1) if reverse else range(len(hits))
            for i in idxs:
                s = samples[i]
                if s > 0 and hits[i] / s >= 0.12:
                    return i
            return None

        top = _first_content(row_hits, row_samples, False)
        bottom = _first_content(row_hits, row_samples, True)
        left = _first_content(col_hits, col_samples, False)
        right = _first_content(col_hits, col_samples, True)

    if top is None or bottom is None or left is None or right is None:
        return rgb
    if bottom <= top or right <= left:
        return rgb

    # 再略向内收 1～2px，避免残线
    inset = max(2, min(w, h) // 200)
    left = min(left + inset, right - 8)
    top = min(top + inset, bottom - 8)
    right = max(right - inset, left + 8)
    bottom = max(bottom - inset, top + 8)
    cw, ch = right - left + 1, bottom - top + 1
    if cw * ch < w * h * 0.16:
        return rgb
    if cw >= int(w * 0.97) and ch >= int(h * 0.97):
        return rgb
    return rgb.crop((left, top, right + 1, bottom + 1))


def _fit_illustration_below_caption(
    img: Image.Image,
    canvas_w: int,
    img_area_h: int,
) -> Image.Image:
    """铺满字下区域，并保住头顶。

    旁白占掉上区后，插画比字下区域更高。居中裁会把脸切掉，所以只削顶部极窄一条，
    其余高度从脚下裁。
    """
    iw, ih = img.size
    if iw <= 0 or ih <= 0 or canvas_w <= 0 or img_area_h <= 0:
        return img
    scale = max(canvas_w / float(iw), img_area_h / float(ih))
    nw = max(1, int(round(iw * scale)))
    nh = max(1, int(round(ih * scale)))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    left = max(0, (nw - canvas_w) // 2)
    overflow_y = max(0, nh - img_area_h)
    top = min(overflow_y, max(0, int(round(nh * 0.02))))
    if top + img_area_h > nh:
        top = max(0, nh - img_area_h)
    fitted = resized.crop((left, top, left + canvas_w, top + img_area_h))
    if fitted.size != (canvas_w, img_area_h):
        fitted = fitted.resize((canvas_w, img_area_h), Image.Resampling.LANCZOS)
    return fitted


def compose_caption(
    src: Path,
    dest: Path,
    caption: str,
    *,
    max_chars_per_line: int = 12,
) -> Path:
    """上字下图：手写体大字居中；下半插画保住头顶后铺满。"""
    img = _trim_illustration_margins(Image.open(src).convert("RGB"))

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
        font, font_size, line_gap, text_area_h, side_pad = _layout_caption(
            line_texts,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            draw=draw,
        )
        line_h = font.size + line_gap
        block_h = line_h * len(wrapped) - line_gap
        # 垂直居中，上下留白均匀
        y = max(24, (text_area_h - block_h) // 2)
        max_text_w = canvas_w - side_pad * 2

        for line, lf in wrapped:
            line_w = draw.textbbox((0, 0), line, font=font)[2]
            x = side_pad + max(0, (max_text_w - line_w) // 2)
            _draw_line_spans(
                draw,
                x=x,
                y=y,
                line=line,
                flags=lf,
                font=font,
                font_size=font_size,
            )
            y += line_h

    # 下半插画铺满字下区域。头在画面上方，多出来的高度从脚下裁。
    img_area_h = max(1, canvas_h - text_area_h)
    fitted = _fit_illustration_below_caption(img, canvas_w, img_area_h)
    canvas.paste(fitted, (0, text_area_h))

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


def ensure_jpeg_thumb(src: Path, *, max_side: int = 480) -> Path:
    """预览用小图。已有且不旧于原图则直接复用。失败时退回原图。"""
    dest = src.with_name(f"{src.stem}.thumb.jpg")
    try:
        src_mtime = src.stat().st_mtime
        if dest.is_file() and dest.stat().st_mtime >= src_mtime and dest.stat().st_size > 0:
            return dest
        with Image.open(src) as im:
            img = im.convert("RGB")
            img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            img.save(dest, format="JPEG", quality=70, optimize=True)
        return dest
    except Exception:
        logger.exception("thumb failed %s", src)
        return src
