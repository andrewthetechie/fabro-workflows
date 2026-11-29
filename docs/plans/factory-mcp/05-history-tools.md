# Task 05: `list_runs` and the `run_history` half of `get_run`

Read `00-overview-and-contracts.md` first (F1, F2, F4, C1, C2, C8, C9, C10 `list_runs` and
`get_run` step 1, C13). Read task 01's commit and its three fixtures.

## Goal

"Which runs failed this week" and "how did run X end", answered from Run history in one call each,
cut by the cap with a working cursor.

## Steps

1. **Scheduler client** (`upstream.rs` or `upstream/scheduler.rs`).
   - Write typed structs for the C1 row and the C2 body. Fields the tools read are required. Every
     other field is ignored.
   - A missing required field is `upstream_unavailable`, naming the route and the field (C9).
   - Build query strings with the client's encoder, never with `format!`.
2. **Record** one live `/api/history?limit=3` response (C13). Anonymize it as
   `fixtures/scheduler/history-live.json`. Its rows will lack the five C1 fields, because task 01
   is not deployed. That is expected. This fixture proves the old fields parse. Task 01's fixture
   proves the new ones.
3. **`list_runs`** (C10).
   - Map `outcome` to the scheduler's `kind`, and rename `kind` to `outcome` in each returned row.
   - Request `limit + 1` and build the cursor from the last returned row.
   - The cap is the C8 helper.
   - Tests:
     - filters reach the query string
     - `outcome` round-trips
     - a page that the byte cap cuts before the row cap yields a `next` whose cursor is that
       last row
     - `limit` 51 is `bad_argument`
     - a row missing `run_id` is `upstream_unavailable` naming `run_id`
     - a `merged: null` row stays `null`
4. **`get_run`, step 1** (C10).
   - Route 200 → `source: run_history`.
   - `summary: null` → the `not summarized yet` note.
   - `status` `missing` or `error` → `status` and `error` only.
   - The cap drop order exactly as C10 lists it.
   - Route 404 → hand over to step 2 of `get_run`, which task 06 builds. For now, return
     `not_found` with `COVERAGE` and leave a clearly named hand-over function.
   - Tests use the two task-01 fixtures and a synthetic oversized summary, which proves the drop
     order.

Upstream calls in tests go to a local stub server (or a trait the stub implements) that serves the
fixture files. No test reaches the network.

## Done when

- `CHECK_CARGO=always make check` passes.
- One local commit: `feat(factory-mcp): list_runs and get_run from run history (factory-mcp 05)`.
