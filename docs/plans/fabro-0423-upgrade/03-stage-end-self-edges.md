# 03 · A self-edge for every stage the `stage-end` hook may re-run

## Outcome

Each stage listed on a `fabro-io stage-end` hook line has the self-edge of contract C4. R18 in
`ops/check-graph-invariants.py` requires it. The #93 re-run keeps working on 0.423. On 0.362 the
edge is inert. The change ships before cutover.

## Why

Petri accepts an `edge_selected` override only toward the target of an existing edge (F10).
`fabro-io stage-end` overrides toward the stage that just ended, and none of the 30 listed stages
has a self-edge. On 0.423, a stage that ends `succeeded` without a submitted result would go on to
its gate, which is the failure #93 fixed ("plan_review had killed 6 runs"). The Mac probe proved
that a conditional self-edge whose condition never holds makes the override work.

## Read first

- `ops/fabro-io/src/stageend.rs` whole (the `mark` and `judge` logic, `MAX_RERUNS`).
- `check-graph-invariants.py` R18: how it finds the hook lines and the listed stages, and how it
  generates the hook blocks ("The stages and both hooks are R18's: do not edit by hand").
- The memory note and the #93 comment that hands the review over (`AGENTS.md` lists them).
- Petri `FORMAT.md` "Routing" and "Goal gates and loops" (back edges get a firing budget).

## The stages (on 2026-11-29)

| Package | Stages |
|---|---|
| `backlog` | `extra_decompose`, `plan`, `pre_review`, `review_merge.refute_fix` |
| `pr-review` | `review_merge.refute_fix` |
| `ralph` | `iterate_t1`, `learn`, `local_spec`, `local_standards`, `plan`, `plan_review` |
| `ralph-v2` | `iterate_t1`, `learn`, `local_spec`, `local_standards`, `plan`, `plan_review`, `task_plan`, `task_refute`, `task_review` |
| `issue-precheck`, `precheck-calibration` | `check` |
| `context-pack` | `gather` |
| `flaky-investigation` | `investigate` |
| `repo-orientation` | `map` |
| `issue-sharpen` | `comprehend`, `draft`, `preserve`, `recheck`, `verify` |

Read the list again from the hook lines when you start. R18 owns it.

## Steps

1. For each stage, add exactly the C4 edge next to the stage's other outgoing edges:
   `<stage> -> <stage> [label="stage-end re-run", condition="context.fabro_io_rerun=hook-only"]`.
   `review_merge.refute_fix` gets `refute_fix -> refute_fix [...]` inside
   `_shared/review-merge/review-merge.fabro`. Then run `ops/fabro-shared-sync.py write` (task 02).
2. Confirm that each stage still has at least one unconditional outgoing edge. Petri refuses a
   node whose edges are all conditional (`attractor.all_conditional_edges`). Every listed stage
   is an agent stage that routes to its gate unconditionally today. If one does not, stop and
   report it.
3. **R18.** Extend the rule:
   - every stage on a `stage-end` line has exactly one edge to itself with that condition.
   - no other edge in any package uses `fabro_io_rerun`.
   - no command node writes `fabro_io_rerun` in `context_updates`. Check the script text for
     the key, as R-rules already check other context keys.
4. **Gate tests.** Add a case to `ops/gate_tests/` only if a node's shell changes. This task
   changes no shell, so expect none.
5. **`fabro-io`.** No code change. Add a sentence to `stageend.rs`'s module comment: on Petri,
   the override needs the C4 self-edge, and R18 enforces it.
6. **Docs.** `docs/agents/invariants-graph.md`, the stage-end paragraph: the self-edge, and why
   it never routes on its own.

## Verify

- `make check` passes.
- On the 0.423 binary (C6): every package validates. Node counts are unchanged. Edge counts rise
  by the number of listed stages in the package. Record the new counts for task 12's baseline
  table. Copies of `refute_fix` count once per importer.
- On the scratch server: a probe like P1 with a real `fabro-io stage-end` hook line. Use an agent
  stage on `coders-a-bg` that is told not to submit. Expect one re-run per missing result, up to
  `MAX_RERUNS`, and then the gate.
- On 0.362: `make check-host` passes. Record its new counts too. They become the 0.362 baselines
  until cutover.

## Acceptance criteria

- R18 fails when a listed stage loses its self-edge (test it once and revert).
- The scratch re-run is recorded in this task's report with its run id.
- Pushed before task 09.

## Report
