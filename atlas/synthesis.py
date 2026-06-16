"""Synthesis: fold all completed subtask outputs into one final answer.

Orchestrator-workers pattern: after the waves, the orchestrator synthesizes the
workers' results. One Haiku call. The client is instrument()'d by the caller so
this call's cost lands on Atlas's single track() run.

Honesty requirement: the prompt must NAME what failed or was skipped, so the final
answer can do its best with partial success and say what is missing — never glue
finished outputs together as if the run were complete.
"""
from __future__ import annotations

from typing import Any

from .plan import Plan
from .store import ResultStore, Status


def build_synthesis_prompt(plan: Plan, store: ResultStore) -> str:
    by_id = plan.by_id()
    lines = [f"Original goal: {plan.goal}", "", "Subtask results:"]
    any_ok = False
    for sid, sub in by_id.items():
        rec = store.get(sid)
        if rec.status == Status.OK:
            any_ok = True
            lines.append(f"\n## {sub.title} ({sid})\n{rec.output}")
        elif rec.status in (Status.FAILED, Status.SKIPPED):
            lines.append(
                f"\n## {sub.title} ({sid}) — {rec.status.value.upper()}: {rec.error}"
            )
    if not any_ok:
        lines.append("\n(No subtask produced a usable result.)")
    lines.append(
        "\nWrite the final answer to the original goal using the results above. "
        "Some subtasks may have FAILED or been SKIPPED — do your best with what "
        "succeeded and explicitly state what is missing or unverified. Do not "
        "invent results for failed or skipped subtasks."
    )
    return "\n".join(lines)


async def synthesize(plan: Plan, store: ResultStore, *, client: Any, model: str) -> str:
    """One Haiku call producing the end result. client must be an (instrument()'d)
    AsyncAnthropic-like object."""
    prompt = build_synthesis_prompt(plan, store)
    msg = await client.messages.create(
        model=model, max_tokens=1024,
        messages=[{"role": "user", "content": prompt}],
    )
    return "".join(getattr(b, "text", "") for b in msg.content)
