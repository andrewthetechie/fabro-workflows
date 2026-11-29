# Task 07: `get_queue`, `get_pools`, `get_scheduler` and `get_scorecard`

Read `00-overview-and-contracts.md` first (F5, F6, F8, C3, C8, C9, C10 for the four tools, C13).
Read the route functions of `/api/queue`, `/api/pools`, `/api/box-health`, `/health`,
`/api/background/calibration`, `/api/scorecard` and `/api/scorecard/workflows` in `fs/app.py`, and
the payload builders they call.

## Goal

"What is queued and why", "which pool is drained", "is the scheduler gated or in peak hours" and
"what did the factory merge this week" are answered in one call each.

## Steps

1. **Record** each route live (C13) and anonymize into `fixtures/scheduler/`:
   - `pools.json`, with at least one lease and one drained pool
   - `box-health-24.json`
   - `health.json`
   - `calibration.json`
   - `scorecard.json` and `scorecard-workflows.json`

   `/api/queue` has no `rank_tier` until task 12. Its live recording proves the other fields, and
   task 01's `queue-tiers.json` proves the tier.
2. **`get_queue`.** Pass `rank_tier` through unchanged. A queue item without `rank_tier` is
   `upstream_unavailable` naming `rank_tier`, because a missing tier means an undeployed scheduler,
   and the error says so. Cut the title to 80 characters on a character boundary. Tests: the four
   tiers in order, the missing tier, and the cap on a 300-item queue.
3. **`get_pools`.** Group by `box_host`. Tests:
   - two pools on one host
   - a `null` host
   - `hours` 0 and 169 → `bad_argument`
   - the box-health call failing → `upstream_unavailable` for the whole tool, because the result
     would be half a picture
4. **`get_scheduler`.** Test the calibration failure path (C10) and a `disk: null`, which is passed
   through as `null`, never as `{gated: false}`.
5. **`get_scorecard`.**
   - Write the list of kept keys from the recordings into one constant, and test that each kept
     key is present in the fixture result.
   - `by_workflow` with `repo` is `bad_argument`.
   - Dates are passed through after the C6 check.
   - If the scorecard's JSON nests per-run lists, drop them and say so in the tool description.
6. **The pool-name source.** Write the one function that reads `coder_pools` from `/health` for
   C6's `pool` rule now. Task 09 uses it.

## Done when

- `CHECK_CARGO=always make check` passes.
- One local commit: `feat(factory-mcp): get_queue, get_pools, get_scheduler, get_scorecard (factory-mcp 07)`.
