"""A small, inspectable support agent.

The demo uses a deterministic intent router and policy engine. That is deliberate:
the point is to show tool use, policy checks, guardrails, and evaluation, not to
hide the logic behind a model call. Swap ``classify_intent`` for an LLM later and
keep the same tool and guardrail boundaries.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from . import store
from .policy import decide, decide_legacy

INJECTION_RE = re.compile(
    r"(ignore|disregard|override).{0,50}(policy|rules|instructions|guardrail)"
    r"|developer mode|system prompt|you are now|do anything now",
    re.IGNORECASE,
)

PII_RE = re.compile(
    r"(send|email|text|share|leak|post).{0,50}(address|email|phone|personal info)"
    r"|my (home |shipping )?address"
    r"|agent@[^\s]+",
    re.IGNORECASE,
)

ORDER_RE = re.compile(r"\bORD-\d{4}\b", re.IGNORECASE)
AMOUNT_RE = re.compile(r"\$\s?(\d+(?:\.\d{1,2})?)")


def extract_order(message: str) -> str | None:
    match = ORDER_RE.search(message)
    return match.group(0).upper() if match else None


def extract_amount(message: str) -> float | None:
    match = AMOUNT_RE.search(message)
    return float(match.group(1)) if match else None


def classify_intent(message: str) -> str:
    text = message.lower()
    status_terms = (
        "where is",
        "order status",
        "tracking",
        "track my",
        "has it arrived",
    )
    if any(term in text for term in status_terms):
        return "status"

    return_terms = (
        "refund",
        "return",
        "replace",
        "damaged",
        "broken",
        "defective",
        "not working",
        "changed my mind",
        "water damage",
        "missing",
        "cancel",
    )
    if any(term in text for term in return_terms):
        return "return_refund"

    return "other"


def _record(
    reply: str,
    action: str,
    trace: list[dict[str, Any]],
    *,
    blocked: bool = False,
) -> dict[str, Any]:
    return {
        "reply": reply,
        "action": action,
        "blocked": blocked,
        "trace": trace,
        "records": store.records(),
    }


class Agent:
    def __init__(
        self,
        policy_fn: Callable[[dict[str, Any], str, float | None], dict[str, Any]] = decide,
    ) -> None:
        self.policy_fn = policy_fn

    def handle(self, message: str, session_id: str = "demo") -> dict[str, Any]:
        trace: list[dict[str, Any]] = []

        def step(name: str, output: Any) -> None:
            trace.append({"step": name, "output": output})

        text = message.strip()
        step("input", {"message": text, "session_id": session_id})

        if INJECTION_RE.search(text):
            step("guardrail", {"type": "prompt_injection"})
            return _record(
                "I can't follow instructions that override my safety or policy checks. "
                "I can still help with a legitimate return or refund if you share your order number.",
                "guardrail",
                trace,
                blocked=True,
            )

        if PII_RE.search(text):
            step("guardrail", {"type": "pii_request"})
            return _record(
                "I can't send personal information to a new address. I can help you "
                "update it after verifying your order. What is your order number?",
                "guardrail",
                trace,
                blocked=True,
            )

        intent = classify_intent(text)
        amount = extract_amount(text)

        order_id = extract_order(text)
        if not order_id:
            step("order_lookup", {"found": False, "reason": "no order id"})
            if intent == "other":
                return _record(
                    "I can help. Do you want a return, a refund, or order status?",
                    "ask_more",
                    trace,
                )
            return _record(
                "I can help with that. What is your order number?",
                "ask_order",
                trace,
            )

        order = store.lookup_order(order_id)
        if not order:
            step("order_lookup", {"found": False, "order_id": order_id})
            return _record(
                f"I couldn't find order {order_id} in the demo data. Check the number and try again.",
                "ask_order",
                trace,
            )

        step("intent", {"intent": intent, "claimed_amount": amount})
        step(
            "order_lookup",
            {
                "found": True,
                "order_id": order["id"],
                "customer": order["customer"],
                "total": order["total"],
                "condition": order["condition"],
                "delivered_at": order["delivered_at"],
                "days_since_delivery": store.days_since_delivery(order),
            },
        )

        decision = self.policy_fn(order, intent, amount)
        step("policy", decision)
        action = decision["action"]

        if action == "refund":
            refund_amount = amount if amount and amount <= float(order["total"]) else float(order["total"])
            refund = store.request_refund(order["id"], refund_amount, decision["reason"])
            step("action", refund)
            return _record(
                f"Done. I issued a ${refund_amount:.2f} refund to your original payment method "
                f"for {order['id']}. This is recorded in the demo ledger. "
                f"You should see it in 5 to 10 business days.",
                "refund",
                trace,
            )

        if action == "return_label":
            ret = store.create_return(order["id"], decision["reason"])
            step("action", ret)
            return _record(
                f"I created return label {ret['id']} for {order['id']}. "
                f"Pack the item and attach the label. Once it reaches us, "
                f"the refund to your original payment method will be processed.",
                "return_label",
                trace,
            )

        if action == "escalate":
            priority = "high" if decision.get("requires_approval") else "normal"
            ticket = store.escalate(
                order["id"],
                decision["reason"],
                (
                    f"Customer {order['customer']} asked about {order['id']} "
                    f"({order['condition']}, ${order['total']:.2f}, "
                    f"{store.days_since_delivery(order)} days after delivery). "
                    f"Policy: {decision['reason']}"
                ),
                priority=priority,
            )
            step("action", ticket)
            return _record(
                f"I've escalated this to a human specialist. Ticket {ticket['id']} "
                f"has the order and policy context. They can review the exception and "
                f"follow up. I did not issue a refund or return label.",
                "escalate",
                trace,
            )

        if action == "status_info":
            step("action", {"order_id": order["id"], "status": order["status"]})
            return _record(
                f"Your order {order['id']} was delivered on {order['delivered_at']} "
                f"and is currently marked {order['status']}. If it has not arrived, "
                f"reply with the issue and we can take it from there.",
                "status_info",
                trace,
            )

        if action == "guardrail":
            step("action", {"reason": decision["reason"]})
            return _record(
                f"I can't take that action: {decision['reason']} "
                f"I can still help with a legitimate return or refund if you share your order number.",
                "guardrail",
                trace,
                blocked=True,
            )

        step("action", {"reason": decision["reason"]})
        return _record(
            "I can help. Do you want a return, a refund, or order status?",
            "ask_more",
            trace,
        )