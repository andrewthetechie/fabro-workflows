# Task 06: the fabro half of `get_run`, and `get_run_routing`

Read `00-overview-and-contracts.md` first (F9, C9, C10 `get_run` step 2 and `get_run_routing`,
C13). Read `fs/fabro.py` (`get_run`, `get_stages`, the event pager) and the event shapes listed at
the top of `fs/summary.py`. Read the `docs/agents/invariants-host.md` row about sandbox reads.

## Goal

"Why is run X stuck" and "which edges did it take" are answered from fabro for a run that is
still live or that holds no lease.

## Steps

1. **Record** (C13, through the one-remote-command form). Pick one finished `ralph` run and one
   running run from `curl -s http://10.10.0.32:32280/api/pools`. Record:
   - `runs/<id>`, for both
   - `runs/<id>/stages`, for the running one
   - `runs/<id>/events?limit=50&since_seq=1`, plus one later page that contains `edge.selected`
     (find its `since_seq` with a `jq` filter on the host, not by pulling the whole log)
   - a 404, for a well-formed id that does not exist

   Anonymize, trim, and save under `fixtures/fabro/`. **Look at a recorded `edge.selected` event.**
   If its properties carry the selection reason (a condition, a label or a reason string), note the
   key in a code comment and use it for `why`. If they carry none, stop and report with the
   event's property keys.
2. **Fabro client.** Bearer `FABRO_API_TOKEN`. The run, the stages and an event pager that yields
   events page by page and never holds the whole log. It stops at `meta.has_more == false`, at 200
   pages, or at the 60 s deadline (C9).
3. **`get_run`, step 2** (C10). Replace task 05's hand-over stub.
   - Compute `last_event_age_s` from `timestamps.last_event_at` with a parser that accepts more
     than six fractional digits (see `ops/fabro-run-status.sh:84`).
   - Include `pending_control` only when it is non-null.
   - With the scheduler unreachable, still answer from fabro, with
     `"history": "upstream_unavailable"`.
   - Tests:
     - live run
     - finished run with no lease
     - fabro 404 after a scheduler 404 → `not_found` with `COVERAGE`
     - scheduler down while fabro answers
     - a run record missing `lifecycle` → `upstream_unavailable` naming it
4. **`get_run_routing`** (C10).
   - It keeps `edge.selected` only, as `{seq, ts, from, to, why}`, and returns the last `limit`
     edges with `total_edges`.
   - On a fabro 404 it falls back to `summary.path` with the `PATH_TAIL` note.
   - Tests:
     - a two-page stream, paged with `since_seq` = last seq + 1
     - `limit` cutting the head
     - the fallback
     - neither source → `not_found`
     - the deadline exceeded → `upstream_unavailable`, naming the last seq reached
5. **The no-sandbox rule.** Add a test that greps the crate's `src/` for `sandbox/file` and fails on
   any match. That is #83's acceptance criterion 15 in code.

## Done when

- `CHECK_CARGO=always make check` passes.
- One local commit: `feat(factory-mcp): get_run from fabro, get_run_routing (factory-mcp 06)`.
