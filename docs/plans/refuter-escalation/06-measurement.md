# 06. Record the Refuter escalation

Read `00-overview-and-contracts.md` first: C5, C9, D10, and the Facts' *The summary* line.
Read `ops/README.md` *The coder scheduler* before you edit `ops/scheduler/`.

Task 08's read needs four numbers, and the operator needs them from the scorecard and from
`get_run`, never from an event export:

- how many holds escalated;
- what the escalation ruled;
- what became of a cleared PR;
- whether a cleared PR needed a human fix.

## Steps

1. **`summary.py`** (`ops/scheduler/src/fabro_scheduler/summary.py`):
   - Add a frozen dataclass `RefuteEscalation(outcome: str, cleared: int | None, upheld:
     int | None)` beside `RefuteVerdict` (`:243`).
   - Give `WorkflowNodes` a field `refute_escalate_gate: str | None`: `"refute_escalate_gate"`
     for `ralph` and `ralph-v2`, `None` for `backlog`.
   - In the event loop, beside the `refute_gate` branch (`:695`), read that node's
     `stage.completed` `context_updates`: `refute_escalation`, `refute_escalation_cleared`,
     `refute_escalation_upheld`. Append one `RefuteEscalation` per visit that published an
     outcome.
   - Add `refute_escalation: list[RefuteEscalation]` to `RunSummary`, default `[]`.
   - Leave `refute` as it is (D10).

2. **`store.py`**:
   - Add `"refute_escalation": "refute_escalation TEXT"` to the `"run_summary"` added-columns
     map (`:553-582`), with a comment: NULL on a run summarized before the escalation existed.
   - Write it as `json.dumps([asdict(e) for e in summary.refute_escalation])` in the upsert,
     and read it back wherever `refute` is read for `/api/history/<run_id>` (`:1989`).

3. **The scorecard** (`ops/scheduler/src/fabro_scheduler/scorecard.py`):
   - Add one row after the *Refuter hygiene rulings* row (`:824`), in the table and in the
     `format=md` form: `| Refuter escalations: visits / cleared / partial / upheld / invalid
     | … |`.
   - Add a second row: `| Escalation-cleared runs: merged / with an operator commit | … |`.
     It counts runs with at least one `cleared` escalation, whether the run's PR merged, and
     whether `pr_facts.operator_commits > 0`, the way the existing rows join `pr_facts`.

4. **The MCP** (`ops/factory-mcp/src/tools/get_run.rs:29-55`):
   - Add `"refute_escalation"` to `SUMMARY_FIELDS` after `"refute"` (the array length becomes
     14).
   - Add it to `DROP_ORDER` before `"refute"`, so it leaves the result just before the
     Refuter's own verdicts do.
   - Extend the tests that pin the field list and the cap order.

5. **Tests.**
   - **`ops/scheduler/tests/`**, following the existing refute-summary and scorecard tests:
     - Summary events with two escalation visits give two rows, in order.
     - A `backlog` run gives `[]`.
     - A run summarized from events with no escalation stores `[]` and reads back.
     - An older row with a NULL column reads back as absent, not as an error.
     - The two scorecard rows count a fixture window correctly.
   - **`ops/factory-mcp`**: `cargo test`.

## Done when

- `uv run pytest` in `ops/scheduler/` passes.
- `cargo test` in `ops/factory-mcp/` passes.
- `make check` passes; it runs cargo when `ops/factory-mcp/` changed.
- `jq '.packages' ops/factory-mcp/catalogue.json` is unchanged: no package was added.
- Commit: `feat(scheduler, factory-mcp): record the Refuter escalation`.
