from __future__ import annotations

import secrets
import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..auth import require_token
from ..config import get_settings
from ..sessions import create_session, revoke_session

router = APIRouter(prefix="/api/auth", tags=["auth"])

_FAIL_WINDOW_SEC = 600.0
_FAIL_LIMIT = 8
_LOCK_SEC = 300.0
_failures: dict[str, list[float]] = defaultdict(list)
_locked_until: dict[str, float] = {}


class LoginIn(BaseModel):
    username: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=128)


def _eq(a: str, b: str) -> bool:
    a_b = a.encode("utf-8")
    b_b = b.encode("utf-8")
    if len(a_b) != len(b_b):
        return False
    return secrets.compare_digest(a_b, b_b)


def _client_key(request: Request) -> str:
    # 优先 Nginx 写入的真实 IP，勿信客户端自带的 XFF 首段
    real = (request.headers.get("x-real-ip") or "").strip()
    if real:
        return real
    forwarded = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        # 取最右端（最靠近我们的代理追加的）
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _prune_failures(key: str, now: float) -> list[float]:
    window_start = now - _FAIL_WINDOW_SEC
    kept = [t for t in _failures.get(key, []) if t >= window_start]
    _failures[key] = kept
    return kept


@router.post("/login")
def login(body: LoginIn, request: Request):
    settings = get_settings()
    user = (settings.weishu_username or "").strip()
    pwd = (settings.weishu_password or "").strip()
    master = (settings.weishu_token or "").strip()
    if not user or not pwd:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "未配置登录账号")
    if not master:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "服务端未配置 WEISHU_TOKEN")

    key = _client_key(request)
    now = time.monotonic()
    until = _locked_until.get(key, 0.0)
    if until > now:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"登录尝试过多，请 {int(until - now) + 1} 秒后再试",
        )

    u_in = (body.username or "").strip()
    p_in = (body.password or "").strip()
    if not (_eq(u_in, user) and _eq(p_in, pwd)):
        fails = _prune_failures(key, now)
        fails.append(now)
        _failures[key] = fails
        if len(fails) >= _FAIL_LIMIT:
            _locked_until[key] = now + _LOCK_SEC
            _failures[key] = []
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"登录失败次数过多，请 {_LOCK_SEC:.0f} 秒后再试",
            )
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")

    _failures.pop(key, None)
    _locked_until.pop(key, None)
    token, expires_at = create_session()
    hours = max(1.0, float(getattr(settings, "weishu_session_hours", 168) or 168))
    return {
        "ok": True,
        "token": token,
        "username": user,
        "expires_at": int(expires_at),
        "expires_in_hours": hours,
    }


@router.post("/logout")
def logout(token: str = Depends(require_token)):
    revoke_session(token)
    return {"ok": True}
