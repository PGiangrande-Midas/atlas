"""Graph-based result passing, one-writer-per-subtask.

Each subtask owns exactly its own key in the store (one-writer => no parallel
write conflicts). A dependent subtask reads ONLY its direct predecessors' outputs
(pull-only). No blackboard, no shared mutable state.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from .plan import Plan


class Status(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class SubtaskRecord:
    id: str
    status: Status = Status.PENDING
    output: Any = None
    error: Optional[str] = None
    attempts: int = 0
    verdict: Optional[dict] = None  # themis verdict if a gate ran
    metrics: dict = field(default_factory=dict)  # hephaestus metrics for this subtask


class ResultStore:
    def __init__(self) -> None:
        self._records: dict[str, SubtaskRecord] = {}

    def _rec(self, sid: str) -> SubtaskRecord:
        return self._records.setdefault(sid, SubtaskRecord(id=sid))

    def get(self, sid: str) -> SubtaskRecord:
        return self._rec(sid)

    def all(self) -> dict[str, SubtaskRecord]:
        return dict(self._records)

    def mark_running(self, sid: str) -> None:
        self._rec(sid).status = Status.RUNNING

    def record_success(self, sid: str, output: Any, *, metrics: dict | None = None,
                       verdict: dict | None = None) -> None:
        rec = self._rec(sid)
        rec.status = Status.OK
        rec.output = output
        if metrics is not None:
            rec.metrics = metrics
        if verdict is not None:
            rec.verdict = verdict

    def record_failure(self, sid: str, error: str, *, metrics: dict | None = None,
                       verdict: dict | None = None) -> None:
        rec = self._rec(sid)
        rec.status = Status.FAILED
        rec.error = error
        if metrics is not None:
            rec.metrics = metrics
        if verdict is not None:
            rec.verdict = verdict

    def mark_skipped(self, sid: str, reason: str) -> None:
        rec = self._rec(sid)
        rec.status = Status.SKIPPED
        rec.error = reason

    def bump_attempts(self, sid: str) -> int:
        rec = self._rec(sid)
        rec.attempts += 1
        return rec.attempts

    def upstream_context(self, plan: Plan, sid: str) -> str:
        """Pull-only: format ONLY the direct predecessors' outputs for the worker
        goal. Empty string when the subtask has no dependencies (or none of them
        succeeded)."""
        by_id = plan.by_id()
        sub = by_id[sid]
        blocks: list[str] = []
        for dep_id in sub.depends_on:
            dep = by_id.get(dep_id)
            rec = self._records.get(dep_id)
            if dep is None or rec is None or rec.status != Status.OK:
                continue
            blocks.append(f"- [{dep.title}] ({dep_id}):\n{rec.output}")
        if not blocks:
            return ""
        return "Results you build on:\n" + "\n\n".join(blocks)
