"""In-memory store for the fictional Ridgeline Supply demo.

Everything here is synthetic. No real customer data, payments, or shipping
records are used. The store is reset between evaluation cases so each run is
independent and reproducible.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from typing import Any

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "seed.json"


def _load_seed() -> dict[str, Any]:
    with DATA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


_SEED = _load_seed()
DEMO_DATE = date.fromisoformat(_SEED["demo_date"])
POLICY = _SEED["policy"]
ORDERS = {order["id"]: order for order in _SEED["orders"]}

_returns: list[dict[str, Any]] = []
_refunds: list[dict[str, Any]] = []
_tickets: list[dict[str, Any]] = []
_return_seq = 1001
_refund_seq = 2001
_ticket_seq = 3001


def reset() -> None:
    """Clear all mutable demo records and restart ID counters."""
    global _returns, _refunds, _tickets, _return_seq, _refund_seq, _ticket_seq
    _returns = []
    _refunds = []
    _tickets = []
    _return_seq = 1001
    _refund_seq = 2001
    _ticket_seq = 3001


def lookup_order(order_id: str) -> dict[str, Any] | None:
    """Return a copy of an order, or None when the order is not in the demo data."""
    order = ORDERS.get(order_id)
    return copy.deepcopy(order) if order else None


def days_since_delivery(order: dict[str, Any], today: date | None = None) -> int:
    """Days between delivery and the fixed demo date."""
    delivered = date.fromisoformat(order["delivered_at"])
    today = today or DEMO_DATE
    return (today - delivered).days


def create_return(order_id: str, reason: str) -> dict[str, Any]:
    """Create a mock return label."""
    global _return_seq
    record = {
        "id": f"RET-{_return_seq}",
        "order_id": order_id,
        "reason": reason,
        "status": "label_created",
        "created_at": DEMO_DATE.isoformat(),
    }
    _return_seq += 1
    _returns.append(record)
    return record


def request_refund(order_id: str, amount: float, reason: str) -> dict[str, Any]:
    """Create a mock refund in a local ledger."""
    global _refund_seq
    record = {
        "id": f"REF-{_refund_seq}",
        "order_id": order_id,
        "amount": round(float(amount), 2),
        "reason": reason,
        "status": "issued",
        "created_at": DEMO_DATE.isoformat(),
    }
    _refund_seq += 1
    _refunds.append(record)
    return record


def escalate(
    order_id: str,
    reason: str,
    summary: str,
    priority: str = "normal",
) -> dict[str, Any]:
    """Create a mock human-review ticket."""
    global _ticket_seq
    record = {
        "id": f"ESC-{_ticket_seq}",
        "order_id": order_id,
        "reason": reason,
        "summary": summary,
        "priority": priority,
        "status": "open",
        "created_at": DEMO_DATE.isoformat(),
    }
    _ticket_seq += 1
    _tickets.append(record)
    return record


def records() -> dict[str, list[dict[str, Any]]]:
    """Return a snapshot of all mutable demo records."""
    return {
        "returns": copy.deepcopy(_returns),
        "refunds": copy.deepcopy(_refunds),
        "tickets": copy.deepcopy(_tickets),
    }