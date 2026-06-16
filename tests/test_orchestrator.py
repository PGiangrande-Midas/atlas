import asyncio
import pytest
from atlas.orchestrator import orchestrate
from atlas.plan import CycleError
from atlas.store import Status


def _discover_none(q):
    return []


async def _ok_worker(goal, tools, success_criteria, **kw):
    return {"output": f"did:{success_criteria}", "metrics": {"tool_calls": 1},
            "truncated": False}


async def test_parallel_wave_runs_concurrently(fake_tracker, fake_client):
    # wide-fan: three independent subtasks must run concurrently, not serially.
    plan = {"goal": "g", "subtasks": [
        {"id": x, "title": x, "depends_on": []} for x in ("a", "b", "c")
    ]}
    order = []

    async def slow(goal, tools, success_criteria, **kw):
        order.append(("start", success_criteria))
        await asyncio.sleep(0.05)
        order.append(("end", success_criteria))
        return {"output": "ok", "metrics": {}, "truncated": False}

    res = await orchestrate(plan, run_task=slow, discover=_discover_none,
                            validate=None, gated_ids=set(),
                            tracker=fake_tracker, client=fake_client)
    # All three STARTED before any ENDED => true concurrency within the wave.
    assert [o[0] for o in order[:3]] == ["start", "start", "start"]
    assert res.metrics["waves"] == 1
    assert res.metrics["succeeded"] == 3


async def test_skip_dependents_on_failure(fake_tracker, fake_client):
    # a fails; b depends on a => b SKIPPED; c independent => still runs.
    plan = {"goal": "g", "subtasks": [
        {"id": "a", "title": "fails", "depends_on": []},
        {"id": "b", "title": "needs a", "depends_on": ["a"]},
        {"id": "c", "title": "independent", "depends_on": []},
    ]}

    async def worker(goal, tools, success_criteria, **kw):
        if "fails" in success_criteria:
            raise RuntimeError("boom")
        return {"output": "ok", "metrics": {}, "truncated": False}

    res = await orchestrate(plan, run_task=worker, discover=_discover_none,
                            validate=None, gated_ids=set(),
                            tracker=fake_tracker, client=fake_client, max_attempts=2)
    assert res.store.get("a").status == Status.FAILED
    assert res.store.get("b").status == Status.SKIPPED
    assert res.store.get("c").status == Status.OK
    assert res.metrics["failed"] == 1
    assert res.metrics["skipped"] == 1
    assert res.final == "SYNTH"   # NO crash, NO full abort — synthesis still ran


async def test_skip_propagates_transitively_through_skipped(fake_tracker, fake_client):
    # a fails -> b skipped (dep failed) -> c skipped (dep b SKIPPED, not failed).
    # Verifies the rule: skip if ANY dep is failed OR skipped.
    plan = {"goal": "g", "subtasks": [
        {"id": "a", "title": "fails", "depends_on": []},
        {"id": "b", "title": "needs a", "depends_on": ["a"]},
        {"id": "c", "title": "needs b", "depends_on": ["b"]},
    ]}

    async def worker(goal, tools, success_criteria, **kw):
        if "fails" in success_criteria:
            raise RuntimeError("boom")
        return {"output": "ok", "metrics": {}, "truncated": False}

    res = await orchestrate(plan, run_task=worker, discover=_discover_none,
                            validate=None, gated_ids=set(),
                            tracker=fake_tracker, client=fake_client)
    assert res.store.get("a").status == Status.FAILED
    assert res.store.get("b").status == Status.SKIPPED
    assert res.store.get("c").status == Status.SKIPPED  # blocked by a SKIPPED dep


async def test_gate_failure_blocks_dependents(fake_tracker, fake_client):
    plan = {"goal": "g", "subtasks": [
        {"id": "a", "title": "gated", "depends_on": []},
        {"id": "b", "title": "needs a", "depends_on": ["a"]},
    ]}

    class _V:
        passed, score, reason = False, 1, "bad output"

    async def validate(output, criteria):
        return _V()

    res = await orchestrate(plan, run_task=_ok_worker, discover=_discover_none,
                            validate=validate, gated_ids={"a"},
                            tracker=fake_tracker, client=fake_client)
    assert res.store.get("a").status == Status.FAILED   # gate FAIL => handled failure
    assert res.store.get("a").verdict["reason"] == "bad output"
    assert res.store.get("b").status == Status.SKIPPED  # no silent pass downstream


