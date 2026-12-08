"""技能市场 API。"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..auth import get_current_user
from ..db import get_db
from ..market_service import (
    bump_use_count,
    list_market_categories,
    list_market_items,
    market_item_to_plan_data,
    serialize_market_item,
)
from ..models import Goal, PlanVersion, SkillMarketItem, User
from ..workflows.plan import FREE_GOAL_LIMIT, goal_quota_info, serialize_goal
from ..workflows.fallback import today_str
import json

router = APIRouter(prefix="/api/market", tags=["market"])


def _modules_of(item: SkillMarketItem) -> list:
    from ..market_service import _loads

    blob = _loads(item.modules_json, {})
    if isinstance(blob, list):
        return blob
    mods = blob.get("modules") or []
    return mods if isinstance(mods, list) else []


def _enrich_market_item_for_user(
    db: Session, user: User, item: SkillMarketItem, *, detail: bool = False
) -> dict:
    """列表/详情：补预估天数 + 用户是否已拥有该技能目标。"""
    from ..market_service import estimate_module_days
    from ..workflows.goal_dedupe import find_existing_user_goal

    out = serialize_market_item(item, detail=detail)
    minutes = int(user.daily_minutes_weekday or 60)
    mods = _modules_of(item)
    days = estimate_module_days(mods, daily_minutes=minutes) if mods else 14
    out["estimated_days"] = days
    existing = find_existing_user_goal(
        db,
        user.id,
        raw_text=item.title or "",
        title=item.title or "",
        skill_name=item.skill_name or "",
        market_id=item.id,
    )
    if existing:
        out["owned"] = True
        out["owned_goal_id"] = existing.id
        out["owned_status"] = existing.status
    else:
        out["owned"] = False
        out["owned_goal_id"] = 0
        out["owned_status"] = ""
    return out


@router.get("")
def market_list(
    q: str = Query(default=""),
    domain: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    categories = list_market_categories(db)
    items = list_market_items(db, q=q, domain=domain, limit=80)
    return {
        "items": [_enrich_market_item_for_user(db, user, it) for it in items],
        "categories": categories,
        # 兼容旧前端
        "domains": [c["key"] for c in categories],
        "total": len(items),
    }


@router.get("/{item_id}")
def market_detail(
    item_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = db.get(SkillMarketItem, item_id)
    if not item or item.status != "active":
        raise HTTPException(status_code=404, detail="not found")
    return {"item": _enrich_market_item_for_user(db, user, item, detail=True)}


@router.post("/{item_id}/use")
def market_use(
    item_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """从技能市场一键生成待确认草案（不走大模型）。"""
    item = db.get(SkillMarketItem, item_id)
    if not item or item.status != "active":
        raise HTTPException(status_code=404, detail="not found")

    from ..workflows.goal_dedupe import find_existing_user_goal, reused_goal_payload

    # 已有同技能目标 → 跳转已有，不重复创建
    existing = find_existing_user_goal(
        db,
        user.id,
        raw_text=item.title,
        title=item.title,
        skill_name=item.skill_name,
        market_id=item.id,
    )
    if existing:
        return reused_goal_payload(db, existing, market_id=item.id)

    quota = goal_quota_info(db, user)
    if not quota["is_member"] and quota["remaining"] <= 0:
        raise HTTPException(
            status_code=400,
            detail=(
                f"免费用户最多保留 {FREE_GOAL_LIMIT} 个目标"
                "（进行中/暂停/已完成/待确认/已终止均计入，终止不释放）。"
            ),
        )

    # 与「我的」每日可用时间对齐，按模块量估算截止日（禁止写成当天）
    minutes = int(user.daily_minutes_weekday or 60)
    data = market_item_to_plan_data(
        item,
        raw_text=item.title,
        baseline="",
        daily_minutes=minutes,
    )
    g = data["goal"]
    modules_blob = {
        "skill_categories": data.get("skill_categories") or [],
        "skill_overview": data.get("skill_overview") or "",
        "skill_scenarios": data.get("skill_scenarios") or [],
        "modules": data.get("modules") or [],
    }
    start = g.get("start_date") or today_str()
    deadline = g.get("deadline") or start
    if deadline <= start:
        from ..market_service import estimate_module_days
        from ..workflows.fallback import add_days

        deadline = add_days(
            start,
            estimate_module_days(modules_blob.get("modules") or [], daily_minutes=minutes),
        )
    goal = Goal(
        user_id=user.id,
        title=g.get("title") or item.title,
        description=g.get("description") or item.skill_overview,
        goal_type=item.domain or "generic",
        baseline=g.get("baseline") or "未说明",
        daily_minutes=minutes,
        start_date=start,
        deadline=deadline,
        status="planning",
        completion_criteria=g.get("completion_criteria") or "",
        resources_json=item.resources_json or "[]",
        learning_path_json=item.learning_path_json or "{}",
        modules_json=json.dumps(modules_blob, ensure_ascii=False),
        plan_source="market",
        market_item_id=item.id,
    )
    db.add(goal)
    db.flush()
    bump_use_count(db, item)
    db.add(
        PlanVersion(
            goal_id=goal.id,
            version=1,
            reason="技能市场选用",
            snapshot_json=json.dumps(
                {
                    "phase": "modules",
                    "source": "market",
                    "market_id": item.id,
                    **modules_blob,
                },
                ensure_ascii=False,
            ),
        )
    )
    db.commit()
    db.refresh(goal)
    return {
        "goal": serialize_goal(goal),
        "skill_overview": modules_blob["skill_overview"],
        "skill_scenarios": modules_blob["skill_scenarios"],
        "modules": modules_blob["modules"],
        "analysis": {"source": "market", "market_id": item.id, "phase": "modules"},
    }
