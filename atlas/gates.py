"""Validation gates between waves (Themis, opt-in, selective).

Failure mode #1 in the research is error cascading: a wrong upstream output is
swallowed by a downstream agent as valid. Countermeasure: validate a subtask's
output against its success_criteria BEFORE handing it to dependents. Opt-in per
subtask (gated_ids), never blanket — Themis costs a Haiku call and lands on
Atlas's run via Themis' already-instrument()'d client.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable, Optional

from .plan import Subtask

Validate = Callable[[Any, str], Awaitable[Any]]  # themis.validate_async


async def run_gate(
    sub: Subtask,
    output: Any,
    *,
    validate: Optional[Validate],
    gated_ids: set[str],
) -> dict:
    """Validate output if this subtask opted in. Returns
    {"ran": bool, "passed": bool, "verdict": dict|None}. A non-opted-in subtask
    passes through untouched."""
    if sub.id not in gated_ids or validate is None:
        return {"ran": False, "passed": True, "verdict": None}
    criteria = sub.description or sub.title
    verdict = await validate(output, criteria)
    v = {"passed": bool(verdict.passed), "score": verdict.score,
         "reason": verdict.reason}
    return {"ran": True, "passed": v["passed"], "verdict": v}
