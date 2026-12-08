from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from ..config import get_settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(default="", max_length=64)
    password: str = Field(default="", max_length=128)


def _eq(a: str, b: str) -> bool:
    a_b = a.encode("utf-8")
    b_b = b.encode("utf-8")
    if len(a_b) != len(b_b):
        return False
    return secrets.compare_digest(a_b, b_b)


@router.post("/login")
def login(body: LoginIn):
    settings = get_settings()
    user = (settings.weishu_username or "").strip()
    pwd = (settings.weishu_password or "").strip()
    token = (settings.weishu_token or "").strip()
    if not user or not pwd:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "未配置登录账号")
    if not token:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "服务端未配置 WEISHU_TOKEN")

    u_in = (body.username or "").strip()
    p_in = (body.password or "").strip()
    if not (_eq(u_in, user) and _eq(p_in, pwd)):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "用户名或密码错误")

    return {"ok": True, "token": token, "username": user}
