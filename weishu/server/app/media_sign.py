"""成片媒体短链签名：防止未登录猜 ID 直链下载。"""

from __future__ import annotations

import hashlib
import hmac
import time

from .config import get_settings


def _secret() -> bytes:
    raw = (get_settings().weishu_token or "").strip() or "weishu-media-dev"
    return raw.encode("utf-8")


def _digest(work_id: int, filename: str, exp: int) -> str:
    msg = f"{int(work_id)}:{filename}:{int(exp)}".encode("utf-8")
    return hmac.new(_secret(), msg, hashlib.sha256).hexdigest()[:32]


def _stable_exp(ttl_h: float) -> int:
    """同一时间窗内签名不变，避免轮询每次换 URL、浏览器反复重下成片。"""
    ttl = max(3600, int(float(ttl_h) * 3600))
    bucket = min(ttl, 6 * 3600)
    now = int(time.time())
    exp = ((now // bucket) + 1) * bucket
    if exp - now < 900:
        exp += bucket
    return exp


def signed_card_url(work_id: int, filename: str, *, hours: float | None = None) -> str:
    settings = get_settings()
    ttl_h = hours
    if ttl_h is None:
        ttl_h = float(getattr(settings, "weishu_media_sign_hours", 24) or 24)
    ttl_h = max(0.25, float(ttl_h))
    exp = _stable_exp(ttl_h)
    sig = _digest(work_id, filename, exp)
    return f"/media/works/{work_id}/cards/{filename}?exp={exp}&sig={sig}"


def verify_card_signature(
    work_id: int,
    filename: str,
    *,
    exp: int | None,
    sig: str | None,
) -> bool:
    if not exp or not sig:
        return False
    try:
        exp_i = int(exp)
    except (TypeError, ValueError):
        return False
    if exp_i < int(time.time()):
        return False
    expected = _digest(work_id, filename, exp_i)
    got = (sig or "").strip().lower()
    return hmac.compare_digest(expected, got)
