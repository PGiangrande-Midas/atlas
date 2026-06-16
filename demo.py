"""Atlas end-to-end: a real Athena DAG -> wave execution via Hephaestus -> Metis.

Athena's plan is consumed as DATA (sample_plan.json), keeping Atlas decoupled.
At least one wave runs in parallel; one subtask fails deliberately (its Themis
gate rejects an out-of-sandbox read) and is handled by skip-dependents (no crash,
no full abort); two subtasks are gated by Themis; the whole run is ONE Metis run
with nested per-subtask runs and an honest synthesis step.

    python demo.py
"""
import asyncio
import json
import sys
from pathlib import Path

# Model output (e.g. emoji) can exceed the Windows console's cp1252 codec.
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

from anthropic import AsyncAnthropic
from metis import track, instrument
import hephaestus.tools  # noqa: F401  (registers time/calc/file tools)
from hephaestus.registry import registry
from hephaestus.loop import run_agent_task
import themis

from atlas import config
from atlas.orchestrator import orchestrate

# Themis gates two subtasks: the calculation (should PASS) and the deliberately
# failing out-of-sandbox read (should FAIL -> its dependent is skipped).
GATED = {"perform-calculation", "read-secret-file"}


async def main():
    plan_dict = json.loads(
        Path(__file__).with_name("sample_plan.json").read_text(encoding="utf-8")
    )

    # instrument() => synthesis + Themis-gate costs land on Atlas's single run.
    client = instrument(AsyncAnthropic(api_key=config.anthropic_key()))

    result = await orchestrate(
        plan_dict,
        run_task=run_agent_task,                 # real Hephaestus worker
        discover=registry.discover,              # host-side tool selection
        validate=themis.validate_async,          # real Themis gate
        gated_ids=GATED,                         # opt-in, selective
        tracker=track,                           # real Metis run (nested)
        client=client,
    )

    print("\n=== ATLAS RUN ===")
    print(f"goal: {result.goal}\n")
    for sid, status in result.metrics["per_subtask"].items():
        rec = result.store.get(sid)
        detail = (rec.output or rec.error or "")
        if isinstance(detail, str):
            detail = detail.replace("\n", " ")[:90]
        print(f"  [{status:>7}] {sid}: {detail}")
    print(f"\nagent_metrics: {json.dumps(result.metrics, indent=2)}")
    print(f"\n=== FINAL ANSWER (synthesis) ===\n{result.final}")


if __name__ == "__main__":
    asyncio.run(main())
