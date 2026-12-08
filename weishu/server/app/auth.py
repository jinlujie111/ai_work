from __future__ import annotations

import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import get_settings
from .sessions import is_session_valid

_bearer = HTTPBearer(auto_error=False)


def _eq(a: str, b: str) -> bool:
    a_b = a.encode("utf-8")
    b_b = b.encode("utf-8")
    if len(a_b) != len(b_b):
        return False
    return secrets.compare_digest(a_b, b_b)


def require_token(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str:
    """校验会话 Token 或静态 WEISHU_TOKEN；返回已验证的 token 字符串。"""
    settings = get_settings()
    master = (settings.weishu_token or "").strip()
    if not master:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "服务端未配置 WEISHU_TOKEN")
    got = (creds.credentials if creds else "").strip()
    if not got:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未授权，请先登录")
    if is_session_valid(got):
        return got
    if _eq(got, master):
        return got
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未授权，请先登录")
