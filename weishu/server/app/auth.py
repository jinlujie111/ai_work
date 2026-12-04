from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import get_settings

_bearer = HTTPBearer(auto_error=False)


def require_token(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> None:
    settings = get_settings()
    expected = (settings.weishu_token or "").strip()
    if not expected:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "服务端未配置 WEISHU_TOKEN")
    got = (creds.credentials if creds else "").strip()
    if got != expected:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "未授权，请先填写访问令牌")
