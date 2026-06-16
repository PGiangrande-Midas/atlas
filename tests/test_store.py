import pytest
from atlas.plan import Plan, Subtask
from atlas.store import ResultStore, Status


def _plan():
    return Plan(goal="g", subtasks=[
        Subtask(id="a", title="Fetch data", depends_on=[]),
        Subtask(id="b", title="Summarize", depends_on=["a"]),
    ])


def test_one_writer_records_under_own_id():
    s = ResultStore()
    s.record_success("a", "the data")
    assert s.get("a").status == Status.OK
    assert s.get("a").output == "the data"


def test_upstream_context_pulls_only_direct_predecessors():
    s = ResultStore()
    s.record_success("a", "RESULT_A")
    ctx = s.upstream_context(_plan(), "b")
    assert "RESULT_A" in ctx
    assert "Fetch data" in ctx  # predecessor title included for the worker


def test_upstream_context_empty_when_no_deps():
    s = ResultStore()
    assert s.upstream_context(_plan(), "a") == ""


def test_upstream_context_skips_unfinished_predecessor():
    # A dependent must not pull a predecessor that did not succeed.
    s = ResultStore()
    s.record_failure("a", "boom")
    assert s.upstream_context(_plan(), "b") == ""


def test_status_transitions():
    s = ResultStore()
    s.mark_running("a")
    assert s.get("a").status == Status.RUNNING
    s.record_failure("a", "boom")
    assert s.get("a").status == Status.FAILED
    assert s.get("a").error == "boom"
    s.mark_skipped("b", "blocked by a")
    assert s.get("b").status == Status.SKIPPED


def test_bump_attempts_counts_up():
    s = ResultStore()
    assert s.bump_attempts("a") == 1
    assert s.bump_attempts("a") == 2
    assert s.get("a").attempts == 2
