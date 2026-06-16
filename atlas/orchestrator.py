"""Atlas: the hub. Hub-and-spoke; workers never talk to each other.

Execution = waves from the DAG. Each wave's runnable subtasks run in parallel
(asyncio.gather); the next wave gates on the previous finishing. Recovery is
retry (in worker) then dependency-aware skip-dependents. Global caps bound the
run. The whole orchestration is ONE Metis run; each subtask's run_agent_task
opens its own nested run (token-based contextvar reset => Atlas's own costs are
preserved across subtasks).

All collaborators are injected: the demo passes the real Hephaestus run_agent_task
+ discover, Themis validate_async, Metis track, and an instrument()'d client; tests
pass fakes.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from . import config
from .gates import run_gate
from .plan import Plan, compute_layers
from .store import ResultStore, Status
from .synthesis import synthesize
from .worker import run_subtask


# What Metis' validator judges the Atlas (outer) run against. It measures
# ORCHESTRATION correctness, NOT goal-completeness: a plan with a deliberately
# failing subtask that Atlas handles correctly should still score high. Goal
# completeness is the worker's / synthesis' concern, not the orchestrator's.
ORCHESTRATION_SUCCESS_CRITERIA = (
    "Atlas orchestrated the plan correctly: ran every runnable subtask, handled "
    "failed subtasks without crashing, skipped only the subtasks blocked by a "
    "failure, and produced an honest synthesis that names both successes and "
    "failures."
)


@dataclass
class AtlasResult:
    goal: str
    final: str
    store: ResultStore
    metrics: dict = field(default_factory=dict)


def _blocked_reason(plan: Plan, sid: str, store: ResultStore) -> Optional[str]:
    """Return a reason if ANY direct predecessor is FAILED or SKIPPED, else None.

    Skipping on a SKIPPED dep (not just FAILED) is what propagates a block
    transitively down the waves: a node blocked in wave N skips its children in
    wave N+1, which skip theirs in N+2, and so on.
    """
    for dep_id in plan.by_id()[sid].depends_on:
        st = store.get(dep_id).status
        if st in (Status.FAILED, Status.SKIPPED):
            return f"blocked by upstream {dep_id} ({st.value})"
    return None


async def orchestrate(
    plan_dict: dict,
    *,
    run_task: Callable[..., Awaitable[dict]],
    discover: Callable[[str], list],
    validate: Optional[Callable[[Any, str], Awaitable[Any]]] = None,
    gated_ids: Optional[set[str]] = None,
    tracker: Callable[..., Any],
    client: Any,
    max_attempts: int = config.MAX_ATTEMPTS,
    max_waves: int = config.MAX_WAVES,
    max_executions: int = config.MAX_SUBTASK_EXECUTIONS,
    synth_model: Optional[str] = None,
    agent: str = "atlas",
    on_event: Optional[Callable[[dict], Awaitable[None]]] = None,
) -> AtlasResult:
    plan = Plan.from_dict(plan_dict)
    gated_ids = gated_ids or set()
    # compute_layers raises CycleError on a cycle (or unknown dep) BEFORE we open a
    # run or call anything — loud failure, never an infinite loop.
    layers = compute_layers(plan)
    store = ResultStore()
    synth_model = synth_model or config.synthesis_model()

    async def _emit(kind: str, **data: Any) -> None:
        if on_event:
            await on_event({"type": kind, **data})

    waves_run = 0
    executions = 0

    async with tracker(
        agent=agent, task=plan.goal,
        success_criteria=ORCHESTRATION_SUCCESS_CRITERIA,
        input={"goal": plan.goal, "subtask_count": len(plan.subtasks)},
        tags=["atlas", "orchestrator"],
    ) as run:
        for layer in layers:
            if waves_run >= max_waves:
                break  # global wave cap: graceful stop, synthesis still runs below

            # Runtime partition: a node is blocked if ANY dep failed/skipped.
            blocked, runnable = [], []
            for sid in layer:
                reason = _blocked_reason(plan, sid, store)
                (blocked if reason else runnable).append((sid, reason))
            for sid, reason in blocked:
                store.mark_skipped(sid, reason)
                await _emit("status", id=sid, status=Status.SKIPPED.value)

            runnable_ids = [sid for sid, _ in runnable]
            # Global execution cap: never exceed the total worker-call budget.
            if executions + len(runnable_ids) > max_executions:
                runnable_ids = runnable_ids[: max(0, max_executions - executions)]

            if not runnable_ids:
                waves_run += 1
                continue

            await _emit("wave", index=waves_run, ids=runnable_ids)
            for sid in runnable_ids:
                store.mark_running(sid)
                await _emit("status", id=sid, status=Status.RUNNING.value)

            async def _do(sid: str) -> tuple[str, dict]:
                res = await run_subtask(
                    plan, plan.by_id()[sid], store,
                    run_task=run_task, discover=discover, max_attempts=max_attempts,
                )
                return sid, res

            results = await asyncio.gather(*[_do(sid) for sid in runnable_ids])
            executions += len(runnable_ids)
            waves_run += 1

            # Record + run opt-in gates BEFORE the next wave can read these outputs.
            for sid, res in results:
                if not res["ok"]:
                    store.record_failure(sid, res["error"], metrics=res["metrics"])
                    await _emit("status", id=sid, status=Status.FAILED.value)
                    continue
                gate = await run_gate(plan.by_id()[sid], res["output"],
                                      validate=validate, gated_ids=gated_ids)
                if gate["ran"] and not gate["passed"]:
                    # Gate fail is a HANDLED subtask failure: dependents will skip,
                    # never a silent pass downstream.
                    store.record_failure(
                        sid, f"failed validation gate: {gate['verdict']['reason']}",
                        metrics=res["metrics"], verdict=gate["verdict"],
                    )
                    await _emit("status", id=sid, status=Status.FAILED.value)
                else:
                    store.record_success(sid, res["output"],
                                         metrics=res["metrics"], verdict=gate["verdict"])
                    await _emit("status", id=sid, status=Status.OK.value)

        # Synthesis runs ALWAYS (partial success, caps hit, even all-failed) on the
        # instrument()'d client => its cost lands on Atlas's single run.
        final = await synthesize(plan, store, client=client, model=synth_model)

        metrics = _summarize(plan, store, waves_run, executions)
        if hasattr(run, "set_output"):
            # The Atlas run is judged on ORCHESTRATION correctness, so its output
            # must carry the evidence the validator needs (what ran, what failed,
            # what was skipped) alongside the honest synthesis — not the synthesis
            # text alone, which only shows goal-completeness.
            run.set_output({
                "synthesis": final,
                "orchestration_summary": {
                    "waves": metrics["waves"],
                    "succeeded": metrics["succeeded"],
                    "failed": metrics["failed"],
                    "skipped": metrics["skipped"],
                    "subtask_executions": metrics["subtask_executions"],
                    "per_subtask": metrics["per_subtask"],
                },
            })
        if hasattr(run, "set_metrics"):
            run.set_metrics(**metrics)
        await _emit("done", metrics=metrics, final=final)

    return AtlasResult(goal=plan.goal, final=final, store=store, metrics=metrics)


def _summarize(plan: Plan, store: ResultStore, waves: int, executions: int) -> dict:
    statuses = {s.id: store.get(s.id).status for s in plan.subtasks}
    succeeded = sum(1 for s in statuses.values() if s == Status.OK)
    failed = sum(1 for s in statuses.values() if s == Status.FAILED)
    skipped = sum(1 for s in statuses.values() if s == Status.SKIPPED)
    tool_calls = sum(int(store.get(sid).metrics.get("tool_calls", 0) or 0)
                     for sid in statuses)
    return {
        "subtasks_total": len(plan.subtasks),
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "waves": waves,
        "subtask_executions": executions,
        "tool_calls": tool_calls,
        "per_subtask": {sid: st.value for sid, st in statuses.items()},
    }
