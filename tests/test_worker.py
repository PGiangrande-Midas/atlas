import pytest
from atlas.plan import Plan, Subtask
from atlas.store import ResultStore
from atlas.worker import run_subtask, select_tools


class _FakeToolDef:
    def __init__(self, name):
        self.name = name


def test_select_tools_uses_discover_over_title_and_description():
    def discover(q):
        return [_FakeToolDef("time_now")] if "time" in q else []
    sub = Subtask(id="a", title="Get the time", description="in Berlin")
    assert select_tools(sub, discover) == ["time_now"]


def test_select_tools_works_with_keyword_substring_discover():
    # Mirrors Hephaestus' real discover(): it matches a SINGLE keyword as a
    # substring of the tool name/description. A multi-word title must still find
    # the tool, so select_tools has to query per keyword, not by whole sentence.
    catalog = {
        "get_current_time": "current date and time in an IANA timezone",
        "safe_calculator": "evaluate a basic arithmetic expression",
        "read_text_file": "read a file from the read-only sandbox",
    }

    def discover(q):
        q = q.lower()
        return [_FakeToolDef(n) for n, d in catalog.items()
                if q in n.lower() or q in d.lower()]

    time_sub = Subtask(id="t", title="Get current time in Berlin",
                       description="Use a time tool to state the Berlin time.")
    calc_sub = Subtask(id="c", title="Perform a simple calculation",
                       description="Use a calculator tool to compute 17 * 23.")
    file_sub = Subtask(id="f", title="Read configuration file",
                       description="Read the file 'facts.txt' from the sandbox.")

    assert "get_current_time" in select_tools(time_sub, discover)
    assert "safe_calculator" in select_tools(calc_sub, discover)
    assert "read_text_file" in select_tools(file_sub, discover)


async def test_run_subtask_bakes_upstream_into_goal_and_uses_stable_agent():
    plan = Plan(goal="g", subtasks=[
        Subtask(id="a", title="Fetch", depends_on=[]),
        Subtask(id="b", title="Summarize", depends_on=["a"]),
    ])
    store = ResultStore()
    store.record_success("a", "RAW_DATA")
    seen = {}

    async def fake_run(goal, tools, success_criteria, **kw):
        seen["goal"] = goal
        seen["agent"] = kw.get("agent")
        return {"output": "ok", "metrics": {"tool_calls": 1}, "truncated": False}

    res = await run_subtask(plan, plan.by_id()["b"], store,
                            run_task=fake_run, discover=lambda q: [],
                            max_attempts=2)
    assert res["ok"] is True
    assert "RAW_DATA" in seen["goal"]
    assert "Summarize" in seen["goal"]
    # Stable agent name groups ALL workers under one Metis card; the subtask id
    # rides in the task/goal field, not the agent name.
    assert seen["agent"] == "atlas-worker"
    assert "b" in seen["goal"]  # subtask id marker present in the task field


async def test_run_subtask_retries_then_fails():
    plan = Plan(goal="g", subtasks=[Subtask(id="a", title="Flaky", depends_on=[])])
    store = ResultStore()
    calls = {"n": 0}

    async def flaky(goal, tools, success_criteria, **kw):
        calls["n"] += 1
        raise RuntimeError("transient")

    res = await run_subtask(plan, plan.by_id()["a"], store,
                            run_task=flaky, discover=lambda q: [],
                            max_attempts=2)
    assert res["ok"] is False
    assert calls["n"] == 2          # retried up to the cap
    assert "transient" in res["error"]
    assert res["attempts"] == 2


async def test_run_subtask_recovers_on_second_attempt():
    plan = Plan(goal="g", subtasks=[Subtask(id="a", title="Flaky", depends_on=[])])
    store = ResultStore()
    calls = {"n": 0}

    async def flaky_once(goal, tools, success_criteria, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient")
        return {"output": "recovered", "metrics": {}, "truncated": False}

    res = await run_subtask(plan, plan.by_id()["a"], store,
                            run_task=flaky_once, discover=lambda q: [],
                            max_attempts=2)
    assert res["ok"] is True
    assert res["output"] == "recovered"
    assert calls["n"] == 2


async def test_run_subtask_truncated_counts_as_failure():
    plan = Plan(goal="g", subtasks=[Subtask(id="a", title="T", depends_on=[])])
    store = ResultStore()

    async def truncated(goal, tools, success_criteria, **kw):
        return {"output": "", "metrics": {}, "truncated": True}

    res = await run_subtask(plan, plan.by_id()["a"], store,
                            run_task=truncated, discover=lambda q: [],
                            max_attempts=1)
    assert res["ok"] is False
