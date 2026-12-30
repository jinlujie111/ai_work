from __future__ import annotations

import asyncio
import base64
import logging
from pathlib import Path

import httpx
from PIL import Image

from .config import get_settings
from . import prompts as prompt_sys

logger = logging.getLogger("weishu.image")


class ImageGenError(RuntimeError):
    pass


def uses_wan27(model: str | None = None) -> bool:
    m = (model or get_settings().resolve_wanx_model() or "").strip().lower()
    return m.startswith("wan2.7") or m.startswith("wan2.6-image")


def resolve_image_size() -> str:
    """默认 1080*1440（3:4）。wan2.7 若只认 1K/2K 可由配置覆盖。"""
    settings = get_settings()
    size = (settings.wanx_size or "").strip()
    if not size:
        return "1080*1440"
    return size


def resolve_openai_size() -> str:
    """OpenAI 兼容接口多用 1080x1440，把配置里的 * 换成 x。"""
    size = resolve_image_size().replace("*", "x").replace("×", "x")
    # 部分网关只认 1K/2K
    upper = size.upper()
    if upper in {"1K", "2K", "4K"}:
        return upper
    return size


def _write_b64_image(b64: str, dest: Path) -> None:
    raw = b64.strip()
    if "," in raw and raw.lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(base64.b64decode(raw))
    normalize_portrait_45(dest)


def _content_bbox(img: Image.Image) -> tuple[int, int, int, int] | None:
    """非纸色内容外接框；找不到则 None。"""
    w, h = img.size
    if w < 8 or h < 8:
        return None
    corners = [
        img.getpixel((1, 1)),
        img.getpixel((w - 2, 1)),
        img.getpixel((1, h - 2)),
        img.getpixel((w - 2, h - 2)),
    ]
    paper = (
        sum(p[0] for p in corners) // 4,
        sum(p[1] for p in corners) // 4,
        sum(p[2] for p in corners) // 4,
    )

    def _is_paper(px: tuple[int, int, int]) -> bool:
        return (
            abs(px[0] - paper[0]) <= 20
            and abs(px[1] - paper[1]) <= 20
            and abs(px[2] - paper[2]) <= 20
            and min(px) >= 198
        )

    min_x, min_y, max_x, max_y = w, h, -1, -1
    step = 2
    for y in range(0, h, step):
        for x in range(0, w, step):
            if not _is_paper(img.getpixel((x, y))):
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x < min_x or max_y < min_y:
        return None
    return min_x, min_y, max_x, max_y


