from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Goal, User
from ..timeutil import utc_now


FREE_GOAL_LIMIT = 20

# 先关闭会员：不提供开通，已有会员也不再放开名额。库里的会员字段保留，方便以后打开。
MEMBERSHIP_ENABLED = False


# 免费名额：历史上创建过的目标一律计入（进行中/暂停/已完成/待确认/已终止）
# 终止、放弃也不释放名额
QUOTA_STATUSES = ("active", "planning", "paused", "done", "terminated")


def _is_member(user: User) -> bool:
    """库里是否仍有未过期会员。产品开关关闭时不据此放开额度。"""
    if user.membership in ("month", "year", "member", "pro"):
        if user.membership_expires_at and user.membership_expires_at < utc_now():
            return False
        return True
    return False


def membership_grants(user: User) -> bool:
    return MEMBERSHIP_ENABLED and _is_member(user)


def quota_full_detail() -> str:
    return (
        f"最多保留 {FREE_GOAL_LIMIT} 个目标"
        "（进行中、暂停、已完成、待确认、已终止都计入）。"
        "终止或放弃不释放名额。"
    )


def count_quota_goals(db: Session, user_id: int) -> int:
    # 含已终止：硬删除会漏计历史名额，故放弃/终止一律软终止留档
    # 收集箱（快速待办）不占学习目标免费名额
    from .inbox import INBOX_GOAL_TYPE

    return (
        db.query(Goal)
        .filter(Goal.user_id == user_id, Goal.goal_type != INBOX_GOAL_TYPE)
        .count()
    )


def goal_quota_info(db: Session, user: User) -> dict:
    used = count_quota_goals(db, user.id)
    if membership_grants(user):
        return {
            "is_member": True,
            "limit": None,
            "used": used,
            "remaining": None,
        }
    remaining = max(0, FREE_GOAL_LIMIT - used)
    return {
        "is_member": False,
        "limit": FREE_GOAL_LIMIT,
        "used": used,
        "remaining": remaining,
    }
