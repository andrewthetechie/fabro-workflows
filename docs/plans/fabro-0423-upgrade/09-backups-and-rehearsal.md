# 09 · Backups, the reversal runbook, and a rehearsal on a copy of the live database

## Outcome

The 0.362 state is backed up (C7). A reversal runbook with real paths is on the host. A throwaway
0.423 server, started on a copy of today's database and overlay, proves the migration on real
data: start-up time, what happens to the 0.362 runs, the overlay rewrites, and the validation and
catalog results. If anything differs from the overview's findings, task 10 waits until the
difference is understood.

## Why

Task 01's scratch server has a fresh database, so it cannot show the migration (F17, F18). The
production database holds two months of 0.362 runs, sixteen-plus automations, the environments,
the variables, the secrets and the MCP catalog. The last series found its two blockers (R1 and
R2 of `docs/fabro-upgrade/`) this way.

## Read first

- `docs/fabro-upgrade/01-backups-and-reversal.md` and `02-rehearsal.md`. This task repeats their
  method with the new paths, and their safety properties apply unchanged.
- The overview: D2, D4, F15–F18, C6, C7.

## Preconditions

- Tasks 02–08 are pushed. Their deploys are done (`make deploy-images`, `deploy-scheduler`,
  `deploy-mcp`, `deploy-notify`). Production has run on them for at least one day with no
  regression on 0.362.

## Steps (host)

### A. Backups and the runbook

1. Online backups to `~/fabro-archive/0362/` (C7): `sqlite3 … ".backup …"` of the live database
   from a helper container, and copies of the overlay, `~/fabro/.env` (mode 600) and the compose
   file. Use the commands of `docs/fabro-upgrade/01` step by step, with `0362` in place of `0354`.
2. Write `~/fabro-archive/0362/REVERSAL.md`. It has two paths:
   - **Before 0.423 accepted new work:** stop fabro, restore the volume tarball of task 10 step
     4, set `FABRO_VERSION=0.362.0-nightly.0`, start, then redeploy the images and the scheduler
     from the commit before task 11.
   - **After 0.423 accepted new work:** restore `fabro.sqlite3.pre-migration.bak` (F17), remove
     the `-wal` and `-shm` files, and start 0.362. State in the runbook that every 0.423 run is
     lost on this path.

   The runbook names the repo commit to return to for each path. Task 11's commits are 0.423
   only and must be reverted on either path.

### B. The rehearsal

Keep every safety property of `docs/fabro-upgrade/02`: a separate volume
(`fabro-rehearsal-0423`) and container, `127.0.0.1:32299` only, **no Docker socket**, no
`/storage/scripts` and no `/storage/secrets`, and a scratch `FABRO_HOME` for any CLI call. The
copy's automations can try to fire. Without a socket they fail, so remove the container when the
rehearsal ends.

1. Copy the live database online into the new volume, with `.home`, `objects`, `server.env` and
   `server.dev-token`, as in `docs/fabro-upgrade/02` step 1.
2. Start `ghcr.io/fabro-sh/fabro:0.423.0-nightly.0` on the copy. Time the start-up. Save the
   whole log to `~/fabro-archive/0362/rehearsal.log`.
3. Record:
   - every migration line, the `pre-migration.bak` file and its size.
   - the overlay rewrite of `[server.slatedb]` (F18) and its backup file.
   - any other settings migration the log names (on the Mac, a `[environments]` table in the
     overlay moved into environment files). Diff the overlay against the backup.
4. Read back the server state with the API: automations (count, triggers, enabled flags, and the
   `description` that carries the per-repository auto-merge switch), environments (their images
   and `network`), variables, secrets (names only), MCP servers. Compare each with production.
5. **The 0.362 runs (F17, D4).** `GET /runs?page[limit]=5` and, for three old run ids,
   `GET /runs/{id}`, `/stages` and `/events?after=0`. Record whether each answers, and its
   status and body. The scheduler and the MCP must survive a 404 or an empty stream for an old
   run. Read `reconcile.py` and `get_run.rs` for that case, and add a test there if one is
   missing.
6. **Validation (C6)** of all sixteen packages from `main`, in the copy's container.
7. **The catalog.** `fabro model test` for every stylesheet model (U9). Here the vault is real.
   Run only the probe, which sends one short request per model. Record the probe reports.
8. Remove the rehearsal container and volume.

## Acceptance criteria (all required before task 10)

- Backups exist, and the database backup passes `PRAGMA integrity_check`.
- The rehearsal server started and answered `system/info` with `0.423.0-nightly.0`.
- The automations, environments, variables, secrets and MCP servers match production.
- All sixteen packages validate (C6), with the counts of task 03's report.
- Every stylesheet model resolves.
- The behaviour of old runs is recorded, and the scheduler and MCP handle it.

## If something differs

Stop. Write the difference in the report and in the overview's findings with the log lines.
Do not change production.

## Report
