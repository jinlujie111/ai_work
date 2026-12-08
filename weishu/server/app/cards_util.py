"""卡片就绪/失败判定（前后端语义对齐：不以裸 image_url 冒充成功）。"""

from __future__ import annotations

from typing import Any


def card_is_failed(card: Any) -> bool:
    return isinstance(card, dict) and str(card.get("status") or "") == "failed"


def card_is_ready(card: Any) -> bool:
    """仅 status==ready 算就绪；failed 即使仍有图也不算。"""
    return isinstance(card, dict) and str(card.get("status") or "") == "ready"


def count_ready(cards: list | None) -> int:
    return sum(1 for c in cards or [] if card_is_ready(c))


def count_failed(cards: list | None) -> int:
    return sum(1 for c in cards or [] if card_is_failed(c))
