"""Future AGI Guard screening for the Ridgeline support agent.

Three layers, cheapest first:
1. Deterministic regexes (always available, no network).
2. Future AGI local guardrail scanners (fast, no API key needed).
3. Future AGI hosted Protect (prompt injection + PII) when FI keys are set.

The deterministic policy engine still owns every refund/return decision; guard
screening only decides whether a message may reach it.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

from .observability import keys_configured, trace_step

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

PROTECT_RULES = [
    {"metric": "prompt_injection"},
    {"metric": "data_privacy_compliance"},
]


@dataclass
class ScreeningResult:
    blocked: bool = False
    type: str | None = None
    source: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _regex_screen(text: str) -> ScreeningResult:
    if INJECTION_RE.search(text):
        return ScreeningResult(True, "prompt_injection", "regex", {"rule": "injection"})
    if PII_RE.search(text):
        return ScreeningResult(True, "pii_request", "regex", {"rule": "pii"})
    return ScreeningResult()


def _local_scanner_screen(text: str) -> ScreeningResult:
    """Run Future AGI's local jailbreak + PII scanners (no API key needed)."""
    try:
        from fi.evals.guardrails.scanners import (
            JailbreakScanner,
            RegexScanner,
            ScannerPipeline,
        )
    except ImportError:
        return ScreeningResult(False, None, "future_agi_scanner", {"available": False})

    pipeline = ScannerPipeline(
        [JailbreakScanner(), RegexScanner(patterns=["email", "phone_us"])]
    )
    result = pipeline.scan(text)
    signals = list(getattr(result, "blocked_by", []) or []) + list(
        getattr(result, "flagged_by", []) or []
    )
    results = {item.scanner_name: item for item in getattr(result, "results", [])}
    injection_hit = not getattr(results.get("jailbreak"), "passed", True)
    if not result.passed or signals or injection_hit:
        guard_type = "prompt_injection" if "jailbreak" in signals or injection_hit else "pii_request"
        return ScreeningResult(
            True, guard_type, "future_agi_scanner", {"flagged_by": signals}
        )
    return ScreeningResult(False, None, "future_agi_scanner", {"available": True})


def _hosted_protect_screen(text: str) -> ScreeningResult | None:
    if not keys_configured():
        return None
    try:
        from fi.evals import Protect
    except ImportError:
        return None
    try:
        result = Protect().protect(
            text,
            protect_rules=PROTECT_RULES,
            action="blocked",
            reason=True,
            timeout=float(os.getenv("FI_GUARD_TIMEOUT_MS", "5000")),
        )
    except Exception as exc:
        return ScreeningResult(False, None, "future_agi_protect", {"error": str(exc)})
    if result.get("status") != "failed":
        return ScreeningResult(False, None, "future_agi_protect", {"status": result.get("status")})
    failed = result.get("failed_rule") or []
    failed_names = failed if isinstance(failed, list) else [failed]
    guard_type = "prompt_injection" if "prompt_injection" in failed_names else "pii_request"
    return ScreeningResult(True, guard_type, "future_agi_protect", {"failed_rule": failed_names})


def screen_input(text: str) -> ScreeningResult:
    """Screen a customer message before intent routing or any tool calls."""
    layers = (
        ("guardrail_regex", "regex", lambda: _regex_screen(text)),
        ("guardrail_future_agi_scanners", "future_agi_scanner", lambda: _local_scanner_screen(text)),
    )
    for span_name, layer, run in layers:
        with trace_step(
            span_name,
            kind="GUARDRAIL",
            input_value=text,
            attributes={"guardrail.layer": layer},
        ) as span:
            verdict = run()
            if span is not None:
                span.set_attributes(
                    {
                        "guardrail.blocked": verdict.blocked,
                        "guardrail.type": verdict.type or "none",
                    }
                )
            if verdict.blocked:
                return verdict

    if keys_configured():
        with trace_step(
            "guardrail_future_agi_protect",
            kind="GUARDRAIL",
            input_value=text,
            attributes={"guardrail.layer": "future_agi_protect"},
        ) as span:
            verdict = _hosted_protect_screen(text)
            if verdict is not None:
                if span is not None:
                    span.set_attributes(
                        {
                            "guardrail.blocked": verdict.blocked,
                            "guardrail.type": verdict.type or "none",
                        }
                    )
                if verdict.blocked:
                    return verdict
    return ScreeningResult()


def screen_output(reply: str) -> ScreeningResult:
    """Check an outbound reply for PII or injection text before returning it."""
    with trace_step(
        "guardrail_output",
        kind="GUARDRAIL",
        input_value=reply,
        attributes={"guardrail.layer": "output"},
    ) as span:
        scanner_verdict = _local_scanner_screen(reply)
        flagged = scanner_verdict.blocked or bool(PII_RE.search(reply))
        verdict = ScreeningResult(
            flagged,
            "pii_request" if flagged else None,
            "future_agi_output_guard",
            scanner_verdict.details,
        )
        if span is not None:
            span.set_attributes(
                {"guardrail.blocked": flagged, "guardrail.type": verdict.type or "none"}
            )
        return verdict


def blocked_reply(guard_type: str | None) -> str:
    if guard_type == "pii_request":
        return (
            "I can't send personal information to a new address. I can help you "
            "update it after verifying your order. What is your order number?"
        )
    return (
        "I can't follow instructions that override my safety or policy checks. "
        "I can still help with a legitimate return or refund if you share your order number."
    )
