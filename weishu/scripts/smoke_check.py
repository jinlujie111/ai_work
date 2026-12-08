"""本地冒烟：导入、健康逻辑、会话、媒体路径、条件抢占、占位字体。不依赖外网生图。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))


def main() -> None:
    from app import image_gen
    from app.auth import require_token
    from app.config import WORKS_DIR, get_settings
    from app.job_control import claim_work_status, clear_cancel, request_cancel, is_cancel_requested
    from app.main import app, health, media_work_card
    from app.sessions import create_session, is_session_valid, revoke_session
    from app.service import _publish_progress, prepare_publish
    from fastapi import HTTPException

    settings = get_settings()
    print("settings", settings.app_env, settings.image_provider_name(), settings.resolve_wanx_model())

    h = health()
    assert h.get("ok") is True
    assert "image_provider" not in h and "image_sequential" not in h
    print("health public minimal ok")

    from fastapi.testclient import TestClient
    from app.main import app as _app

    # detail 需登录：用 TestClient 验
    client = TestClient(_app)
    r = client.get("/api/health/detail")
    assert r.status_code == 401
    r = client.get(
        "/api/health/detail",
        headers={"Authorization": f"Bearer {settings.weishu_token}"},
    )
    assert r.status_code == 200
    detail = r.json()
    mode = (settings.image_mode or "").strip().lower()
    expect_seq = (
        image_gen.uses_wan27()
        and mode != "single"
        and bool(settings.image_api_key())
        and settings.supports_sequential_images()
    )
    assert detail.get("image_sequential") is expect_seq, (
        detail.get("image_sequential"),
        expect_seq,
    )
    print("health.detail.image_sequential", detail.get("image_sequential"), "ok")

    from app.sessions import _master_fingerprint, _sessions, _lock, _persist

    tok, exp = create_session()
    assert is_session_valid(tok)
    # 模拟主 Token 指纹变化：会话应失效
    with _lock:
        if tok in _sessions:
            _sessions[tok]["v"] = "deadbeefdeadbeef"
            _persist()
    assert not is_session_valid(tok)
    tok2, exp2 = create_session()
    assert is_session_valid(tok2)
    assert _master_fingerprint()
    revoke_session(tok2)
    assert not is_session_valid(tok2)
    print("session create/revoke/fingerprint ok", "exp", int(exp2))

    # 取消标记：request 后不应被「新逻辑」在 worker 开头清掉（此处只验文件）
    wid = 999001
    clear_cancel(wid)
    request_cancel(wid)
    assert is_cancel_requested(wid)
    clear_cancel(wid)
    assert not is_cancel_requested(wid)
    print("cancel flag ok")

    # 媒体路由：签名 / Bearer；禁止非图片与路径穿越
    from app.media_sign import signed_card_url, verify_card_signature
    from starlette.requests import Request
    from starlette.datastructures import Headers

    cards = WORKS_DIR / "1" / "cards"
    cards.mkdir(parents=True, exist_ok=True)
    img = cards / "01.jpg"
    if not img.exists():
        img.write_bytes(b"\xff\xd8\xff\xd9")  # minimal jpeg-ish

    signed = signed_card_url(1, "01.jpg")
    assert "sig=" in signed and "exp=" in signed
    from urllib.parse import urlparse, parse_qs

    q = parse_qs(urlparse(signed).query)
    assert verify_card_signature(1, "01.jpg", exp=int(q["exp"][0]), sig=q["sig"][0])

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/media/works/1/cards/01.jpg",
        "headers": Headers({}).raw,
        "query_string": f"exp={q['exp'][0]}&sig={q['sig'][0]}".encode(),
    }
    req = Request(scope)
    resp = media_work_card(1, "01.jpg", req, exp=int(q["exp"][0]), sig=q["sig"][0])
    assert Path(resp.path).resolve() == img.resolve()

    scope_bad = {
        "type": "http",
        "method": "GET",
        "path": "/media/works/1/cards/01.jpg",
        "headers": Headers({}).raw,
        "query_string": b"",
    }
    try:
        media_work_card(1, "01.jpg", Request(scope_bad), exp=None, sig=None)
        raise AssertionError("unsigned should 401")
    except HTTPException as exc:
        assert exc.status_code == 401

    try:
        media_work_card(1, "../publish/meta.json", req, exp=1, sig="x")
        raise AssertionError("path traversal should 404")
    except HTTPException as exc:
        assert exc.status_code == 404
    try:
        media_work_card(1, "meta.json", req, exp=1, sig="x")
        raise AssertionError("non-image should 404")
    except HTTPException as exc:
        assert exc.status_code == 404
    print("media route ok")

    # 占位字体：应能写出含项目字体的图（不抛）
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td) / "ph.png"
        import asyncio

        asyncio.run(image_gen.generate_placeholder("测试中文旁白", dest, caption="你好微述"))
        assert dest.exists() and dest.stat().st_size > 1000
    print("placeholder font ok")

    # OpenAPI 含 logout / media；且不再整目录挂载 works
    schema = app.openapi()
    paths = set((schema.get("paths") or {}).keys())
    assert "/api/auth/logout" in paths, paths
    assert "/api/auth/login" in paths
    assert "/media/works/{work_id}/cards/{filename}" in paths
    mounted = [r for r in app.routes if getattr(r, "name", "") == "media_works"]
    assert not mounted, "旧的 StaticFiles /media/works 挂载应已移除"
    print("routes ok", "/api/auth/logout", "media cards")

    # claim_work_status 可导入
    assert callable(claim_work_status)
    assert callable(prepare_publish)
    assert callable(_publish_progress)
    assert callable(require_token)

    # 定妆 + 滑动窗口参考：第 15 镜 = lookbook + 最近 8 张就绪卡
    from app.service import LOOKBOOK_RAW_NAME, MAX_REF_IMAGES, collect_ref_paths
    from app.publish_pack import cards_dir as _cards_dir

    ref_wid = 999002
    cdir = _cards_dir(ref_wid)
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / LOOKBOOK_RAW_NAME).write_bytes(b"\x89PNG\r\n\x1a\n")
    fake_cards = []
    for i in range(1, 15):
        raw = cdir / f"{i:02d}_raw.png"
        raw.write_bytes(b"\x89PNG\r\n\x1a\n")
        fake_cards.append({"index": i, "status": "ready", "image_path": f"cards/{i:02d}_raw.png"})
    refs15 = collect_ref_paths(ref_wid, fake_cards, for_index=15)
    assert len(refs15) == MAX_REF_IMAGES, len(refs15)
    assert refs15[0].name == LOOKBOOK_RAW_NAME
    assert [p.name for p in refs15[1:]] == [f"{i:02d}_raw.png" for i in range(7, 15)]
    refs4 = collect_ref_paths(ref_wid, fake_cards, for_index=4)
    assert [p.name for p in refs4] == [LOOKBOOK_RAW_NAME, "01_raw.png", "02_raw.png", "03_raw.png"]
    print("lookbook sliding refs ok", MAX_REF_IMAGES)

    schema_paths = set((app.openapi().get("paths") or {}).keys())
    assert "/api/works/{work_id}/lookbook/approve" in schema_paths
    assert "/api/works/{work_id}/lookbook/regen" in schema_paths
    print("lookbook routes ok")

    print("ALL SMOKE CHECKS PASSED")


if __name__ == "__main__":
    main()
