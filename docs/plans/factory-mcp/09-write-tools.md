# Task 09: `cancel_run`, `set_pool_drain` and the read-only switch

Read `00-overview-and-contracts.md` first (F6, F7, O3, O11, C7, C9, C10 `cancel_run` and
`set_pool_drain`). Read the three pool POST routes in `fs/app.py` (`cancel`, `drain`, `undrain`)
whole, and `CONTEXT.md` **Drain**.

## Goal

The two writes behave exactly as C10 says, reach only the scheduler, and stop before any upstream
call when `FACTORY_MCP_READONLY=1`.

## Steps

1. **No recording.** These are POSTs, and C13 forbids recording them. Write the fixtures from the
   route code: the 200 bodies, and each error body as FastAPI renders an `HTTPException`
   (`{"detail": "..."}`). Quote the `detail` strings from `fs/app.py` verbatim.
2. **`cancel_run`** (C10). Tests, each with a stub that **counts the requests it gets**:
   - read-only → `read_only`, with zero requests
   - a run in no lease → `not_found`, with one GET and no POST
   - 200 with a matching id → success
   - 200 with a different id → `conflict` naming that id
   - each 409 → `conflict` quoting the detail
   - 404 → `bad_argument`
   - 502 and 503 → `upstream_unavailable` quoting the detail
   - a test that greps `src/` for fabro's cancel route (the `/cancel` path on the fabro base URL)
     and fails on a match
3. **`set_pool_drain`** (C10). It validates `pool` with task 07's function. Tests:
   - read-only → `read_only`, with zero requests
   - an unknown pool → `bad_argument`, with no POST
   - drain → `/drain`, and undrain → `/undrain`
   - the result reflects the response body, not the request
4. **Descriptions.** `cancel_run`'s description says it cancels a leased run through the
   scheduler, that the run ends `failed`/`cancelled`, and that it cannot be undone.
   `set_pool_drain`'s says that a drain lets the current run finish (**Drain**).

## Done when

- `CHECK_CARGO=always make check` passes.
- One local commit: `feat(factory-mcp): cancel_run, set_pool_drain, read-only switch (factory-mcp 09)`.
