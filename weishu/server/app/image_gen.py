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
    m = (model or get_settings().wanx_model or "").strip().lower()
    return m.startswith("wan2.7") or m.startswith("wan2.6-image")


def resolve_image_size() -> str:
    """默认 1080*1350（4:5）。wan2.7 若只认 1K/2K 可由配置覆盖。"""
    settings = get_settings()
    size = (settings.wanx_size or "").strip()
    if not size:
        return "1080*1350"
    return size


def _file_to_data_url(path: Path) -> str:
    """万相参考图不支持透明通道，统一转 JPEG base64。"""
    img = Image.open(path).convert("RGB")
    w, h = img.size
    max_side = 1536
    if max(w, h) > max_side:
        scale = max_side / float(max(w, h))
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    from io import BytesIO

    buf = BytesIO()
    img.save(buf, format="JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


async def _download(url: str, dest: Path) -> None:
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        dest.write_bytes(resp.content)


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
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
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
    """wan2.7 组图：一次最多约 12 张。"""
    if len(scenes) != len(dest_paths):
        raise ImageGenError("scenes 与 dest_paths 数量不一致")
    if not scenes:
        return []

    settings = get_settings()
    key = settings.dashscope_key()
    if not key:
        raise ImageGenError("未配置 DASHSCOPE_API_KEY / QWEN_API_KEY")

    packed = prompt_sys.build_sequential_prompt(characters=characters, scenes=scenes)
    text = packed["final_prompt"]
    content: list[dict] = [{"text": text}]
    for p in ref_image_paths or []:
        if p.exists():
            content.append({"image": _file_to_data_url(p)})

    base = settings.dashscope_base_url.rstrip("/")
    url = f"{base}/services/aigc/multimodal-generation/generation"
    size = resolve_image_size()
    # wan2.7 文档常用 1K/2K；若配置了像素尺寸则原样传
    body = {
        "model": settings.wanx_model,
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": {
            "enable_sequential": True,
            "n": min(12, len(scenes)),
            "size": size,
            "watermark": False,
            "negative_prompt": prompt_sys.NEGATIVE_PROMPT,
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
    for i, dest in enumerate(dest_paths):
        if i >= len(urls):
            break
        dest.parent.mkdir(parents=True, exist_ok=True)
        await _download(urls[i], dest)
        saved.append(dest)
        logger.info("sequential image saved %s", dest)
    return saved


async def _poll_task(base: str, key: str, task_id: str) -> dict:
    task_url = f"{base}/tasks/{task_id}"
    async with httpx.AsyncClient(timeout=60) as client:
        for _ in range(90):
            await asyncio.sleep(3)
            tr = await client.get(task_url, headers={"Authorization": f"Bearer {key}"})
            tr.raise_for_status()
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
) -> Path:
    """单张出图。prompt 视为「具体场景描述」；风格三层由系统组合。"""
    settings = get_settings()
    key = settings.dashscope_key()
    if not key:
        raise ImageGenError("未配置 DASHSCOPE_API_KEY / QWEN_API_KEY，无法生图")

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
        final_prompt_override=final_prompt_override,
    )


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
    key = settings.dashscope_key()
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

    base = settings.dashscope_base_url.rstrip("/")
    url = f"{base}/services/aigc/multimodal-generation/generation"
    size = resolve_image_size()
    body = {
        "model": settings.wanx_model,
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": {
            "n": 1,
            "size": size,
            "watermark": False,
            "thinking_mode": False,
            "negative_prompt": prompt_sys.NEGATIVE_PROMPT,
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
    final_prompt_override: str | None = None,
) -> Path:
    settings = get_settings()
    key = settings.dashscope_key()
    packed = compose_card_prompt(
        characters=characters,
        scene=prompt,
        action=action,
        mood=mood,
        composition=composition,
    )
    full_prompt = (final_prompt_override or packed["final_prompt"]).strip()
    base = settings.dashscope_base_url.rstrip("/")
    create_url = f"{base}/services/aigc/text2image/image-synthesis"
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "X-DashScope-Async": "enable",
    }
    size = resolve_image_size()
    body = {
        "model": settings.wanx_model,
        "input": {
            "prompt": full_prompt,
            "negative_prompt": prompt_sys.NEGATIVE_PROMPT,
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
    img = Image.new("RGB", (1080, 1350), (245, 236, 220))
    from PIL import ImageDraw, ImageFont

    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("msyh.ttc", 36)
        small = ImageFont.truetype("msyh.ttc", 24)
    except OSError:
        font = ImageFont.load_default()
        small = font
    draw.rectangle((40, 40, 1040, 1310), outline=(180, 140, 100), width=4)
    text = (caption or prompt or "占位图")[:80]
    draw.multiline_text((80, 560), f"[占位]\n{text}", fill=(90, 60, 40), font=font, spacing=8)
    draw.text((80, 1220), "配置 DASHSCOPE_API_KEY 后可生成真图", fill=(120, 100, 80), font=small)
    img.save(dest, format="PNG")
    return dest
