import pytest
from atlas.plan import Plan, Subtask, compute_layers, CycleError


def _plan(subtasks):
    return Plan(goal="g", subtasks=[Subtask(**s) for s in subtasks])


def test_from_dict_parses_athena_shape():
    p = Plan.from_dict({
        "goal": "ship it",
        "subtasks": [
            {"id": "a", "title": "A", "description": "", "depends_on": []},
            {"id": "b", "title": "B", "depends_on": ["a"]},
        ],
    })
    assert p.goal == "ship it"
    assert [s.id for s in p.subtasks] == ["a", "b"]
    assert p.subtasks[1].depends_on == ["a"]


def test_layers_linear():
    p = _plan([
        {"id": "a", "title": "A", "depends_on": []},
        {"id": "b", "title": "B", "depends_on": ["a"]},
        {"id": "c", "title": "C", "depends_on": ["b"]},
    ])
    assert compute_layers(p) == [["a"], ["b"], ["c"]]


def test_layers_diamond():
    # b and c both depend on a; d depends on b and c.
    p = _plan([
        {"id": "a", "title": "A", "depends_on": []},
        {"id": "b", "title": "B", "depends_on": ["a"]},
        {"id": "c", "title": "C", "depends_on": ["a"]},
        {"id": "d", "title": "D", "depends_on": ["b", "c"]},
    ])
    assert compute_layers(p) == [["a"], ["b", "c"], ["d"]]


def test_layers_wide_fan():
    # five independent subtasks all in one wave.
    p = _plan([{"id": x, "title": x, "depends_on": []} for x in "abcde"])
    assert compute_layers(p) == [["a", "b", "c", "d", "e"]]


def test_cycle_raises_loudly():
    p = _plan([
        {"id": "a", "title": "A", "depends_on": ["b"]},
        {"id": "b", "title": "B", "depends_on": ["a"]},
    ])
    with pytest.raises(CycleError):
        compute_layers(p)


def test_unknown_dependency_raises():
    p = _plan([
        {"id": "a", "title": "A", "depends_on": ["ghost"]},
    ])
    with pytest.raises(CycleError):
        compute_layers(p)
