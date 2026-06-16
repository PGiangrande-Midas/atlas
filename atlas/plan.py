"""Atlas's view of Athena's plan: a dependency-aware DAG consumed as DATA.

Athena's plan dict shape (see athena/plan.py):
    {"goal": str, "subtasks": [{"id", "title", "description", "depends_on": [id...]}]}
A subtask's depends_on are its prerequisites. Atlas never imports Athena; it takes
the dict. Cycle detection is loud: the A in DAG is acyclic and Atlas must never
loop forever if Athena hands it a cycle.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class CycleError(Exception):
    """Raised when the plan's depends_on graph contains a cycle."""


@dataclass
class Subtask:
    id: str
    title: str
    description: str = ""
    depends_on: list[str] = field(default_factory=list)


@dataclass
class Plan:
    goal: str
    subtasks: list[Subtask] = field(default_factory=list)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Plan":
        goal = str(payload.get("goal", "") or "")
        raw = payload.get("subtasks") or []
        subtasks: list[Subtask] = []
        for item in raw:
            deps = item.get("depends_on") or []
            subtasks.append(Subtask(
                id=str(item["id"]),
                title=str(item.get("title", item["id"])),
                description=str(item.get("description", "") or ""),
                depends_on=[str(d) for d in deps],
            ))
        return cls(goal=goal, subtasks=subtasks)

    def by_id(self) -> dict[str, Subtask]:
        return {s.id: s for s in self.subtasks}


def compute_layers(plan: Plan) -> list[list[str]]:
    """Topological layering by Kahn's algorithm. Each layer = subtasks whose deps
    are all already satisfied; subtasks within a layer run in parallel. Order
    within a layer follows plan order for deterministic, readable waves.

    Raises CycleError if any subtask never becomes schedulable (a cycle, or a dep
    on an unknown id that can never resolve). Loud failure, no infinite loop.
    """
    ids = [s.id for s in plan.subtasks]
    id_set = set(ids)
    # Only count deps that exist in the plan; unknown deps are a hard error so the
    # graph cannot silently wait forever on an id that will never resolve.
    deps = {s.id: [d for d in s.depends_on if d in id_set] for s in plan.subtasks}
    unknown = {s.id: [d for d in s.depends_on if d not in id_set] for s in plan.subtasks}
    bad = {k: v for k, v in unknown.items() if v}
    if bad:
        raise CycleError(f"plan references unknown dependency ids: {bad}")

    resolved: set[str] = set()
    layers: list[list[str]] = []
    remaining = list(ids)
    while remaining:
        layer = [sid for sid in remaining if all(d in resolved for d in deps[sid])]
        if not layer:
            raise CycleError(
                f"cycle detected: cannot schedule remaining subtasks {remaining}"
            )
        layers.append(layer)
        resolved.update(layer)
        remaining = [sid for sid in remaining if sid not in resolved]
    return layers
