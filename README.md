# Atlas

**The Pantheon orchestrator.** Atlas takes a dependency-aware plan (a DAG, as
produced by Athena), executes it wave by wave, runs each subtask through a real
tool-using agent (Hephaestus), validates selected outputs (Themis), recovers from
failure gracefully, tracks the whole run (Metis), and synthesizes a final answer.

It is the keystone of Block 1: the first real end-to-end run of the Pantheon, where
the earlier primitives pay off.

---

## What Atlas is

- **Topology: hub-and-spoke.** Atlas is the only hub. Workers never talk to each
  other — all coordination flows through Atlas. This gives strong global state,
  high observability, and an auditable run. No mesh, no multi-level hierarchy.

- **Execution: waves from the DAG.** Atlas reads the plan's `depends_on` edges,
  computes dependency layers by topological sort, and runs **layer by layer**: all
  subtasks in a layer run in **parallel** (`asyncio.gather`); the next layer starts
  only when the previous one has finished. Independent work parallelizes;
  dependencies are respected. Cycles are detected and fail **loudly** (`CycleError`)
  before anything runs — Atlas never spins forever.

- **Workers: Hephaestus, reused.** Each subtask is executed by Hephaestus'
  `run_agent_task` (goal, tools, success_criteria). Atlas is thin — it plans and
  distributes; the actual tool loop is Hephaestus'. Tool selection is host-side:
  Atlas calls Hephaestus' `discover()` per subtask (querying keyword by keyword).

- **Result passing: graph-based, one-writer-per-subtask.** Each finished subtask
  writes its result under its own id (one writer per key → no parallel write
  conflicts). A dependent subtask receives **only** its direct predecessors'
  outputs (pull-only), baked into its goal string. No blackboard, no shared mutable
  state.

- **Validation gates: Themis, opt-in.** Before a subtask's output is handed to its
  dependents, Atlas can validate it against its `success_criteria` with Themis.
  This is opt-in per subtask (not blanket). A gate failure is a **handled** subtask
  failure — never a silent pass downstream. This is the countermeasure to error
  cascading (research failure mode #1).

- **Synthesis.** After the waves, Atlas folds all completed outputs into a final
  answer with one Haiku call. The synthesis is **honest**: it names what failed or
  was skipped, instead of gluing finished outputs together as if the run were
  complete.

## Recovery policy

Coordination errors dominate multi-agent failures, so recovery is the heart:

- **Retry with a cap.** Each subtask gets up to `MAX_ATTEMPTS` (default 2) attempts
  for transient failure.
- **Skip-dependents.** Once attempts are exhausted (or a gate fails), the subtask
  is `FAILED`, and every subtask that depends on it — directly or transitively — is
  `SKIPPED` and marked blocked. The skip rule fires on a dependency that is
  **failed OR skipped**, so a block propagates down the waves. Independent subtasks
  in later waves still run. This is **graceful degradation, not a full DAG abort**.
- **Global caps.** `MAX_WAVES` and `MAX_SUBTASK_EXECUTIONS` bound the whole run.
  On hitting a cap, Atlas stops scheduling gracefully and **still runs synthesis**.

Replanning is **not** v1 — when a subtask fails irreparably, Atlas retries then
skips dependents. Adaptive replanning via Athena is a documented seam (see
[docs/seams.md](docs/seams.md)), not Tag-6 code.

## Tracking: one Atlas run, nested worker runs

The whole orchestration is **one** Metis `track()` run (agent `atlas`). Each
subtask's `run_agent_task` opens its **own** nested run (agent `atlas-worker`).
Metis' `track()` resets the active-run contextvar token-based on exit, so Atlas's
own costs survive across subtasks — verified in real runs: the `atlas` run carries
non-null cost (synthesis + gates) and each `atlas-worker` run carries its own cost.

The Atlas run is judged on **orchestration correctness, not goal completeness** —
its `success_criteria` asks whether Atlas ran every runnable subtask, handled
failures without crashing, skipped only blocked subtasks, and produced an honest
synthesis. A plan with a deliberately failing subtask, handled correctly, scores
high. Its `agent_metrics` carry: wave count, status counts (ok/failed/skipped),
total executions, tool calls, and per-subtask status.

> **Cost note:** the `atlas` run carries only its **direct** cost (synthesis +
> Themis gates). Worker costs live on the nested `atlas-worker` runs. A future
> budget enforcer must sum the children's costs — see [docs/seams.md](docs/seams.md).

## Athena is consumed as DATA

Atlas does not import Athena. It consumes a plan **dict** (DAG-JSON):

```json
{
  "goal": "...",
  "subtasks": [
    {"id": "a", "title": "...", "description": "...", "depends_on": []},
    {"id": "b", "title": "...", "description": "...", "depends_on": ["a"]}
  ]
}
```

This keeps Atlas decoupled and testable (a fixed DAG is a valid test input). The
demo wires Athena → Atlas by passing Athena's JSON output to Atlas.

---

## Install

Editable installs of the family (Atlas depends on `metis`, `hephaestus`, `themis`):

```bash
pip install -e . -e ../metis -e ../06_hephaestus -e ../07_themis
```

Create a `.env` with `ANTHROPIC_API_KEY`, `SUPABASE_URL`, `SUPABASE_KEY` (the last
two let Metis log to the central Supabase).

## Tests

```bash
python -m pytest -q
```

Unit tests inject fakes for every collaborator (worker, gate, validator, tracker,
client), so the full suite runs with no API key and no network.

## Demo (real end-to-end)

```bash
python demo.py
```

Runs the DAG in [sample_plan.json](sample_plan.json) against the real API with real
Hephaestus tools: a parallel first wave, a deliberately failing subtask
(`read-secret-file`, rejected by its Themis gate), a transitively skipped dependent
(`summarize-secret`), one `atlas` Metis run with nested `atlas-worker` runs, and an
honest synthesis.

## Viewer (Port 8500)

```bash
python -m uvicorn viewer.server:app --port 8500
```

Open <http://localhost:8500> and click **▶ Run orchestration**. The DAG executes
wave by wave: nodes light up running / ok / failed / skipped with dependency edges,
and the synthesis panel fills with the honest result. Pair it with the Metis
dashboard on <http://localhost:8100>
(`python -m uvicorn metis.dashboard.server:app --port 8100`) to see the run logged.

## Dependency direction

```
atlas -> hephaestus   (run_agent_task, discover)
atlas -> themis       (validate_async, opt-in)
atlas -> metis        (track + instrument)
atlas consumes athena's plan as DATA (no import)
```

None of them import Atlas.

## Module map

| File | Responsibility |
|------|----------------|
| `atlas/plan.py` | Plan/Subtask from the DAG dict, topological wave layers, loud cycle detection |
| `atlas/store.py` | One-writer result store, pull-only upstream context |
| `atlas/worker.py` | Hephaestus adapter: host-side tool discovery, upstream baking, retry |
| `atlas/gates.py` | Opt-in Themis validation gate |
| `atlas/synthesis.py` | Honest final synthesis (names failures/skips) |
| `atlas/orchestrator.py` | The hub: wave loop, recovery, gates, caps, one nested Metis run |
| `viewer/` | Live DAG viewer (Port 8500) |
| `demo.py` | Real end-to-end run |

See [docs/seams.md](docs/seams.md) for how Atlas is designed to grow.
