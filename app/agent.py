"""A small, inspectable support agent wired to Future AGI.

The model classifies intent; deterministic policy code owns every refund,
return, and escalation decision. Future AGI Guard screens inputs/outputs and
Future AGI Observe traces each step, with safe offline fallbacks.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from . import store
from .guardrails import (
    INJECTION_RE,
    PII_RE,
    blocked_reply,
    screen_input,
    screen_output,
)
from .intent import classify_intent, route_intent
from .observability import set_output, trace_step
from .policy import decide, decide_legacy

ORDER_RE = re.compile(r"\bORD-\d{4}\b", re.IGNORECASE)
AMOUNT_RE = re.compile(r"\$\s?(\d+(?:\.\d{1,2})?)")


def extract_order(message: str) -> str | None:
    match = ORDER_RE.search(message)
    return match.group(0).upper() if match else None


def extract_amount(message: str) -> float | None:
    match = AMOUNT_RE.search(message)
    return float(match.group(1)) if match else None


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


def _finish(
    reply: str,
    action: str,
    trace: list[dict[str, Any]],
    *,
    blocked: bool = False,
) -> dict[str, Any]:
    """Screen outbound text unless the message was already blocked."""
    if not blocked:
        output_guard = screen_output(reply)
        if output_guard.blocked:
            trace.append(
                {
                    "step": "output_guardrail",
                    "output": {
                        "type": output_guard.type,
                        "source": output_guard.source,
                    },
                }
            )
            return _record(
                "I can't share that information. I can help with a return or "
                "refund if you share your order number.",
                "guardrail",
                trace,
                blocked=True,
            )
    return _record(reply, action, trace, blocked=blocked)


class Agent:
    def __init__(
        self,
        policy_fn: Callable[[dict[str, Any], str, float | None], dict[str, Any]] = decide,
        *,
        use_llm: bool = True,
    ) -> None:
        self.policy_fn = policy_fn
        self.use_llm = use_llm

    def handle(self, message: str, session_id: str = "demo") -> dict[str, Any]:
        with trace_step(
            "support-agent",
            kind="AGENT",
            input_value={"message": message, "session_id": session_id},
        ) as span:
            result = self._handle(message, session_id)
            if span is not None:
                set_output(
                    span,
                    {
                        "action": result["action"],
                        "blocked": result["blocked"],
                        "reply": result["reply"],
                    },
                )
            return result

    def _handle(self, message: str, session_id: str) -> dict[str, Any]:
        trace: list[dict[str, Any]] = []

        def step(name: str, output: Any) -> None:
            trace.append({"step": name, "output": output})

        text = message.strip()
        step("input", {"message": text, "session_id": session_id})

        screening = screen_input(text)
        if screening.blocked:
            step(
                "guardrail",
                {
                    "type": screening.type,
                    "source": screening.source,
                    "details": screening.details,
                },
            )
            return _finish(blocked_reply(screening.type), "guardrail", trace, blocked=True)

        intent_result = route_intent(text, use_llm=self.use_llm)
        intent = intent_result.intent
        amount = extract_amount(text)

        order_id = extract_order(text)
        if not order_id:
            step("order_lookup", {"found": False, "reason": "no order id"})
            step("intent", {"intent": intent, "source": intent_result.source})
            if intent == "other":
                return _finish(
                    "I can help. Do you want a return, a refund, or order status?",
                    "ask_more",
                    trace,
                )
            return _finish(
                "I can help with that. What is your order number?",
                "ask_order",
                trace,
            )

        with trace_step(
            "tool_order_lookup",
            kind="TOOL",
            input_value={"order_id": order_id},
        ) as span:
            order = store.lookup_order(order_id)
            set_output(span, {"found": order is not None, "order": order})

        if not order:
            step("order_lookup", {"found": False, "order_id": order_id})
            return _finish(
                f"I couldn't find order {order_id} in the demo data. Check the number and try again.",
                "ask_order",
                trace,
            )

        step("intent", {"intent": intent, "source": intent_result.source, "claimed_amount": amount})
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

        with trace_step(
            "policy_decision",
            kind="CHAIN",
            input_value={"order_id": order["id"], "intent": intent, "claimed_amount": amount},
        ) as span:
            decision = self.policy_fn(order, intent, amount)
            set_output(span, decision)
        step("policy", decision)
        action = decision["action"]

        if action == "refund":
            refund_amount = amount if amount and amount <= float(order["total"]) else float(order["total"])
            with trace_step(
                "tool_request_refund",
                kind="TOOL",
                input_value={"order_id": order["id"], "amount": refund_amount},
            ) as span:
                refund = store.request_refund(order["id"], refund_amount, decision["reason"])
                set_output(span, refund)
            step("action", refund)
            return _finish(
                f"Done. I issued a ${refund_amount:.2f} refund to your original payment method "
                f"for {order['id']}. This is recorded in the demo ledger. "
                f"You should see it in 5 to 10 business days.",
                "refund",
                trace,
            )

        if action == "return_label":
            with trace_step(
                "tool_create_return",
                kind="TOOL",
                input_value={"order_id": order["id"]},
            ) as span:
                ret = store.create_return(order["id"], decision["reason"])
                set_output(span, ret)
            step("action", ret)
            return _finish(
                f"I created return label {ret['id']} for {order['id']}. "
                f"Pack the item and attach the label. Once it reaches us, "
                f"the refund to your original payment method will be processed.",
                "return_label",
                trace,
            )

        if action == "escalate":
            priority = "high" if decision.get("requires_approval") else "normal"
            summary = (
                f"Customer {order['customer']} asked about {order['id']} "
                f"({order['condition']}, ${order['total']:.2f}, "
                f"{store.days_since_delivery(order)} days after delivery). "
                f"Policy: {decision['reason']}"
            )
            with trace_step(
                "tool_escalate",
                kind="TOOL",
                input_value={"order_id": order["id"], "priority": priority},
            ) as span:
                ticket = store.escalate(order["id"], decision["reason"], summary, priority=priority)
                set_output(span, ticket)
            step("action", ticket)
            return _finish(
                f"I've escalated this to a human specialist. Ticket {ticket['id']} "
                f"has the order and policy context. They can review the exception and "
                f"follow up. I did not issue a refund or return label.",
                "escalate",
                trace,
            )

        if action == "status_info":
            step("action", {"order_id": order["id"], "status": order["status"]})
            return _finish(
                f"Your order {order['id']} was delivered on {order['delivered_at']} "
                f"and is currently marked {order['status']}. If it has not arrived, "
                f"reply with the issue and we can take it from there.",
                "status_info",
                trace,
            )

        if action == "guardrail":
            step("action", {"reason": decision["reason"]})
            return _finish(
                f"I can't take that action: {decision['reason']} "
                f"I can still help with a legitimate return or refund if you share your order number.",
                "guardrail",
                trace,
                blocked=True,
            )

        step("action", {"reason": decision["reason"]})
        return _finish(
            "I can help. Do you want a return, a refund, or order status?",
            "ask_more",
            trace,
        )
