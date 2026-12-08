"""HTTP / DB 冒烟（不依赖外网生图）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))

from fastapi.testclient import TestClient

from app.config import WORKS_DIR, get_settings
from app.db import SessionLocal, init_db
from app.job_control import claim_work_status, clear_cancel, is_cancel_requested, request_cancel
from app.main import app
from app.media_sign import signed_card_url
from app.models import Work
from app.cards_util import card_is_ready
from app.compose import recompose_work_cards
from app.schemas import WorkOut
from app.publish_pack import work_dir


def main() -> None:
    c = TestClient(app)
    s = get_settings()
    fails: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        if cond:
            print("OK ", name)
        else:
            print("FAIL", name, detail)
            fails.append(name)

    r = c.get("/api/health")
    check("health", r.status_code == 200 and r.json().get("ok") is True)
    check("health no leak", "image_provider" not in r.json())
    r = c.get("/api/health/detail")
    check("health detail auth", r.status_code == 401)

    r = c.post("/api/auth/login", json={"username": s.weishu_username, "password": "bad"})
    check("login reject", r.status_code == 401)

    r = c.post(
        "/api/auth/login",
        json={"username": s.weishu_username, "password": s.weishu_password},
    )
    check("login ok", r.status_code == 200)
    body = r.json()
    sess = body.get("token")
    check("session != master", bool(sess) and sess != s.weishu_token)
    check("expires_at", isinstance(body.get("expires_at"), int))

    r = c.get("/api/works", headers={"Authorization": f"Bearer {sess}"})
    check("session auth", r.status_code == 200)
    r = c.get("/api/works", headers={"Authorization": f"Bearer {s.weishu_token}"})
    check("master auth", r.status_code == 200)
    r = c.get("/api/works")
    check("no token 401", r.status_code == 401)

    r = c.post("/api/auth/logout", headers={"Authorization": f"Bearer {sess}"})
    check("logout", r.status_code == 200)
    r = c.get("/api/works", headers={"Authorization": f"Bearer {sess}"})
    check("session revoked", r.status_code == 401)

    cards = WORKS_DIR / "1" / "cards"
    cards.mkdir(parents=True, exist_ok=True)
    (cards / "01.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    pub = WORKS_DIR / "1" / "publish"
    pub.mkdir(parents=True, exist_ok=True)
    (pub / "meta.json").write_text('{"secret":1}', encoding="utf-8")
    (WORKS_DIR / "1" / "publish.zip").write_bytes(b"PK")

    r = c.get("/media/works/1/cards/01.jpg")
    check("media unsigned 401", r.status_code == 401, str(r.status_code))
    signed = signed_card_url(1, "01.jpg")
    r = c.get(signed)
    check("media signed open", r.status_code == 200, str(r.status_code))
    r = c.get(
        "/media/works/1/cards/01.jpg",
        headers={"Authorization": f"Bearer {s.weishu_token}"},
    )
    check("media bearer open", r.status_code == 200, str(r.status_code))
    for p in (
        "/media/works/1/publish/meta.json",
        "/media/works/1/publish.zip",
        "/media/works/1/cards/../publish/meta.json",
    ):
        r = c.get(p)
        check(f"block {p}", r.status_code in (404, 405, 422), str(r.status_code))

    init_db()
    db = SessionLocal()
    try:
        w = Work(status="cards_ready", inspiration="t", title="t", story="s", progress_message="")
        db.add(w)
        db.commit()
        db.refresh(w)
        wid = w.id
        ok1 = claim_work_status(
            db, wid, from_status="cards_ready", to_status="cards_generating", progress="a"
        )
        ok2 = claim_work_status(
            db, wid, from_status="cards_ready", to_status="cards_generating", progress="b"
        )
        check("claim first", ok1 is True)
        check("claim second blocked", ok2 is False)
        w2 = db.get(Work, wid)
        check("status generating", w2 is not None and w2.status == "cards_generating")
        request_cancel(wid)
        check("cancel set", is_cancel_requested(wid))
        clear_cancel(wid)

        # WorkOut disk override: failed card + existing jpg still becomes ready?
        w2.status = "cards_failed"
        w2.set_cards(
            [
                {
                    "index": 1,
                    "status": "failed",
                    "error": "boom",
                    "caption": "x",
                }
            ]
        )
        db.commit()
        db.refresh(w2)
        # plant file for this work id
        wcards = WORKS_DIR / str(wid) / "cards"
        wcards.mkdir(parents=True, exist_ok=True)
        (wcards / "01.jpg").write_bytes(b"\xff\xd8\xff\xd9")
        out = WorkOut.from_orm_work(w2)
        card0 = (out.cards or [None])[0]
        check(
            "WorkOut keeps failed status",
            card0 is not None and card0.status == "failed",
            f"status={getattr(card0,'status',None)}",
        )
        check(
            "failed card may still expose signed url",
            card0 is not None
            and bool(card0.image_url)
            and "sig=" in (card0.image_url or ""),
            f"url={getattr(card0,'image_url',None)}",
        )
        check("card_is_ready false for failed", not card_is_ready({"status": "failed", "image_url": "/x"}))
        check("card_is_ready true only ready", card_is_ready({"status": "ready"}))

        # recompose 不得把 failed 复活
        raw = WORKS_DIR / str(wid) / "cards" / "01_raw.png"
        raw.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
        try:
            from PIL import Image

            Image.new("RGB", (64, 64), (200, 180, 160)).save(raw)
        except Exception:
            pass
        recomposed = recompose_work_cards(
            wid,
            [{"index": 1, "status": "failed", "error": "boom", "caption": "测"}],
            work_dir(wid),
        )
        check(
            "recompose keeps failed",
            recomposed and recomposed[0].get("status") == "failed",
            str(recomposed),
        )
    finally:
        db.close()

    r = c.post(
        "/api/auth/login",
        json={"username": s.weishu_username, "password": s.weishu_password},
        headers={"X-Forwarded-For": "1.1.1.1", "X-Real-IP": "127.0.0.1"},
    )
    check("login xff+xri", r.status_code == 200)

    print("---")
    if fails:
        print("FAILED", len(fails), fails)
        raise SystemExit(1)
    print("HTTP SMOKE PASSED")


if __name__ == "__main__":
    main()
