import pytest
from atlas.plan import Subtask
from atlas.gates import run_gate


class _V:
    def __init__(self, passed, score, reason):
        self.passed, self.score, self.reason = passed, score, reason


async def test_gate_skipped_when_not_opted_in():
    sub = Subtask(id="a", title="T")
    out = await run_gate(sub, "some output", validate=None, gated_ids=set())
    assert out["ran"] is False and out["passed"] is True


async def test_gate_skipped_when_validate_missing_even_if_opted_in():
    sub = Subtask(id="a", title="T")
    out = await run_gate(sub, "some output", validate=None, gated_ids={"a"})
    assert out["ran"] is False and out["passed"] is True


async def test_gate_passes_through_on_good_verdict():
    sub = Subtask(id="a", title="State capital of France")

    async def validate(output, criteria):
        return _V(True, 5, "meets criteria")

    out = await run_gate(sub, "Paris", validate=validate, gated_ids={"a"})
    assert out["ran"] is True and out["passed"] is True
    assert out["verdict"]["score"] == 5


async def test_gate_blocks_on_fail_verdict():
    sub = Subtask(id="a", title="State the budget figure")

    async def validate(output, criteria):
        return _V(False, 1, "no figure present")

    out = await run_gate(sub, "roughly on track", validate=validate, gated_ids={"a"})
    assert out["ran"] is True and out["passed"] is False
    assert "no figure" in out["verdict"]["reason"]
