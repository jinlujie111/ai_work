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

    from app.compose import (
        _trim_illustration_margins,
        compose_caption,
        ensure_caption_marks,
        strip_caption_marks,
    )
    from PIL import Image as _PILCompose
    from PIL import ImageDraw as _PILDraw

    assert strip_caption_marks("门口的**暖灯**还亮着") == "门口的暖灯还亮着"
    auto = ensure_caption_marks("昨晚切洋葱，刀一滑，指甲盖削掉一小块。")
    assert "**切洋葱**" in auto, auto
    assert "**指甲盖**" in auto, auto
    assert "**刀**" not in auto, auto  # 单字不再自动标红
    soft_auto = ensure_caption_marks("门口的灯还亮着。")
    assert "**灯**" not in soft_auto, soft_auto
    with tempfile.TemporaryDirectory() as td:
        raw = Path(td) / "raw.png"
        out = Path(td) / "out.jpg"
        _PILCompose.new("RGB", (800, 900), (220, 210, 200)).save(raw)
        compose_caption(
            raw,
            out,
            "昨晚**切洋葱**，刀一滑。你家药箱里，**还留着**那种创可贴吗？",
        )
        assert out.exists() and out.stat().st_size > 2000
        composed = _PILCompose.open(out).convert("RGB")
        assert composed.size == (1080, 1440), composed.size
        # 暖纸底：左上角不应是纯白
        sample = composed.getpixel((20, 20))
        assert sample[0] > 240 and sample[2] < 250, sample
    from app.compose import _fit_illustration_below_caption

    portrait = _PILCompose.new("RGB", (1080, 1440), (210, 200, 190))
    portrait.paste(_PILCompose.new("RGB", (1080, 180), (200, 40, 40)), (0, 0))
    portrait.paste(_PILCompose.new("RGB", (1080, 180), (40, 40, 180)), (0, 1260))
    fitted = _fit_illustration_below_caption(portrait, 1080, 1080)
    head_px = fitted.getpixel((540, 12))
    foot_px = fitted.getpixel((540, 1060))
    assert head_px[0] > 160 and head_px[1] < 80, head_px
    # 脚下的蓝条被裁掉，槽底应仍是身体，不是蓝条
    assert foot_px[0] > foot_px[2], foot_px

    # 顶部标记：trim / compose 不得吃掉头顶
    marker = _PILCompose.new("RGB", (900, 900), (236, 228, 210))
    draw_m = _PILDraw.Draw(marker)
    draw_m.rectangle((0, 0, 899, 28), fill=(200, 40, 40))
    draw_m.rectangle((80, 80, 820, 820), outline=(40, 40, 40), width=6)
    trimmed = _trim_illustration_margins(marker)
    assert trimmed.getpixel((450, 8))[0] > 160, trimmed.getpixel((450, 8))
    assert trimmed.size[0] >= 800 and trimmed.size[1] >= 800, trimmed.size
    with tempfile.TemporaryDirectory() as td:
        raw_m = Path(td) / "marker.png"
        out_m = Path(td) / "marker.jpg"
        marker.save(raw_m)
        compose_caption(raw_m, out_m, "门口的灯还亮着。")
        card = _PILCompose.open(out_m).convert("RGB")
        assert card.size == (1080, 1440), card.size
        # 字下插画顶部仍应看到红条
        found_red = False
        for y in range(290, 460):
            px = card.getpixel((540, y))
            if px[0] > 160 and px[1] < 90 and px[2] < 90:
                found_red = True
                break
        assert found_red, "compose lost top marker"
    print("compose keyword accent ok")

    from app.image_gen import normalize_portrait_45

    with tempfile.TemporaryDirectory() as td:
        sq = Path(td) / "square.png"
        _PILCompose.new("RGB", (2048, 2048), (180, 160, 140)).save(sq)
        normalize_portrait_45(sq)
        w, h = _PILCompose.open(sq).size
        assert (w, h) == (1080, 1440), (w, h)
        wide = Path(td) / "lookbook.png"
        _PILCompose.new("RGB", (1920, 1080), (200, 200, 200)).save(wide)
        normalize_portrait_45(wide)
        assert _PILCompose.open(wide).size == (1920, 1080)
        tall = Path(td) / "tall.png"
        tall_img = _PILCompose.new("RGB", (1080, 1920), (210, 200, 190))
        tall_img.paste(_PILCompose.new("RGB", (1080, 80), (200, 40, 40)), (0, 0))
        tall_img.save(tall)
        normalize_portrait_45(tall)
        kept = _PILCompose.open(tall)
        assert kept.size == (1080, 1440), kept.size
        assert kept.getpixel((540, 8))[0] > 160, kept.getpixel((540, 8))
        sq_top = Path(td) / "square_top.png"
        sq_img = _PILCompose.new("RGB", (1024, 1024), (210, 200, 190))
        sq_img.paste(_PILCompose.new("RGB", (1024, 60), (200, 40, 40)), (0, 0))
        sq_img.save(sq_top)
        normalize_portrait_45(sq_top)
        kept_sq = _PILCompose.open(sq_top)
        assert kept_sq.size == (1080, 1440), kept_sq.size
        assert kept_sq.getpixel((540, 8))[0] > 160, kept_sq.getpixel((540, 8))
    print("normalize portrait 3:4 ok")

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
    # 无场景过滤时：定妆 + 最近 max_history 张
    refs15 = collect_ref_paths(ref_wid, fake_cards, for_index=15, max_history=8)
    assert refs15[0].name == LOOKBOOK_RAW_NAME
    assert len(refs15) == 1 + 8, len(refs15)
    assert [p.name for p in refs15[1:]] == [f"{i:02d}_raw.png" for i in range(7, 15)]
    refs4 = collect_ref_paths(ref_wid, fake_cards, for_index=4, max_history=3)
    assert [p.name for p in refs4] == [LOOKBOOK_RAW_NAME, "01_raw.png", "02_raw.png", "03_raw.png"]
    print("lookbook sliding refs ok", MAX_REF_IMAGES)

    from app.service import (
        _character_names,
        _names_mentioned_in_scene,
        collect_ref_paths,
        lookbook_refs_for_scene,
    )
    from app.prompts import CAST_CONTROL_PROMPT
    from app.config import get_settings as _gs
    from PIL import Image as _PILImage

    assert _character_names("父亲｜约50｜蓝夹克；成年我｜约28｜灰T恤") == ["父亲", "成年我"]
    assert _names_mentioned_in_scene("本镜仅出现：成年我、主管。工位", ["父亲", "成年我", "主管"]) == [
        "成年我",
        "主管",
    ]
    # 别名：定妆「成年儿子」↔ 分镜「成年我」
    assert _names_mentioned_in_scene(
        "本镜仅出现：成年我、主管。工位",
        ["父亲", "成年儿子", "童年我"],
    ) == ["成年儿子"]
    assert "未点名" in CAST_CONTROL_PROMPT
    # 空镜 / 认不出人 → 不传 lookbook 图
    assert lookbook_refs_for_scene(ref_wid, "甲｜青年｜A；乙｜中年｜B", "本镜仅出现：无人物。静物") == []
    assert lookbook_refs_for_scene(ref_wid, "甲｜青年｜A；乙｜中年｜B", "办公室日光灯") == []
    # 横排 lookbook → 只裁出场者，文件名含 lookbook_crop_
    wide = _PILImage.new("RGB", (900, 400), (240, 240, 240))
    wide.save(cdir / LOOKBOOK_RAW_NAME)
    crops = lookbook_refs_for_scene(
        ref_wid,
        "甲｜青年｜A；乙｜中年｜B；丙｜少年｜C",
        "本镜仅出现：甲、丙。办公室",
    )
    assert len(crops) == 2, crops
    assert all(p.exists() and "lookbook_crop_" in p.name for p in crops)
    from app.image_gen import _is_lookbook_ref_path

    assert all(_is_lookbook_ref_path(p) for p in crops)
    # 竖图群像 → 仍传整张定妆（避免零参考）
    tall = _PILImage.new("RGB", (400, 900), (240, 240, 240))
    tall.save(cdir / LOOKBOOK_RAW_NAME)
    tall_refs = lookbook_refs_for_scene(
        ref_wid,
        "甲｜青年｜A；乙｜中年｜B；丙｜少年｜C",
        "本镜仅出现：甲。办公室",
    )
    assert len(tall_refs) == 1 and tall_refs[0].name == LOOKBOOK_RAW_NAME
    # 历史参考需出场重叠
    wide.save(cdir / LOOKBOOK_RAW_NAME)
    hist = collect_ref_paths(
        ref_wid,
        fake_cards,
        for_index=5,
        lookbook_paths=crops,
        characters="甲｜青年｜A；乙｜中年｜B；丙｜少年｜C",
        scene="本镜仅出现：甲、丙。办公室",
        max_history=3,
    )
    assert crops[0] in hist or any("lookbook_crop_" in p.name for p in hist)
    from app.image_gen import _error_looks_like_ref_reject

    assert not _error_looks_like_ref_reject(400, "invalid image size 1080x1350")
    assert _error_looks_like_ref_reject(400, "images not supported")
    s = _gs()
    if s.uses_mao88888():
        _ = s.image_api_key()
    print("lookbook cast crop ok")

    schema_paths = set((app.openapi().get("paths") or {}).keys())
    assert "/api/works/{work_id}/lookbook/approve" in schema_paths
    assert "/api/works/{work_id}/lookbook/regen" in schema_paths
    print("lookbook routes ok")

    from app.story import (
        _ensure_closeup_scene,
        validate_opening_caption,
        validate_resonance_question,
        validate_story_payload,
    )
    from app.publish_pack import cover_first_card_order

    kept = _ensure_closeup_scene("本镜仅出现：成年我。远景，全身站在厨房切菜")
    assert "远景" in kept and "全身站在" in kept, kept
    assert "头与双肩撑满" not in kept
    from app.prompts import SHOT_FOLLOW_PROMPT, NEGATIVE_PROMPT, build_image_prompt

    packed = build_image_prompt(
        characters="成年我｜约28｜灰夹克",
        scene="本镜仅出现：成年我。中远景，站在老屋院子里",
    )
    fp = packed["final_prompt"]
    assert fp.find(SHOT_FOLLOW_PROMPT[:8]) < fp.find("具体场景描述")
    assert "景别锁" not in fp
    assert "不要远景" not in NEGATIVE_PROMPT
    assert "中近景胸像" not in fp
    assert validate_opening_caption("那是一个平常的夜晚") 
    assert validate_opening_caption("凌晨一点，我妈往包里塞水果") == []
    ordered = cover_first_card_order(
        [
            {"index": 1, "status": "ready", "caption": "a"},
            {"index": 2, "status": "ready", "caption": "b"},
            {"index": 3, "status": "ready", "caption": "问？"},
        ]
    )
    assert [c["index"] for c in ordered] == [3, 1, 2], ordered
    print("cover-first + closeup helpers ok")

    bad = validate_story_payload("父爱如山", "短", "", "")
    assert any("鸡汤" in x or "标题" in x for x in bad), bad
    # 单线叙事（无小时候闪回）也应过验收
    body = (
        "凌晨一点，电话响了，是老爸说水果到了，让我下楼拿。"
        "玄关灯还亮着，塑料袋勒进手指，我蹲着重新打结。"
        "袋子里苹果还带着冰碴，像刚从冷库拖出来。"
    ) * 6
    good_story = body + "\n\n门口的灯还亮着。你家那盏，还亮着吗？"
    ok = validate_story_payload(
        "半夜被老爸的水果电话叫醒",
        good_story,
        "被父母的深夜关心突然戳到",
        "门口暖灯与未接的下一通电话",
    )
    assert ok == [], ok
    assert not any("双时间" in x or "时间线" in x for x in ok)
    no_q = validate_story_payload(
        "半夜被老爸的水果电话叫醒",
        body + "\n\n门口的灯还亮着，那味道好像还在。",
        "被父母的深夜关心突然戳到",
        "门口暖灯与未接的下一通电话",
    )
    assert any("？" in x or "疑问" in x for x in no_q), no_q
    preachy = validate_resonance_question("你会懂吗？", label="末卡旁白")
    assert preachy, preachy
    cap_ok = validate_resonance_question("铁皮盒里，你放的是什么？", label="末卡旁白")
    assert cap_ok == [], cap_ok
    weak_title = validate_story_payload(
        "温暖的家",
        good_story,
        "被父母的深夜关心突然戳到",
        "门口暖灯与未接的下一通电话",
    )
    assert any("钩子" in x or "鸡汤" in x for x in weak_title), weak_title
    print("story hook validate ok")

    from app.story import FREEFORM_INSPIRATION, _story_user_prompt, normalize_manual_story

    free_u = _story_user_prompt("", freeform=True)
    assert "直接写" in free_u and "用户灵感" not in free_u
    insp_u = _story_user_prompt("凌晨切洋葱", freeform=False)
    assert "用户灵感" in insp_u and "切洋葱" in insp_u
    assert FREEFORM_INSPIRATION
    try:
        normalize_manual_story("", "太短", [])
        raise AssertionError("short manual story should fail")
    except ValueError as exc:
        assert "40" in str(exc)
    packed = normalize_manual_story("", "夜" * 40, ["亲情", "", "#旧时光"])
    assert packed["title"]
    assert len(packed["story"]) == 40
    assert packed["topics"] == ["亲情", "旧时光"]
    try:
        normalize_manual_story("标" * 41, "夜" * 40, [])
        raise AssertionError("long title should fail")
    except ValueError as exc:
        assert "40" in str(exc)
    print("manual story normalize ok")

    print("ALL SMOKE CHECKS PASSED")


if __name__ == "__main__":
    main()
