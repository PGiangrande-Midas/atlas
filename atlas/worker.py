"""Worker seam: run one subtask via Hephaestus' run_agent_task.

Atlas is thin — it plans and distributes; the real tool loop is Hephaestus. Tool
selection is host-side (R3) via Hephaestus' discover(). Upstream results are baked
into the goal string (v1, pull-only, no Hephaestus change). Retry is per-subtask
with a cap for transient failure.

run_task and discover are injected so the executor can pass the real Hephaestus
functions while tests pass fakes (no API key needed).
"""
from __future__ import annotations

import re
from typing import Any, Awaitable, Callable

from .plan import Plan, Subtask
from .store import ResultStore

RunTask = Callable[..., Awaitable[dict]]
Discover = Callable[[str], list]

# Hephaestus' discover() matches a SINGLE keyword as a substring of a tool's
# name/description. Passing a whole sentence matches nothing, so we query per
# keyword. Drop short/common words that would either match nothing or, worse,
# match almost everything (e.g. "a", "to").
_STOPWORDS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "your", "you",
    "use", "using", "tool", "tools", "then", "all", "its", "it", "a", "an", "to",
    "of", "in", "on", "as", "is", "are", "be",
}

# Stable agent name for ALL Atlas workers: every worker run groups under ONE
# "atlas-worker" Metis card instead of one card per subtask id (which would
# clutter the dashboard). The subtask id rides in the task/goal field + metrics.
WORKER_AGENT = "atlas-worker"


def select_tools(sub: Subtask, discover: Discover) -> list[str]:
    """Host-side tool selection: run Hephaestus' keyword discover() once per
    meaningful word in the subtask's title + description, union the hits,
    de-duplicated and order-stable. Empty list is valid (a reasoning-only
    subtask)."""
    text = f"{sub.title} {sub.description}".lower()
    seen_tokens: set[str] = set()
    found: list[str] = []
    for token in re.findall(r"[a-z]+", text):
        if len(token) < 4 or token in _STOPWORDS or token in seen_tokens:
            continue
        seen_tokens.add(token)
        for td in discover(token):
            name = getattr(td, "name", None)
            if name and name not in found:
                found.append(name)
    return found


def _build_goal(plan: Plan, sub: Subtask, store: ResultStore) -> str:
    upstream = store.upstream_context(plan, sub.id)
    # Lead with a subtask-id marker so the worker's Metis run (task=goal) is
    # disambiguable without polluting the agent name.
    task_line = f"[atlas subtask: {sub.id}] Your task: {sub.title}"
    if sub.description:
        task_line += f"\n{sub.description}"
    if upstream:
        return f"{upstream}\n\n{task_line}"
    return task_line


async def run_subtask(
    plan: Plan,
    sub: Subtask,
    store: ResultStore,
    *,
    run_task: RunTask,
    discover: Discover,
    max_attempts: int = 2,
    agent: str = WORKER_AGENT,
) -> dict[str, Any]:
    """Execute one subtask with retry. Returns a normalized dict:
    {"ok": bool, "output": Any, "metrics": dict, "error": str|None, "attempts": int}.
    Never raises — a failure is returned as data so the executor can degrade."""
    tools = select_tools(sub, discover)
    goal = _build_goal(plan, sub, store)
    success_criteria = sub.description or sub.title
    last_error = "unknown error"
    metrics: dict = {}
    attempts = 0
    for _ in range(max(1, max_attempts)):
        attempts += 1
        store.bump_attempts(sub.id)
        try:
            result = await run_task(
                goal=goal, tools=tools, success_criteria=success_criteria,
                agent=agent,
            )
            metrics = result.get("metrics", {}) or {}
            if result.get("truncated"):
                last_error = "worker truncated (hit max_turns without a natural stop)"
                continue
            return {"ok": True, "output": result.get("output", ""),
                    "metrics": metrics, "error": None, "attempts": attempts}
        except Exception as exc:  # transient — retry until the cap
            last_error = f"{type(exc).__name__}: {exc}"
            continue
    return {"ok": False, "output": None, "metrics": metrics,
            "error": last_error, "attempts": attempts}
