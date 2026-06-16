"""Atlas viewer — Port 8500.

Streams a DAG executing wave-by-wave over SSE: nodes light up running/ok/fail/skip
as Atlas advances, and an honest synthesis panel fills in at the end. Reuses the
real Hephaestus worker, Themis gate, and Metis run — the same orchestration the
headless demo runs, just observed live.

    python -m uvicorn viewer.server:app --port 8500
"""
import asyncio
import json
from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from sse_starlette.sse import EventSourceResponse

from metis import track, instrument
import hephaestus.tools  # noqa: F401  (registers time/calc/file tools)
from hephaestus.registry import registry
from hephaestus.loop import run_agent_task
import themis

from atlas import config
from atlas.plan import Plan, compute_layers
from atlas.orchestrator import orchestrate

app = FastAPI(title="Atlas Viewer")
_HTML = Path(__file__).parent / "index.html"
_PLAN = Path(__file__).parent.parent / "sample_plan.json"

# Same selective gates as the headless demo: one passes, one fails by design.
GATED = {"perform-calculation", "read-secret-file"}


def _plan_dict() -> dict:
    return json.loads(_PLAN.read_text(encoding="utf-8"))


@app.get("/")
def index():
    return HTMLResponse(_HTML.read_text(encoding="utf-8"))


@app.get("/api/plan")
def api_plan():
    plan_dict = _plan_dict()
    plan = Plan.from_dict(plan_dict)
    return {
        "goal": plan.goal,
        "subtasks": [
            {"id": s.id, "title": s.title, "description": s.description,
             "depends_on": s.depends_on}
            for s in plan.subtasks
        ],
        "layers": compute_layers(plan),
    }


@app.get("/run")
async def run():
    plan_dict = _plan_dict()
    queue: asyncio.Queue = asyncio.Queue()

    async def on_event(ev: dict) -> None:
        await queue.put(ev)

    async def drive() -> None:
        client = instrument(AsyncAnthropic(api_key=config.anthropic_key()))
        try:
            await orchestrate(
                plan_dict, run_task=run_agent_task, discover=registry.discover,
                validate=themis.validate_async, gated_ids=GATED,
                tracker=track, client=client, on_event=on_event,
            )
        except Exception as exc:  # surface any orchestration error to the UI
            await queue.put({"type": "error", "message": str(exc)})
        finally:
            await queue.put({"type": "end"})

    async def event_stream():
        task = asyncio.create_task(drive())
        try:
            while True:
                ev = await queue.get()
                yield {"data": json.dumps(ev)}
                if ev.get("type") == "end":
                    break
        finally:
            await task

    return EventSourceResponse(event_stream())
