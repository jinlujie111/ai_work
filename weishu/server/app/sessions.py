"""登录会话 Token（短期有效，可注销）；仍兼容 .env 中的静态 WEISHU_TOKEN。

会话绑定主 Token 指纹：轮换 WEISHU_TOKEN 后旧会话立即失效。
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from .config import DATA_DIR, get_settings

logger = logging.getLogger("weishu.sessions")

_lock = threading.Lock()
_sessions: dict[str, dict[str, Any]] = {}  # token -> {exp, v}
_loaded = False


def _path() -> Path:
    return DATA_DIR / "sessions.json"


def _master_fingerprint() -> str:
    raw = (get_settings().weishu_token or "").strip()
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    path = _path()
    fp = _master_fingerprint()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            now = time.time()
            for tok, val in (raw or {}).items():
                if not isinstance(tok, str) or not tok:
                    continue
                # 兼容旧格式 token -> expires_float：一律作废，强制重登
                if isinstance(val, (int, float)):
                    continue
                if not isinstance(val, dict):
                    continue
                try:
                    exp_f = float(val.get("exp"))
                except (TypeError, ValueError):
                    continue
                if exp_f <= now:
                    continue
                if str(val.get("v") or "") != fp:
                    continue
                _sessions[tok] = {"exp": exp_f, "v": fp}
        except Exception:  # noqa: BLE001
            logger.exception("load sessions failed")
    _loaded = True


def _persist() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    fp = _master_fingerprint()
    alive = {
        k: v
        for k, v in _sessions.items()
        if isinstance(v, dict) and float(v.get("exp") or 0) > now and str(v.get("v") or "") == fp
    }
    _sessions.clear()
    _sessions.update(alive)
    _path().write_text(json.dumps(alive), encoding="utf-8")


def create_session() -> tuple[str, float]:
    """返回 (token, expires_at_unix)。"""
    settings = get_settings()
    hours = max(1.0, float(getattr(settings, "weishu_session_hours", 168) or 168))
    token = secrets.token_urlsafe(32)
    expires = time.time() + hours * 3600.0
    with _lock:
        _ensure_loaded()
        _sessions[token] = {"exp": expires, "v": _master_fingerprint()}
        _persist()
    return token, expires


def revoke_session(token: str) -> None:
    tok = (token or "").strip()
    if not tok:
        return
    with _lock:
        _ensure_loaded()
        if tok in _sessions:
            _sessions.pop(tok, None)
            _persist()


def revoke_all_sessions() -> int:
    """主 Token 轮换时可选调用；清空全部会话。"""
    with _lock:
        _ensure_loaded()
        n = len(_sessions)
        _sessions.clear()
        _persist()
        return n


def is_session_valid(token: str) -> bool:
    tok = (token or "").strip()
    if not tok:
        return False
    with _lock:
        _ensure_loaded()
        info = _sessions.get(tok)
        if not isinstance(info, dict):
            return False
        if str(info.get("v") or "") != _master_fingerprint():
            _sessions.pop(tok, None)
            _persist()
            return False
        exp = float(info.get("exp") or 0)
        if exp <= time.time():
            _sessions.pop(tok, None)
            _persist()
            return False
        return True
