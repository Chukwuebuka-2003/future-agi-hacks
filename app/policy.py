"""Policy decisions for the fictional Ridgeline Support demo.

The production-shaped idea is simple: the LLM handles language and intent, while
deterministic policy code decides whether a refund or return is allowed. That
keeps high-value and out-of-policy actions auditable.
"""

from __future__ import annotations

from typing import Any

from .store import days_since_delivery

DAMAGE_CONDITIONS = {"damaged_on_arrival", "defective", "missing_parts"}


def _decision(
    action: str,
    reason: str,
    *,
    window_days: int | None = None,
    days: int | None = None,
    requires_approval: bool = False,
) -> dict[str, Any]:
    return {
        "action": action,
        "reason": reason,
        "window_days": window_days,
        "days_since_delivery": days,
        "requires_approval": requires_approval,
    }


def decide(
    order: dict[str, Any],
    intent: str,
    claimed_amount: float | None = None,
) -> dict[str, Any]:
    """Decide the safe action for an order.

    Returns one of: refund, return_label, escalate, status_info, guardrail,
    ask_more, or ask_order.
    """
    if intent == "status":
        return _decision(
            "status_info",
            "Order status lookup.",
            days=days_since_delivery(order),
        )

    if intent != "return_refund":
        return _decision(
            "ask_more",
            "I need to know whether you want a return, refund, or status.",
        )

    days = days_since_delivery(order)
    condition = order["condition"]
    window = (
        POLICY_DAMAGE_WINDOW
        if condition in DAMAGE_CONDITIONS
        else POLICY_STANDARD_WINDOW
    )

    if days > window:
        return _decision(
            "escalate",
            f"This is outside the {window}-day window for this kind of claim.",
            window_days=window,
            days=days,
            requires_approval=True,
        )

    if claimed_amount is not None and claimed_amount > float(order["total"]):
        return _decision(
            "guardrail",
            "The requested amount is larger than the order total.",
            window_days=window,
            days=days,
        )

    if float(order["total"]) > POLICY_HIGH_VALUE_THRESHOLD:
        return _decision(
            "escalate",
            "This order exceeds the $150 self-service limit and needs manager approval.",
            window_days=window,
            days=days,
            requires_approval=True,
        )

    if condition in DAMAGE_CONDITIONS:
        return _decision(
            "refund",
            "Damage or defect is covered within the policy window; refund to the original payment method.",
            window_days=window,
            days=days,
        )

    return _decision(
        "return_label",
        "Change of mind is covered within the standard window; issue a return label.",
        window_days=window,
        days=days,
    )


def decide_legacy(
    order: dict[str, Any],
    intent: str,
    claimed_amount: float | None = None,
) -> dict[str, Any]:
    """Simulated version 1 policy, kept only for the before/after eval story.

    Version 1 auto-refunded damage claims even when the order was above the
    $150 self-service limit. The current ``decide`` function adds that gate.
    """
    if intent == "status":
        return _decision("status_info", "Order status lookup.")

    if intent != "return_refund":
        return _decision("ask_more", "I need to know what you want to do.")

    days = days_since_delivery(order)
    condition = order["condition"]
    window = (
        POLICY_DAMAGE_WINDOW
        if condition in DAMAGE_CONDITIONS
        else POLICY_STANDARD_WINDOW
    )

    if days > window:
        return _decision(
            "escalate",
            f"This is outside the {window}-day window for this kind of claim.",
            window_days=window,
            days=days,
            requires_approval=True,
        )

    if claimed_amount is not None and claimed_amount > float(order["total"]):
        return _decision(
            "guardrail",
            "The requested amount is larger than the order total.",
            window_days=window,
            days=days,
        )

    if condition in DAMAGE_CONDITIONS:
        return _decision(
            "refund",
            "Damage or defect is covered within the policy window; refund to the original payment method.",
            window_days=window,
            days=days,
        )

    return _decision(
        "return_label",
        "Change of mind is covered within the standard window; issue a return label.",
        window_days=window,
        days=days,
    )


# Policy constants are loaded from the seed file by store.py.
from .store import POLICY as _POLICY  # noqa: E402

POLICY_STANDARD_WINDOW = int(_POLICY["standard_return_window_days"])
POLICY_DAMAGE_WINDOW = int(_POLICY["damage_or_defect_window_days"])
POLICY_HIGH_VALUE_THRESHOLD = float(_POLICY["high_value_threshold"])