def _crop_width_keep_heads(img: Image.Image, new_w: int) -> Image.Image:
    """横裁到目标宽：优先保住左右内容；裁切会切到头顶两侧时改为原图（由调用方垫成 3:4）。"""
    w, h = img.size
    new_w = max(1, min(w, new_w))
    if new_w >= w:
        return img
    bbox = _content_bbox(img)
    if bbox is None:
        left = max(0, (w - new_w) // 2)
        return img.crop((left, 0, left + new_w, h))
    min_x, min_y, max_x, max_y = bbox
    content_w = max_x - min_x + 1
    if content_w > new_w:
        # 内容比 3:4 窗口更宽，硬裁会切头
        return img
    # 内容能放进窗口：尽量保住顶部与两侧内容
    left = min_x - max(0, (new_w - content_w) // 2)
    left = max(0, min(left, w - new_w))
    if left > min_x or left + new_w - 1 < max_x:
        return img
    return img.crop((left, 0, left + new_w, h))


def _pad_to_ratio(img: Image.Image, target_ratio: float) -> Image.Image:
    """把图完整放入目标比例画布，顶对齐，避免切头。"""
    w, h = img.size
    ratio = w / float(h)
    if abs(ratio - target_ratio) <= 0.02:
        return img
    if ratio > target_ratio:
        new_h = max(h, int(round(w / target_ratio)))
        canvas = Image.new("RGB", (w, new_h), (252, 247, 238))
        canvas.paste(img, (0, 0))
        return canvas
    new_w = max(w, int(round(h * target_ratio)))
    canvas = Image.new("RGB", (new_w, h), (252, 247, 238))
    canvas.paste(img, ((new_w - w) // 2, 0))
    return canvas


def normalize_portrait_45(
    path: Path,
    *,
    target_w: int = 1080,
    target_h: int = 1440,
) -> Path:
    """
    网关常回 1:1 方图；分镜卡统一成 3:4 竖图。
    横图（定妆 lookbook）跳过，避免裁坏。
    """
    if not path.exists():
        return path
    try:
        with Image.open(path) as im:
            img = im.convert("RGB")
            w, h = img.size
            if w <= 0 or h <= 0:
                return path
            # 横图：定妆设定等，不动
            if w > int(h * 1.15):
                return path
            target_ratio = target_w / float(target_h)
            ratio = w / float(h)
            if abs(ratio - target_ratio) > 0.02:
                if ratio > target_ratio:
                    new_w = max(1, int(round(h * target_ratio)))
                    cropped = _crop_width_keep_heads(img, new_w)
                    if cropped.size[0] == img.size[0]:
                        img = _pad_to_ratio(img, target_ratio)
                    else:
                        img = cropped
                else:
                    new_h = max(1, int(round(w / target_ratio)))
                    # 头顶在画面上方，超高图从脚下裁，不居中切脸
                    img = img.crop((0, 0, w, min(h, new_h)))
            if img.size != (target_w, target_h):
                img = img.resize((target_w, target_h), Image.Resampling.LANCZOS)
            suffix = path.suffix.lower()
            if suffix in {".jpg", ".jpeg"}:
                img.save(path, format="JPEG", quality=92, optimize=True)
            else:
                img.save(path, format="PNG", optimize=True)
            logger.info(
                "normalize_portrait_45 %s %sx%s -> %sx%s",
                path.name,
                w,
                h,
                target_w,
                target_h,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("normalize_portrait_45 skip %s: %s", path, exc)
    return path


def _is_lookbook_ref_path(path: Path) -> bool:
    """定妆原图或 lookbook_crops 裁片。"""
    name = path.name.lower()
    if "lookbook" in name:
        return True
    parts = {p.lower() for p in path.parts}
    return "lookbook_crops" in parts


def _file_to_data_url(path: Path, *, max_side: int = 768, jpeg_quality: int = 72) -> str:
    """参考图转 JPEG data URL；默认压到较小边长，避免请求体过大。"""
    img = Image.open(path).convert("RGB")
    w, h = img.size
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


async def _download(url: str, dest: Path, *, attempts: int = 3) -> None:
    """下载成片；瞬断时指数退避重试，并校验可被 PIL 打开。"""
    last_exc: Exception | None = None
    for i in range(max(1, attempts)):
        try:
            async with httpx.AsyncClient(timeout=120) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                raw = resp.content
                if len(raw) < 64:
                    raise ImageGenError("下载内容过短，不像图片")
                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and "html" in ctype:
                    raise ImageGenError(f"下载到 HTML 而非图片: {ctype}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(raw)
                try:
                    with Image.open(dest) as im:
                        im.verify()
                except Exception as exc:  # noqa: BLE001
                    dest.unlink(missing_ok=True)
                    raise ImageGenError(f"下载文件无法作为图片打开: {exc}") from exc
                # 分镜竖图：方图裁/垫成 3:4；横图 lookbook 会自动跳过
                normalize_portrait_45(dest)
                return
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if dest.exists():
                try:
                    dest.unlink()
                except OSError:
                    pass
            if i + 1 < attempts:
                await asyncio.sleep(0.6 * (2**i))
                logger.warning("image download retry %s/%s: %s", i + 1, attempts, exc)
    raise ImageGenError(f"下载失败（已重试 {attempts} 次）: {last_exc}") from last_exc


def _extract_image_urls(data: dict) -> list[str]:
    urls: list[str] = []
    output = data.get("output") or {}
    choices = output.get("choices") or []
    for ch in choices:
        msg = ch.get("message") or {}
        content = msg.get("content") or []
        if isinstance(content, dict):
            content = [content]
        for item in content:
            if not isinstance(item, dict):
                continue
            img = item.get("image") or item.get("url")
            if isinstance(img, str) and img.strip():
                urls.append(img.strip())
            elif isinstance(img, dict) and img.get("url"):
                urls.append(str(img["url"]).strip())
    for r in output.get("results") or []:
        if isinstance(r, dict) and r.get("url"):
            urls.append(str(r["url"]).strip())
    # OpenAI 兼容：{ data: [ { url } | { b64_json } ] }
    for item in data.get("data") or []:
        if not isinstance(item, dict):
            continue
        if item.get("url"):
            urls.append(str(item["url"]).strip())
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _extract_openai_images(data: dict) -> list[tuple[str, str]]:
    """返回 (url|b64, kind) 列表，kind 为 url / b64。"""
    out: list[tuple[str, str]] = []
    for item in data.get("data") or []:
        if not isinstance(item, dict):
            continue
        if item.get("url"):
            out.append((str(item["url"]).strip(), "url"))
        elif item.get("b64_json"):
            out.append((str(item["b64_json"]).strip(), "b64"))
    if out:
        return out
    for u in _extract_image_urls(data):
        out.append((u, "url"))
    return out


def compose_card_prompt(
    *,
    characters: str,
    scene: str,
    action: str = "",
    mood: str = "",
    composition: str = "",
) -> dict:
    return prompt_sys.build_image_prompt(
        characters=characters,
        scene=scene,
        action=action,
        mood=mood,
        composition=composition or "",
    )


async def generate_sequential_images(
    *,
    scenes: list[str],
    characters: str,
    dest_paths: list[Path],
    ref_image_paths: list[Path] | None = None,
) -> list[Path]:
    """wan2.7 组图：一次最多约 12 张（仅百炼协议）。"""
    if len(scenes) != len(dest_paths):
        raise ImageGenError("scenes 与 dest_paths 数量不一致")
    if not scenes:
        return []

    settings = get_settings()
    if not settings.supports_sequential_images():
        raise ImageGenError("当前生图渠道不支持组图，请改 IMAGE_MODE=single 或 MAO88888_PROTOCOL=dashscope")

    key = settings.image_api_key()
    if not key:
        raise ImageGenError("未配置生图 API Key（MAO88888_API_KEY 或 DASHSCOPE_API_KEY）")

    packed = prompt_sys.build_sequential_prompt(characters=characters, scenes=scenes)
    text = packed["final_prompt"]
    content: list[dict] = [{"text": text}]
    for p in ref_image_paths or []:
        if p.exists():
            content.append({"image": _file_to_data_url(p)})

    base = settings.image_dashscope_base()
    url = f"{base}/services/aigc/multimodal-generation/generation"
    size = resolve_image_size()
    # wan2.7 文档常用 1K/2K；若配置了像素尺寸则原样传
    body = {
        "model": settings.resolve_wanx_model(),
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": {
            "enable_sequential": True,
            "n": min(12, len(scenes)),
            "size": size,
            "watermark": False,
            "negative_prompt": prompt_sys.negative(),
        },
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    timeout = httpx.Timeout(connect=30, read=settings.image_timeout, write=60, pool=30)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=body)
        if resp.status_code >= 400 and "negative_prompt" in (resp.text or "").lower():
            body["parameters"].pop("negative_prompt", None)
            resp = await client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise ImageGenError(f"组图失败: {resp.status_code} {resp.text[:500]}")
        data = resp.json()

    output = data.get("output") or {}
    task_id = output.get("task_id")
    if task_id and not _extract_image_urls(data):
        data = await _poll_task(base, key, task_id)

    urls = _extract_image_urls(data)
    if not urls:
        raise ImageGenError(f"组图无图片 URL: {str(data)[:400]}")

    saved: list[Path] = []
    download_errors: list[str] = []
    for i, dest in enumerate(dest_paths):
        if i >= len(urls):
            break
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            await _download(urls[i], dest)
            saved.append(dest)
            logger.info("sequential image saved %s", dest)
        except Exception as exc:  # noqa: BLE001
            # 单张下载失败不拖垮整批；调用方只补缺失卡
            download_errors.append(f"{dest.name}:{exc}")
            logger.exception("sequential download failed dest=%s", dest)
            if dest.exists():
                try:
                    dest.unlink()
                except OSError:
                    pass
    if not saved and download_errors:
        raise ImageGenError(f"组图下载全部失败: {'; '.join(download_errors)[:300]}")
    if download_errors:
        logger.warning("sequential partial download failures: %s", download_errors)
    return saved


async def _poll_task(base: str, key: str, task_id: str) -> dict:
    task_url = f"{base}/tasks/{task_id}"
    soft_errors = 0
    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(90):
            await asyncio.sleep(3)
            try:
                tr = await client.get(task_url, headers={"Authorization": f"Bearer {key}"})
                if tr.status_code >= 500:
                    soft_errors += 1
                    logger.warning("poll task %s soft http %s", task_id, tr.status_code)
                    if soft_errors > 15:
                        raise ImageGenError(f"轮询任务持续 5xx: {tr.status_code}")
                    continue
                tr.raise_for_status()
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                soft_errors += 1
                logger.warning("poll task %s network: %s", task_id, exc)
                if soft_errors > 15:
                    raise ImageGenError(f"轮询任务网络异常过多: {exc}") from exc
                continue
            soft_errors = 0
            td = tr.json()
            output = td.get("output") or {}
            status = output.get("task_status") or td.get("task_status")
            if status in {"SUCCEEDED", "SUCCESS"}:
                return td
            if status in {"FAILED", "CANCELED", "UNKNOWN"}:
                raise ImageGenError(f"组图任务失败: {td!r}")
    raise ImageGenError("组图任务超时")


async def generate_image(
    prompt: str,
    dest: Path,
    *,
    characters: str = "",
    action: str = "",
    mood: str = "",
    composition: str = "",
    ref_image_paths: list[Path] | None = None,
    final_prompt_override: str | None = None,
    size_override: str | None = None,
) -> Path:
    """单张出图。prompt 视为「具体场景描述」；风格三层由系统组合。"""
    settings = get_settings()
    key = settings.image_api_key()
    if not key:
        raise ImageGenError("未配置生图 API Key（MAO88888_API_KEY 或 DASHSCOPE_API_KEY），无法生图")

    if settings.uses_mao88888() and settings.mao88888_protocol_name() in {
        "openai",
        "oai",
        "images",
    }:
        return await _generate_openai_compat(
            prompt,
            dest,
            characters=characters,
            action=action,
            mood=mood,
            composition=composition,
            ref_image_paths=ref_image_paths,
            final_prompt_override=final_prompt_override,
            size_override=size_override,
        )

    if uses_wan27():
        return await _generate_wan27_single(
            prompt,
            dest,
            characters=characters,
            action=action,
            mood=mood,
            composition=composition,
            ref_image_paths=ref_image_paths,
            final_prompt_override=final_prompt_override,
        )
    return await _generate_wanx_legacy(
        prompt,
        dest,
        characters=characters,
        action=action,
        mood=mood,
        composition=composition,
        ref_image_paths=ref_image_paths,
        final_prompt_override=final_prompt_override,
    )


def _media_size() -> str:
    """优先产品竖图 1080x1440（3:4）；仅配置成 1K/2K/4K 时用档位。"""
    size = resolve_openai_size()
    upper = size.upper()
    if upper in {"1K", "2K", "4K"}:
        return upper
    # 保持像素尺寸；拒收时由调用方回退 1080x1440 / 2K，再本地归一成 3:4
    return size or "1080x1440"


def _extract_media_task_id(data: dict) -> str | None:
    if not isinstance(data, dict):
        return None
    nested = data.get("data")
    if isinstance(nested, dict) and nested.get("task_id") is not None:
        return str(nested["task_id"])
    for key in ("task_id", "id"):
        if data.get(key) is not None and not isinstance(data.get(key), list):
            # OpenAI list 响应的 id 不是任务 id
            if data.get("object") == "list":
                continue
            return str(data[key])
    return None


def _extract_media_result_url(data: dict) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("result_url", "url", "image_url"):
        val = data.get(key)
        if isinstance(val, str) and val.startswith(("http://", "https://")):
            return val
    result = data.get("result")
    if isinstance(result, dict):
        for key in ("primary_url", "url", "image_url"):
            val = result.get(key)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
        urls = result.get("urls")
        if isinstance(urls, list) and urls:
            u0 = urls[0]
            if isinstance(u0, str) and u0.startswith(("http://", "https://")):
                return u0
    nested = data.get("data")
    if isinstance(nested, dict):
        return _extract_media_result_url(nested)
    images = _extract_openai_images(data)
    if images and images[0][1] == "url":
        return images[0][0]
    return None


def _clip_prompt(text: str, max_chars: int = 4800) -> str:
    """超长时优先保住开头风格与出场约束，以及结尾负面约束。"""
    raw = (text or "").strip()
    if len(raw) <= max_chars:
        return raw
    head = max_chars * 2 // 3
    tail = max_chars - head - 20
    return f"{raw[:head]}\n…\n{raw[-tail:]}"


def _error_looks_like_size_or_quality(body: str) -> bool:
    t = (body or "").lower()
    keys = (
        "size",
        "resolution",
        "dimension",
        "width",
        "height",
        "quality",
        "像素",
        "尺寸",
        "分辨率",
        "aspect",
        "too large",
        "payload",
        "request entity",
        "413",
    )
    return any(k in t for k in keys)


def _error_looks_like_ref_reject(status_code: int, body: str) -> bool:
    """区分「拒参考图」与「拒 size/quality」等可重试错误。"""
    if status_code in {401, 403}:
        return False
    # 先排除尺寸/质量类，避免 invalid image size 被当成拒参考
    if _error_looks_like_size_or_quality(body):
        return False
    t = (body or "").lower()
    keys = (
        "reference",
        "ref image",
        "input image",
        "参考图",
        "不支持图",
        "too many image",
        "images not",
        "image not support",
        "unsupported image",
        "invalid images",
        "no images",
    )
    # 单独的 "image"/"images" 太宽，仅在与拒收语义搭配时算
    if any(k in t for k in keys):
        return True
    if ("images" in t or "image" in t) and any(
        w in t for w in ("reject", "not support", "unsupported", "invalid", "不允许", "不支持", "拒")
    ):
        return True
    return False


async def _generate_openai_compat(
    prompt: str,
    dest: Path,
    *,
    characters: str = "",
    action: str = "",
    mood: str = "",
    composition: str = "",
    ref_image_paths: list[Path] | None = None,
    final_prompt_override: str | None = None,
    size_override: str | None = None,
) -> Path:
    """mao88888 / lk888：优先 POST /v1/media/generate，再回退 /images/generations。"""
    settings = get_settings()
    key = settings.image_api_key()
    packed = compose_card_prompt(
        characters=characters,
        scene=prompt,
        action=action,
        mood=mood,
        composition=composition,
    )
    from .prompts import cast_control

    full = final_prompt_override or packed["final_prompt"]
    existing_refs = [p for p in (ref_image_paths or []) if p.exists()]
    if existing_refs:
        has_lookbook = any(_is_lookbook_ref_path(p) for p in existing_refs)
        ref_note = (
            "【强约束·参考图】人物五官/发型/年龄/服装必须以参考图为准；"
            f"{cast_control()}"
        )
        if has_lookbook:
            ref_note += (
                "若参考里含定妆裁片/拼图：只借用本镜出场者的脸与服装，"
                "禁止把未出场者一起画进本镜。"
            )
        full = f"{full}\n{ref_note}"
    size = (size_override or "").strip() or _media_size()
    # 竖图产品默认强化 3:4；定妆横图不追加竖构图
    if "x" in size.lower() and not size_override:
        try:
            w_s, h_s = size.lower().split("x", 1)
            if int(h_s) > int(w_s) and "3:4" not in full and "竖构图" not in full:
                full = f"{full}，竖构图3:4"
        except ValueError:
            pass
    full = _clip_prompt(full)

    base = settings.image_openai_base()
    model = settings.resolve_wanx_model()
    quality = settings.resolve_mao88888_quality()
    # 定妆/裁片更高清；普通历史参考略压体积
    def _encode_refs(paths: list[Path]) -> list[str]:
        out: list[str] = []
        for p in paths:
            if _is_lookbook_ref_path(p):
                out.append(_file_to_data_url(p, max_side=1024, jpeg_quality=85))
            else:
                out.append(_file_to_data_url(p, max_side=896, jpeg_quality=78))
        return out

    ref_path_list = list(existing_refs)
    ref_data_urls = _encode_refs(ref_path_list)

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(connect=30, read=settings.image_timeout, write=60, pool=30)

    # —— 1) 媒体协议（lk888 / mao88888 对 wan2.7 的要求）——
    params: dict = {
        "prompt": full,
        "n": 1,
        "size": size,
        "watermark": False,
        "quality": quality,
    }
    if ref_data_urls:
        params["images"] = ref_data_urls
    media_body = {"model": model, "params": params}
    media_url = f"{base}/media/generate"

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(media_url, headers=headers, json=media_body)

        # 拒参考：先减到 1 张，再无参考降级（记录日志，避免整组全挂）
        if (
            resp.status_code >= 400
            and "images" in params
            and _error_looks_like_ref_reject(resp.status_code, resp.text or "")
        ):
            if len(ref_path_list) > 1:
                logger.warning(
                    "media reject refs → shrink to 1: %s",
                    (resp.text or "")[:180],
                )
                ref_path_list = ref_path_list[:1]
                ref_data_urls = _encode_refs(ref_path_list)
                params["images"] = ref_data_urls
                media_body = {"model": model, "params": params}
                resp = await client.post(media_url, headers=headers, json=media_body)
            if (
                resp.status_code >= 400
                and "images" in params
                and _error_looks_like_ref_reject(resp.status_code, resp.text or "")
            ):
                logger.warning(
                    "media reject refs → drop images (text-only fallback): %s",
                    (resp.text or "")[:180],
                )
                params.pop("images", None)
                ref_path_list = []
                ref_data_urls = []
                media_body = {"model": model, "params": params}
                resp = await client.post(media_url, headers=headers, json=media_body)

        # size/quality 等兼容重试：尽量保留当前 images
        if resp.status_code >= 400 and params.get("quality"):
            params.pop("quality", None)
            media_body = {"model": model, "params": params}
            resp = await client.post(media_url, headers=headers, json=media_body)
        if resp.status_code >= 400 and "x" in str(params.get("size") or "").lower():
            # 定妆横图失败时再试竖图；分镜竖图先 1080x1440 再 2K，不回退 4:5
            fallback_sizes = (
                ["1080x1440", "2K"]
                if not size_override
                else ["1920x1080", "1080x1440", "2K"]
            )
            for alt in fallback_sizes:
                if params.get("size") == alt:
                    continue
                params["size"] = alt
                media_body = {"model": model, "params": params}
                resp = await client.post(media_url, headers=headers, json=media_body)
                if resp.status_code < 400:
                    break

        if resp.status_code < 400:
            data = resp.json()
            logger.info(
                "media/generate model=%s quality=%s refs=%s",
                model,
                quality,
                len(ref_data_urls),
            )
            direct = _extract_media_result_url(data) or (
                _extract_openai_images(data)[0][0]
                if _extract_openai_images(data) and _extract_openai_images(data)[0][1] == "url"
                else None
            )
            b64_items = [x for x in _extract_openai_images(data) if x[1] == "b64"]
            if direct:
                dest.parent.mkdir(parents=True, exist_ok=True)
                await _download(direct, dest)
                logger.info("mao88888 image saved %s", dest)
                return dest
            if b64_items:
                _write_b64_image(b64_items[0][0], dest)
                logger.info("mao88888 image saved %s", dest)
                return dest
            task_id = _extract_media_task_id(data)
            if task_id:
                data = await _poll_media_task(base, key, task_id)
                url_out = _extract_media_result_url(data)
                if not url_out:
                    raise ImageGenError(f"media 任务完成但无图片: {str(data)[:400]}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                await _download(url_out, dest)
                logger.info("mao88888 image saved %s", dest)
                return dest
            raise ImageGenError(f"media/generate 无结果: {str(data)[:400]}")

        media_err = f"{resp.status_code} {resp.text[:300]}"
        # —— 2) 回退 OpenAI images/generations ——
        oai_body: dict = {
            "model": model,
            "prompt": full,
            "n": 1,
            "size": resolve_openai_size(),
            "response_format": "url",
            "quality": quality,
        }
        if ref_data_urls:
            oai_body["image"] = ref_data_urls[0] if len(ref_data_urls) == 1 else ref_data_urls
        oai_url = f"{base}/images/generations"
        resp = await client.post(oai_url, headers=headers, json=oai_body)
        if (
            resp.status_code >= 400
            and "image" in oai_body
            and _error_looks_like_ref_reject(resp.status_code, resp.text or "")
        ):
            logger.warning(
                "images/generations reject refs → drop image: %s; media=%s",
                (resp.text or "")[:180],
                media_err[:120],
            )
            oai_body.pop("image", None)
            resp = await client.post(oai_url, headers=headers, json=oai_body)
        if resp.status_code >= 400 and "quality" in oai_body:
            oai_body.pop("quality", None)
            resp = await client.post(oai_url, headers=headers, json=oai_body)
        if resp.status_code >= 400:
            raise ImageGenError(
                f"mao88888 生图失败: media={media_err}; images={resp.status_code} {resp.text[:300]}"
            )
        data = resp.json()

    task_id = _extract_media_task_id(data)
    if task_id and not _extract_openai_images(data):
        try:
            data = await _poll_media_task(base, key, task_id)
        except ImageGenError:
            data = await _poll_openai_task(base, key, task_id)

    images = _extract_openai_images(data)
    url_out = _extract_media_result_url(data)
    if url_out:
        dest.parent.mkdir(parents=True, exist_ok=True)
        await _download(url_out, dest)
        logger.info("mao88888 image saved %s", dest)
        return dest
    if not images:
        raise ImageGenError(f"mao88888 生图无结果: {str(data)[:400]}")
    payload, kind = images[0]
    dest.parent.mkdir(parents=True, exist_ok=True)
    if kind == "b64":
        _write_b64_image(payload, dest)
    else:
        await _download(payload, dest)
    logger.info("mao88888 image saved %s", dest)
    return dest


async def _poll_media_task(base: str, key: str, task_id: str) -> dict:
    """lk888 / mao88888 媒体任务轮询。"""
    candidates = [
        f"{base}/media/status",
        f"{base}/skills/task-status",
        f"{base}/media/tasks/{task_id}",
        f"{base}/tasks/{task_id}",
    ]
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(90):
            await asyncio.sleep(3)
            for task_url in candidates:
                try:
                    if task_url.endswith("/status") or task_url.endswith("task-status"):
                        tr = await client.get(
                            task_url,
                            headers=headers,
                            params={"task_id": task_id},
                        )
                    else:
                        tr = await client.get(task_url, headers=headers)
                except httpx.HTTPError:
                    continue
                if tr.status_code >= 400:
                    continue
                td = tr.json()
                if _extract_media_result_url(td) or (
                    _extract_openai_images(td) and _is_media_success(td)
                ):
                    return td
                if _is_media_success(td):
                    return td
                if _is_media_failed(td):
                    raise ImageGenError(f"media 任务失败: {td!r}")
    raise ImageGenError("media 任务超时")


def _is_media_success(td: dict) -> bool:
    if td.get("is_final") is True and str(td.get("state") or "").lower() == "success":
        return True
    status = str(
        td.get("state") or td.get("status") or td.get("task_status") or ""
    ).lower()
    return status in {"success", "succeeded", "completed", "done", "successful"}


def _is_media_failed(td: dict) -> bool:
    if td.get("is_final") is True and str(td.get("state") or "").lower() == "failed":
        return True
    status = str(
        td.get("state") or td.get("status") or td.get("task_status") or ""
    ).lower()
    return status in {"failed", "error", "canceled", "cancelled"}


async def _poll_openai_task(base: str, key: str, task_id: str) -> dict:
    """兼容少数返回 task_id 的聚合站。"""
    candidates = [
        f"{base}/images/generations/{task_id}",
        f"{base}/tasks/{task_id}",
        f"{base}/async/tasks/{task_id}",
    ]
    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(60):
            await asyncio.sleep(3)
            for task_url in candidates:
                tr = await client.get(task_url, headers={"Authorization": f"Bearer {key}"})
                if tr.status_code >= 400:
                    continue
                td = tr.json()
                status = (
                    (td.get("output") or {}).get("task_status")
                    or td.get("task_status")
                    or td.get("status")
                    or ""
                ).upper()
                if status in {"SUCCEEDED", "SUCCESS", "COMPLETED", "DONE"} or _extract_openai_images(td):
                    return td
                if status in {"FAILED", "CANCELED", "ERROR", "UNKNOWN"}:
                    raise ImageGenError(f"mao88888 任务失败: {td!r}")
    raise ImageGenError("mao88888 任务超时")


async def _generate_wan27_single(
    prompt: str,
    dest: Path,
    *,
    characters: str = "",
    action: str = "",
    mood: str = "",
    composition: str = "",
    ref_image_paths: list[Path] | None = None,
    final_prompt_override: str | None = None,
) -> Path:
    settings = get_settings()
    key = settings.image_api_key()
    packed = compose_card_prompt(
        characters=characters,
        scene=prompt,
        action=action,
        mood=mood,
        composition=composition,
    )
    full = (final_prompt_override or packed["final_prompt"])[:4800]
    content: list[dict] = [{"text": full}]
    for p in ref_image_paths or []:
        if p.exists():
            content.append({"image": _file_to_data_url(p)})

    base = settings.image_dashscope_base()
    url = f"{base}/services/aigc/multimodal-generation/generation"
    size = resolve_image_size()
    body = {
        "model": settings.resolve_wanx_model(),
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": {
            "n": 1,
            "size": size,
            "watermark": False,
            "thinking_mode": False,
            "negative_prompt": prompt_sys.negative(),
        },
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(connect=30, read=settings.image_timeout, write=60, pool=30)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, headers=headers, json=body)
        if resp.status_code >= 400 and "negative_prompt" in (resp.text or "").lower():
            body["parameters"].pop("negative_prompt", None)
            resp = await client.post(url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise ImageGenError(f"生图失败: {resp.status_code} {resp.text[:400]}")
        data = resp.json()

    output = data.get("output") or {}
    if output.get("task_id") and not _extract_image_urls(data):
        data = await _poll_task(base, key, output["task_id"])
    urls = _extract_image_urls(data)
    if not urls:
        raise ImageGenError(f"生图无 url: {str(data)[:400]}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    await _download(urls[0], dest)
    logger.info("image saved %s", dest)
    return dest


async def _generate_wanx_legacy(
    prompt: str,
    dest: Path,
    *,
    characters: str = "",
    action: str = "",
    mood: str = "",
    composition: str = "",
    ref_image_paths: list[Path] | None = None,
    final_prompt_override: str | None = None,
) -> Path:
    settings = get_settings()
    key = settings.image_api_key()
    packed = compose_card_prompt(
        characters=characters,
        scene=prompt,
        action=action,
        mood=mood,
        composition=composition,
    )
    full_prompt = (final_prompt_override or packed["final_prompt"]).strip()
    # 旧 text2image 不接参考图文件：有参考需求时直接失败，避免假装锁脸
    if ref_image_paths and any(p.exists() for p in ref_image_paths):
        raise ImageGenError(
            "当前 wanx 旧接口不支持参考图文件，请使用 wan2.7 / mao media 渠道"
        )
    full_prompt = _clip_prompt(full_prompt)
    base = settings.image_dashscope_base()
    create_url = f"{base}/services/aigc/text2image/image-synthesis"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    size = resolve_image_size()
    body = {
        "model": settings.resolve_wanx_model(),
        "input": {
            "prompt": full_prompt,
            "negative_prompt": prompt_sys.negative(),
        },
        "parameters": {"size": size, "n": 1},
    }
    async with httpx.AsyncClient(timeout=60) as client:
        resp = await client.post(create_url, headers=headers, json=body)
        if resp.status_code >= 400 and "negative_prompt" in (resp.text or "").lower():
            body["input"].pop("negative_prompt", None)
            resp = await client.post(create_url, headers=headers, json=body)
        if resp.status_code >= 400:
            raise ImageGenError(f"创建生图任务失败: {resp.status_code} {resp.text[:300]}")
        data = resp.json()
        task_id = (data.get("output") or {}).get("task_id")
        if not task_id:
            raise ImageGenError(f"生图任务无 task_id: {data!r}")
        td = await _poll_task(base, key, task_id)
        urls = _extract_image_urls(td)
        if not urls:
            results = (td.get("output") or {}).get("results") or []
            if results and results[0].get("url"):
                urls = [results[0]["url"]]
        if not urls:
            raise ImageGenError(f"生图成功但无 url: {td!r}")

    dest.parent.mkdir(parents=True, exist_ok=True)
    await _download(urls[0], dest)
    logger.info("image saved %s", dest)
    return dest


async def generate_placeholder(prompt: str, dest: Path, caption: str = "") -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1080, 1440), (245, 236, 220))
    from PIL import ImageDraw, ImageFont

    draw = ImageDraw.Draw(img)
    try:
        from .compose import load_cjk_font

        font = load_cjk_font(36)
        small = load_cjk_font(24)
    except Exception:  # noqa: BLE001
        try:
            font = ImageFont.truetype("msyh.ttc", 36)
            small = ImageFont.truetype("msyh.ttc", 24)
        except OSError:
            font = ImageFont.load_default()
            small = font
    draw.rectangle((40, 40, 1040, 1400), outline=(180, 140, 100), width=4)
    text = (caption or prompt or "占位图")[:80]
    draw.multiline_text((80, 620), f"[占位]\n{text}", fill=(90, 60, 40), font=font, spacing=8)
    draw.text(
        (80, 1310),
        "配置 MAO88888_API_KEY 或 DASHSCOPE_API_KEY 后可生成真图",
        fill=(120, 100, 80),
        font=small,
    )
    img.save(dest, format="PNG")
    return dest
