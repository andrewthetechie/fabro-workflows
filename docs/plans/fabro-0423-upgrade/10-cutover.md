# 10 · Cutover: drain, back up, start 0.423

## Outcome

Production runs `0.423.0-nightly.0`. The scheduler dispatches again. Auto-merge is off (D5) and
the background lane is off (D8) until task 12's canary watch passes.

## Read first

- The overview: D2–D8, rule 3, C6, C7.
- `~/fabro-archive/0362/REVERSAL.md` (task 09).
- `AGENTS.md` *The server* and `ops/README.md` *The coder scheduler* (how to stop and start the
  scheduler, and the drain).

## Preconditions (check them, do not assume them)

- Task 09's acceptance criteria all hold.
- The operator confirmed D5, D6 and D7. Their answers are in the overview.
- No fabro upgrade or restart is already in progress, and no deploy runs from the other checkout.
- **Every finished run is summarized (D4).** The scheduler's store has a `run_summary` row with
  status `ok` or `missing` for every terminal run in `run_history`. Query it. Wait for the
  collector, or run it by hand, until the count of unsummarized terminal runs is zero. Record the
  count.
- Calibration jobs that are queued read their verdicts from fabro's events of runs that already
  finished. Let them finish, or cancel them, before step 2.

## Steps (host: `ssh andrew@10.10.0.32`, `cd ~/fabro`)

1. **Kill switches.** Set `FABRO_AUTO_MERGE` off (D5), with the command `docs/agents/deploying.md`
   names. Set `SCHEDULER_BACKGROUND=off` (D8) in `~/fabro/.env`. Record the cutover moment in
   UTC (D7).
2. **Drain.** Stop the scheduler's dispatch (`docker compose stop scheduler`). Wait up to two
   hours for the running runs to finish. Then cancel the rest with `POST /runs/{id}/cancel`, and
   record each id with its issue. The scheduler requeues cancelled runs when it starts again
   (decision 15 in `reconcile.py`).
3. **Stop fabro.** `docker compose stop fabro`.
4. **Volume tarball** to `~/fabro-archive/0362/fabro-storage.tar.gz`, fabro stopped. Copy the
   scheduler's database to `~/fabro-archive/0362/scheduler.sqlite3`.
5. **Repin.** `FABRO_VERSION=0.423.0-nightly.0` in `~/fabro/.env`. Then
   `docker compose up -d fabro`. This is the one step that recreates fabro. Watch the log until
   `API server started`, and compare the migration lines with task 09's.
6. **Read back.** `system/info`. The automations, environments and variables, as in task 09
   step 4. The overlay diff of the slatedb rewrite.
7. **Gates.** `make check-host` from the Mac (C6 path, task 07). `fabro model test` for every
   stylesheet model.
8. **Start the scheduler.** `docker compose up -d --no-deps scheduler`. Read its log for the
   first dispatch and the first summary of a 0.423 run.
9. **Push task 11.** Push it at once, then deploy what it touches.
10. **First runs.** Watch the first dispatched run of each workflow with `fabro events <run> -p`
    and the Factory MCP's `get_run`. Task 12's canary watch starts here.

## If the server does not start

Read the log. Fix a configuration cause forward, and record it in the overview's findings. If the
cause is a fabro bug with no configuration fix, follow the runbook's first path (D2).

## Acceptance criteria

- `docker exec fabro-fabro-1 fabro --version` prints `0.423.0-nightly.0`. The container is
  healthy.
- `make check-host` passes.
- The scheduler dispatched a run, and the run started on 0.423.
- The cutover moment and the cancelled run ids are in the report.

## Report
