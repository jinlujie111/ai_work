from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .config import get_settings

logger = logging.getLogger("weishu.llm")


class LLMError(RuntimeError):
    pass


def _extract_json(text: str) -> Any:
    text = (text or "").strip()
    if not text:
        raise LLMError("empty llm response")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        return json.loads(fence.group(1).strip())
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    raise LLMError("failed to parse json from llm")


async def chat_json(
    *,
    system: str,
    user: str,
    purpose: str = "default",
) -> dict:
    settings = get_settings()
    key, url, model = settings.llm_endpoint()
    if not key:
        raise LLMError(f"未配置 LLM API Key（provider={settings.llm_provider}）")

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "temperature": settings.llm_temperature,
        "max_tokens": settings.llm_max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "response_format": {"type": "json_object"},
    }

    timeout = httpx.Timeout(settings.llm_timeout)
    async with httpx.AsyncClient(timeout=timeout) as client:
        try:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400 and "response_format" in str(resp.text).lower():
                payload.pop("response_format", None)
                resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            logger.exception("llm http error purpose=%s", purpose)
            raise LLMError(f"LLM 请求失败: {exc}") from exc

        data = resp.json()
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"LLM 返回格式异常: {data!r}") from exc

    parsed = _extract_json(content)
    if not isinstance(parsed, dict):
        raise LLMError("llm json root must be object")
    logger.info("llm ok purpose=%s model=%s", purpose, model)
    return parsed