async def test_gate_pass_lets_dependents_run(fake_tracker, fake_client):
    plan = {"goal": "g", "subtasks": [
        {"id": "a", "title": "gated", "depends_on": []},
        {"id": "b", "title": "needs a", "depends_on": ["a"]},
    ]}

    class _V:
        passed, score, reason = True, 5, "good"

    async def validate(output, criteria):
        return _V()

    res = await orchestrate(plan, run_task=_ok_worker, discover=_discover_none,
                            validate=validate, gated_ids={"a"},
                            tracker=fake_tracker, client=fake_client)
    assert res.store.get("a").status == Status.OK
    assert res.store.get("b").status == Status.OK


async def test_cycle_raises(fake_tracker, fake_client):
    plan = {"goal": "g", "subtasks": [
        {"id": "a", "title": "a", "depends_on": ["b"]},
        {"id": "b", "title": "b", "depends_on": ["a"]},
    ]}
    with pytest.raises(CycleError):
        await orchestrate(plan, run_task=_ok_worker, discover=_discover_none,
                          validate=None, gated_ids=set(),
                          tracker=fake_tracker, client=fake_client)


async def test_global_wave_cap(fake_tracker, fake_client):
    # linear chain longer than the cap: stop scheduling, no infinite loop,
    # synthesis still runs.
    plan = {"goal": "g", "subtasks": [
        {"id": f"n{i}", "title": f"n{i}",
         "depends_on": ([f"n{i-1}"] if i else [])}
        for i in range(5)
    ]}
    res = await orchestrate(plan, run_task=_ok_worker, discover=_discover_none,
                            validate=None, gated_ids=set(),
                            tracker=fake_tracker, client=fake_client, max_waves=2)
    assert res.metrics["waves"] == 2
    assert res.store.get("n4").status in (Status.PENDING, Status.SKIPPED)
    assert res.final == "SYNTH"  # graceful stop, synthesis still ran


async def test_global_execution_cap(fake_tracker, fake_client):
    # wide-fan of 5; cap total executions to 3.
    plan = {"goal": "g", "subtasks": [
        {"id": x, "title": x, "depends_on": []} for x in "abcde"
    ]}
    res = await orchestrate(plan, run_task=_ok_worker, discover=_discover_none,
                            validate=None, gated_ids=set(),
                            tracker=fake_tracker, client=fake_client,
                            max_executions=3)
    assert res.metrics["subtask_executions"] == 3
    assert res.metrics["succeeded"] == 3


async def test_metrics_on_atlas_run(fake_tracker, fake_client):
    plan = {"goal": "g", "subtasks": [
        {"id": "a", "title": "a", "depends_on": []},
        {"id": "b", "title": "b", "depends_on": ["a"]},
    ]}
    res = await orchestrate(plan, run_task=_ok_worker, discover=_discover_none,
                            validate=None, gated_ids=set(),
                            tracker=fake_tracker, client=fake_client)
    # Atlas's single run carries the orchestration metrics + an output that
    # bundles the synthesis with the orchestration evidence the validator judges.
    assert fake_tracker.output["synthesis"] == "SYNTH"
    assert fake_tracker.output["orchestration_summary"]["per_subtask"] == {"a": "ok", "b": "ok"}
    m = fake_tracker.metrics
    assert m["waves"] == 2
    assert m["succeeded"] == 2
    assert m["failed"] == 0 and m["skipped"] == 0
    assert m["subtask_executions"] == 2
    assert m["tool_calls"] == 2
    assert m["per_subtask"] == {"a": "ok", "b": "ok"}
    # the tracker wrapped the WHOLE orchestration (entered once)
    assert fake_tracker.entered is True
