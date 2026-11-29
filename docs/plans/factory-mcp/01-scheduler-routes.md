# Task 01: the scheduler's history filters, the per-run route and the rank tier

Read `00-overview-and-contracts.md` first (F1–F4, C1, C2, C3, C13). Read `ops/README.md` *The coder
scheduler*. Before you edit, read these whole:
- `fs/app.py`: `api_history`, `_history_query`, `_history_payload`, the `/api/queue` route and
  `_queue_item_payload`
- `fs/store.py`: `history_rows`, and the `run_history`, `run_summary` and `run_task_reviews` DDL
- `fs/queue.py`: `rank`
- the tests that cover these: `grep -ln 'api/history\|history_rows\|def test.*rank' ops/scheduler/tests`

## Goal

The scheduler answers the three questions the server needs without a database read: one run with
its summary, a filtered window of runs, and the rule that ranked each queue item.

## Steps

1. **Filters (C1).**
   - Add the eight query parameters to `api_history`.
   - Validate them in `_history_query`, or a sibling of it, and answer `400` with a `detail` that
     names the parameter.
   - Pass them to `store.history_rows` as one typed filter object, and build the `WHERE` clause from
     bound parameters.
   - `cursor` with a `sort` other than `finished_at` is `400`.
   - Keep `sort`, `dir` and `limit` exactly as they are.
2. **Payload (C1).** Add `workflow`, `target_kind`, `precheck_verdict`, `had_pack` and
   `had_orientation` to `_history_payload`. Check each column's storage type in the DDL. Publish a
   0/1/NULL column as a boolean or `null`, the way `merged` is. Confirm that the `/history` HTML page
   and its JavaScript do not break on the extra keys.
3. **Per-run route (C2).**
   - Add `GET /api/history/{run_id}`, backed by a new `store` method that reads the three tables in
     one connection.
   - Parse the JSON TEXT columns with `json.loads`. On a parse failure, publish
     `{"unparsed": text}`.
   - Answer the 404 with C2's sentence, and answer `400` for a malformed id.
   - Register the route **before** any catch-all route, and check that `/api/history` itself still
     resolves.
4. **Rank tier (C3).**
   - Add `rank_tier(item, ceiling)` to `queue.py` and make `rank` use it. The tie-break keys and
     the order must not change.
   - Give `_queue_item_payload` the ceiling and publish `rank_tier`.
   - Keep the existing rank tests passing unchanged. That is the proof that the order did not move.
5. **Tests** (pytest, `ops/scheduler/tests/`, in the style of the neighbouring files):
   - each filter alone, two filters combined, and every `400` case
   - the cursor walking a 5-row table in pages of 2, in both directions, with a `finished_at` tie
     broken by `run_id`
   - the per-run route's three cases: a row with a summary, a row without one (`summary: null`, and
     no `0` anywhere a `NULL` was stored), and no row (404)
   - an unparseable JSON column
   - each of the four tiers, and a queue whose items fall into all four, checked in order
6. **Fixtures (C13).** Write three files from the test client's responses, with synthetic data
   already anonymous:
   - `ops/factory-mcp/tests/fixtures/scheduler/history-list.json`: 3 rows, one per `target_kind`
   - `history-run-summarized.json`, and `history-run-unsummarized.json` (`summary: null`)
   - `queue-tiers.json`: 4 items, one per tier

   A small pytest that writes them is acceptable if it runs only under an explicit env var. Commit
   the files.
7. Run `uv run pytest` in `ops/scheduler/` and `make check`.

## Do not

- Do not change `ORDER BY`, the default limit or any existing key's name or type.
- Do not add auth, and do not touch any POST route.
- Do not deploy. Task 12 runs `make deploy-scheduler`.

## Done when

- `uv run pytest` passes in `ops/scheduler/`. Record the passed count.
- `make check` passes.
- The three fixture files exist and contain no repository name from `repos.toml`.
- One local commit: `feat(scheduler): history filters, GET /api/history/{run_id}, rank_tier (factory-mcp 01)`.
