# Atlas — future seams

These are deliberately **not** built in v1. Atlas v1 is simple by design
(wave executor + result store + retry/skip + gates + synthesis). The Anthropic
guidance is explicit: don't over-engineer. Each item below is a clean seam — a
place where Atlas is meant to grow — documented so the growth path is obvious and
the v1 boundaries are intentional, not accidental.

---

## 1. Adaptive replanning via Athena

**Today:** when a subtask fails irreparably, Atlas retries up to `MAX_ATTEMPTS`,
then marks it `FAILED` and skips its dependents (transitively). The DAG is fixed
for the life of the run.

**Future:** on an irreparable failure, Atlas could call **Athena** to re-plan —
hand Athena the original goal, the partial results, and the failure, and receive a
revised DAG to continue with (the adaptive-replanning pattern from the research).

**Seam:** the failure-recording site in `atlas/orchestrator.py`, inside
`orchestrate()`'s post-`gather` loop — the two `store.record_failure(...)` calls
(one for an exhausted-retry/truncated worker, one for a failed Themis gate). That
is exactly where a replanning hook would decide "this failure is irreparable →
ask Athena for a new plan" instead of falling straight through to skip-dependents.
Keep replanning bounded by the same global caps so it can't loop.

## 2. Graph-repair primitives

**Today:** the DAG is immutable during a run. `compute_layers` is called once up
front.

**Future:** primitives to mutate the DAG mid-run — insert a remediation subtask,
re-wire a dependency, split a subtask. This is strictly more than replanning
(which swaps in a whole new plan) and needs careful invariants (no new cycles, the
one-writer store stays consistent, layers recomputed safely).

**Not v1.** Listed so it is clearly a conscious omission, not an oversight.

## 3. `context` parameter in `run_agent_task`

**Today:** Atlas passes upstream results to a worker by **baking them into the goal
string** (`atlas/worker.py::_build_goal` → `"Results you build on: ... Your task:
..."`). This needs no change to Hephaestus and is the v1 choice.

**Future:** a dedicated `context=` parameter on Hephaestus' `run_agent_task`, so
upstream results travel as structured context separate from the goal. That is a
small cross-repo change on the Hephaestus side; Atlas would stop string-baking and
pass `context=store.upstream_payload(...)`. The seam is the single call site in
`atlas/worker.py::run_subtask`.

## 4. Cost aggregation for budget enforcement

**Today:** the `atlas` Metis run carries only its **direct** cost — the synthesis
Haiku call plus any Themis gate calls (Themis' instrument()'d client attributes to
the caller's active run). Each worker's cost lands on its **own** nested
`atlas-worker` run, never on the Atlas run. Atlas writes per-subtask roll-ups into
`agent_metrics` for traceability, but the authoritative per-call cost lives on the
child runs.

**Future:** a budget enforcer (Prometheus) must **sum the children's costs** — the
`atlas-worker` runs spawned during an `atlas` run — and must **not** read the Atlas
run's own `cost_cents` and think that is the total. The grouping key is the stable
`atlas-worker` agent name plus the time window of the parent `atlas` run.

**Why the stable name matters:** all workers log under one `atlas-worker` Metis
card (the subtask id rides in the task field, not the agent name), so the children
of a run are easy to find and total. Per-subtask runs would clutter the dashboard
and make aggregation harder.

## 5. Per-subtask model routing + the Advisor path

**Today:** every worker runs on **Haiku** (Hephaestus' default), and synthesis runs
on Haiku. Uniform, cheap, local.

**Future:** route by difficulty.
- **Athena flags difficulty** per subtask, and Atlas routes hard subtasks to a
  stronger model (e.g. Opus) by passing `model=` through `run_agent_task`, leaving
  easy ones on Haiku.
- **OR** use the Anthropic **Advisor tool** (beta, header
  `advisor-tool-2026-03-01`): a Haiku executor consults an Opus advisor within a
  single call, getting stronger reasoning without a full Opus run.

**⚠️ Critical for whoever implements the Advisor path — a silent cost trap:**
Advisor tokens do **not** appear in the top-level `usage` summary. They are
reported under **`usage.iterations`**, and they are billed at **Opus** rates.
Metis' `instrument()` currently reads only the top-level `usage` (see
`metis/instrument.py::_record`, which calls `run._add_usage(model,
usage.input_tokens, usage.output_tokens)`). If the Advisor path is enabled without
teaching `instrument()` to read `usage.iterations` and price those tokens at Opus
rates, **the advisor cost is silently missed** — the run looks far cheaper than it
is. So this seam has a hard prerequisite: a Metis `instrument()` change to absorb
`usage.iterations` before any Advisor routing ships.

**This is its own later building block, not v1.**
