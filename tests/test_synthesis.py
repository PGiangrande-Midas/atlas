import pytest
from atlas.plan import Plan, Subtask
from atlas.store import ResultStore
from atlas.synthesis import synthesize, build_synthesis_prompt


def _plan():
    return Plan(goal="Write a report", subtasks=[
        Subtask(id="a", title="Intro"),
        Subtask(id="b", title="Body"),
        Subtask(id="c", title="Appendix"),
    ])


def test_prompt_includes_goal_and_completed_outputs():
    store = ResultStore()
    store.record_success("a", "INTRO_TEXT")
    store.record_success("b", "BODY_TEXT")
    prompt = build_synthesis_prompt(_plan(), store)
    assert "Write a report" in prompt
    assert "INTRO_TEXT" in prompt and "BODY_TEXT" in prompt


def test_prompt_is_honest_about_failed_and_skipped():
    # Synthesis must NAME what failed/skipped, not silently glue finished outputs.
    store = ResultStore()
    store.record_success("a", "INTRO_TEXT")
    store.record_failure("b", "worker crashed")
    store.mark_skipped("c", "blocked by upstream b (failed)")
    prompt = build_synthesis_prompt(_plan(), store)
    assert "FAILED" in prompt and "worker crashed" in prompt
    assert "SKIPPED" in prompt and "blocked by upstream b" in prompt


def test_prompt_notes_when_nothing_succeeded():
    store = ResultStore()
    store.record_failure("a", "boom")
    prompt = build_synthesis_prompt(_plan(), store)
    assert "No subtask produced a usable result" in prompt


async def test_synthesize_returns_text_from_client():
    store = ResultStore()
    store.record_success("a", "x")

    class _Block:
        text = "FINAL ANSWER"

    class _Msg:
        content = [_Block()]
        usage = type("U", (), {"input_tokens": 5, "output_tokens": 7})()
        model = "claude-haiku-4-5-20251001"

    class _Messages:
        async def create(self, **kw):
            return _Msg()

    class _Client:
        messages = _Messages()

    out = await synthesize(_plan(), store, client=_Client(),
                           model="claude-haiku-4-5-20251001")
    assert out == "FINAL ANSWER"
