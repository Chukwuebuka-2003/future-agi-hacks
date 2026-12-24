"""FastAPI app for the Ridgeline Support demo."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import store
from .agent import Agent
from .evals import run_suite
from .observability import flush, set_output, setup_tracing, status, trace_step
from .policy import decide

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    setup_tracing()
    yield
    flush()


app = FastAPI(title="Ridgeline Supply Support Demo", version="0.1.0", lifespan=lifespan)
agent = Agent()

app.mount("/static", StaticFiles(directory=STATIC), name="static")


class ChatRequest(BaseModel):
    message: str
    session_id: str = "demo"


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok", "demo": "Ridgeline Supply", "integrations": status()}


@app.post("/api/chat")
def chat(payload: ChatRequest) -> dict:
    return agent.handle(payload.message, payload.session_id)


@app.get("/api/orders")
def orders() -> list[dict]:
    return [
        {
            "id": order["id"],
            "customer": order["customer"],
            "total": order["total"],
            "condition": order["condition"],
            "delivered_at": order["delivered_at"],
            "days_since_delivery": store.days_since_delivery(order),
            "items": order["items"],
        }
        for order in sorted(store.ORDERS.values(), key=lambda row: row["id"])
    ]


@app.post("/api/reset")
def reset() -> dict[str, list[dict]]:
    store.reset()
    return store.records()


@app.get("/api/evals")
def evals() -> dict:
    with trace_step("eval_suite", kind="EVALUATOR", input_value={"suite": "policy_compliance"}) as span:
        results = run_suite(decide)
        passed = sum(1 for row in results if row["passed"])
        payload = {
            "summary": {
                "passed": passed,
                "total": len(results),
                "pass_rate": round(passed / len(results), 4),
            },
            "cases": results,
        }
        set_output(span, payload["summary"])
        return payload


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
