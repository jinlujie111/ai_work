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


def _message_text(message: dict[str, Any] | None) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _token_budget(purpose: str, settings) -> int:
    base = max(int(settings.llm_max_tokens or 0), 1024)
    # MiniMax 等推理模型会把 reasoning 也算进输出额度；分镜 JSON 很长，需要更大预算
    if purpose in {"split", "prompt_enrich"}:
        return max(base, int(settings.llm_split_max_tokens or base))
    return base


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
    budgets = [_token_budget(purpose, settings)]
    # 若仍被 length 截断，再抬一档重试一次
    bump = min(max(budgets[0] * 2, budgets[0] + 8192), 32768)
    if bump > budgets[0]:
        budgets.append(bump)

    timeout = httpx.Timeout(settings.llm_timeout)
    last_error: Exception | None = None

    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt, max_tokens in enumerate(budgets, start=1):
            payload: dict[str, Any] = {
                "model": model,
                "temperature": settings.llm_temperature,
                # MiniMax 推荐 max_completion_tokens；同时带 max_tokens 兼容旧网关
                "max_completion_tokens": max_tokens,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "response_format": {"type": "json_object"},
            }
            try:
                resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400:
                    body = (resp.text or "").lower()
                    if "max_completion_tokens" in body:
                        payload.pop("max_completion_tokens", None)
                        resp = await client.post(url, headers=headers, json=payload)
                    elif "response_format" in body:
                        payload.pop("response_format", None)
                        resp = await client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400 and "response_format" in (resp.text or "").lower():
                    payload.pop("response_format", None)
                    resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                logger.exception("llm http error purpose=%s attempt=%s", purpose, attempt)
                raise LLMError(f"LLM 请求失败: {exc}") from exc

            data = resp.json()
            try:
                choice = data["choices"][0]
                message = choice.get("message") if isinstance(choice, dict) else None
                content = _message_text(message if isinstance(message, dict) else None)
                finish_reason = (choice.get("finish_reason") if isinstance(choice, dict) else None) or ""
            except (KeyError, IndexError, TypeError) as exc:
                raise LLMError(f"LLM 返回格式异常: {data!r}") from exc

            if not content.strip():
                last_error = LLMError(
                    f"LLM 输出被截断或为空（finish_reason={finish_reason or 'unknown'}，"
                    f"max_tokens={max_tokens}）。推理模型会先占额度，请提高 LLM_MAX_TOKENS / LLM_SPLIT_MAX_TOKENS。"
                )
                if finish_reason == "length" and attempt < len(budgets):
                    logger.warning(
                        "llm truncated purpose=%s attempt=%s max_tokens=%s; retrying",
                        purpose,
                        attempt,
                        max_tokens,
                    )
                    continue
                raise last_error

            try:
                parsed = _extract_json(content)
            except (LLMError, json.JSONDecodeError) as exc:
                last_error = LLMError(
                    f"LLM JSON 解析失败（finish_reason={finish_reason or 'unknown'}，"
                    f"max_tokens={max_tokens}）: {exc}"
                )
                if finish_reason == "length" and attempt < len(budgets):
                    logger.warning(
                        "llm json truncated purpose=%s attempt=%s max_tokens=%s; retrying",
                        purpose,
                        attempt,
                        max_tokens,
                    )
                    continue
                raise last_error from exc

            if not isinstance(parsed, dict):
                raise LLMError("llm json root must be object")
            if finish_reason == "length":
                logger.warning(
                    "llm finished with length but JSON parsed purpose=%s max_tokens=%s",
                    purpose,
                    max_tokens,
                )
            logger.info(
                "llm ok purpose=%s model=%s max_tokens=%s attempt=%s",
                purpose,
                model,
                max_tokens,
                attempt,
            )
            return parsed

    raise last_error or LLMError("LLM 调用失败")
