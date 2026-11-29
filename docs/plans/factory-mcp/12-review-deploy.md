# Task 12: review, push, deploy, verify live (reviewer and operator)

Not an AFK task. The operator and a reviewing session work it together, after task 11's report.

## 1. Review

- Read `build-report.md`, then review `git log origin/main..main` against `00` and #83 with
  `/code-review`. Apply the lessons recorded for reviewing a series:
  - trace the empty paths
  - grep for placeholders and for `not built yet`
  - run each tool against fixtures in the order a real session would call it
  - check the host-side lists: the `all` steps, `verify` and check-host
- Fix in new local commits, then run `CHECK_CARGO=always make check` and `uv run pytest` in
  `ops/scheduler/` again.

## 2. Group A: the scheduler (task 01)

The scheduler change is additive and the server depends on it, so it ships first.

1. Push the commits up to and including task 01, which is the docs folder plus 01:
   `git push origin <task-01-hash>:main`.
2. `make deploy-scheduler` from a clean checkout at that commit (`~/.fabro-deploy/fabro-workflows`).
   A recreate fails no run.
3. Live checks:
   - `curl -s ':32280/api/history?since=<7 days ago>&kind=failed&limit=3'` returns three rows
     carrying the five new fields
   - `/api/history/<one of those run ids>` returns the summary
   - `/api/history/01AAAAAAAAAAAAAAAAAAAAAAAA` → 404
   - `/api/queue` items carry `rank_tier`
   - the `/history` page renders

## 3. Group B: the server

1. **Secrets, before the push.** No GitHub token (M12): the server holds two secrets.
2. Create `~/fabro/factory-mcp.env` with one `umask 077` command, as `ops/README.md` *The
   factory MCP server* says.
3. Write the same `FACTORY_MCP_TOKEN` to `~/.fabro-deploy/factory-mcp.token` on the Mac, mode 600.
4. Push the rest: `git push origin main`.
5. `make deploy` from the deploy checkout. It rsyncs, recreates the scheduler (the compose file
   changed) and builds the server. It does **not** restart fabro, and `compose-up` is not run.
6. `make verify-host`: the factory-mcp tree, stamp and `/health` read `ok`.
7. `ssh andrew@10.10.0.32 'cd ~/fabro && docker compose ps factory-mcp'` shows `healthy`.
8. `make check-host` passes, smoke step included.

## 4. Live verification

Register the server (the skill's Setup) and call each tool once from a fresh session:
- `get_factory_map`, for each section
- `list_runs` for the last 7 days
- `get_run` on one summarized run, and on one live run (`source: fabro`)
- `get_run_routing` on the live run
- `get_scorecard`
- `get_queue`, where every item has a tier
- `get_pools`
- `get_scheduler`
- `get_precheck` (the calibration view; M12 removed `list_issues` and the per-issue form)
- `set_pool_drain(pool=<an already drained pool>, drained=true)` returning `drained: true`, with
  `/api/pools` unchanged (O4)
- `cancel_run` on a finished run id → `not_found` (O4)

Record each result's byte size. Any over 8192 is a failure.

## 5. Close

- ADR 0035: `**Status:** accepted (<date>)`, with one line naming the verification.
- `docs/README.md`'s row says **Live**, with the deploy time.
- ~~Comment on #95: the `held` definition (O10) that the scheduler page should share.~~ Dropped with
  `list_issues` (M12): the server reports no Held issues, so there is no definition to share.
- Comment on #83 with the deploy hash and the verification. Close it.
- Append a dated section to `~/.fabro-deploy/docs/FABRO-DEPLOYMENT-LOG.md`.
