"""Future AGI Observe tracing with a safe offline fallback.

When FI_API_KEY and FI_SECRET_KEY are set, ``setup_tracing`` registers an
Observe tracer provider and auto-instruments OpenAI calls so every chat turn
shows up as a real trace in Future AGI Observe. Without keys (or without the
optional instrumentation packages) the app still runs: ``trace_step`` yields a
no-op span and the local eval suite stays deterministic.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_PROJECT_NAME = "ridgeline-support"


def load_dotenv() -> None:
    """Load KEY=VALUE lines from .env without overriding existing env vars."""
    path = Path(__file__).resolve().parent.parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_dotenv()

_provider: Any = None
_tracer: Any = None
_initialized = False


def keys_configured() -> bool:
    return bool(os.getenv("FI_API_KEY") and os.getenv("FI_SECRET_KEY"))


def llm_configured() -> bool:
    return bool(
        os.getenv("OPENAI_API_KEY")
        or os.getenv("SUBQ_API_KEY")
        or os.getenv("LLM_API_KEY")
    )


def setup_tracing(project_name: str | None = None) -> Any:
    """Initialize the Observe provider once; never raise on missing config."""
    global _provider, _tracer, _initialized
    if _initialized:
        return _provider
    _initialized = True

    if not keys_configured():
        return None

    try:
        from fi_instrumentation import FITracer, register
        from fi_instrumentation.fi_types import ProjectType
    except ImportError:
        return None

    try:
        _provider = register(
            project_name=project_name or os.getenv("FI_PROJECT_NAME", DEFAULT_PROJECT_NAME),
            project_type=ProjectType.OBSERVE,
            set_global_tracer_provider=True,
            verbose=False,
        )
        _tracer = FITracer(_provider.get_tracer(__name__))
        try:
            from traceai_openai import OpenAIInstrumentor

            OpenAIInstrumentor().instrument(tracer_provider=_provider)
        except ImportError:
            pass
    except Exception as exc:  # pragma: no cover - tracing must not break the demo
        print(f"Future AGI Observe setup skipped: {exc}")
        _provider = None
        _tracer = None
    return _provider


def get_tracer() -> Any:
    if not _initialized:
        setup_tracing()
    return _tracer


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str)


def set_input(span: Any, value: Any) -> None:
    if span is None:
        return
    text = _as_text(value)
    if hasattr(span, "set_input"):
        span.set_input(value=text)
    else:
        span.set_attribute("input.value", text)


def set_output(span: Any, value: Any) -> None:
    if span is None:
        return
    text = _as_text(value)
    if hasattr(span, "set_output"):
        span.set_output(value=text)
    else:
        span.set_attribute("output.value", text)


@contextmanager
def trace_step(
    name: str,
    *,
    kind: str = "CHAIN",
    input_value: Any = None,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Any]:
    """Create a Future AGI span, or yield None when Observe is inactive."""
    tracer = get_tracer()
    if tracer is None:
        yield None
        return

    kwargs: dict[str, Any] = {}
    try:
        from fi_instrumentation.fi_types import FiSpanKindValues

        fi_kind = getattr(FiSpanKindValues, kind, None)
        if fi_kind is not None:
            kwargs["fi_span_kind"] = fi_kind
    except ImportError:
        pass

    with tracer.start_as_current_span(name, **kwargs) as span:
        set_input(span, input_value)
        if attributes:
            for key, value in attributes.items():
                if hasattr(span, "set_attributes"):
                    span.set_attributes({key: value})
                else:
                    span.set_attribute(key, value)
        try:
            yield span
        except Exception as exc:
            if hasattr(span, "record_exception"):
                span.record_exception(exc)
            raise


def flush() -> None:
    """Export buffered spans before a short-lived process exits."""
    if _provider is not None and hasattr(_provider, "force_flush"):
        _provider.force_flush()


def status() -> dict[str, Any]:
    """Report which Future AGI integrations are active (useful in /api/health)."""
    return {
        "observe": _tracer is not None,
        "observe_project": os.getenv("FI_PROJECT_NAME", DEFAULT_PROJECT_NAME),
        "llm": llm_configured(),
    }
