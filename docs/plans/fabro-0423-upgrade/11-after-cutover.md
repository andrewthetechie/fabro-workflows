# 11 · Repo changes that are valid only on 0.423

## Outcome

The changes that 0.362 cannot run are on `main`, pushed right after task 10 step 8. The 0.362
paths that tasks 02–08 kept for the transition are removed, or listed with a removal date.

## Read first

The overview: C5, C6, rule 2. Task 08's report (the prepared diff). Task 07's report (the 0.362
paths in `check-host.sh`).

## Precondition

The host runs 0.423 (task 10 step 5 is done).

## Steps

1. **Notices (C5).** Apply task 08's diff: `checkpoint_saved` → `stage_complete` on the five
   report hooks in `backlog`, `ralph`, `ralph-v2`, `pr-review` and `dependabot`. R7 checks that
   the hooks stay the same across packages. Update R7 for the new event, and fail any
   `checkpoint_saved` hook (it never runs on 0.423, F9).
2. **Settings example.** Remove `[server.slatedb]` from `ops/settings.toml.example` (F18).
   Confirm that the production overlay no longer has it.
3. **`check-host.sh`.** Remove the 0.362 path and the `fabro parse` parity step (task 07's
   decision).
4. **`check-graph-invariants.py`.** Remove `--normalize`, and `--dump` too if the parity
   replacement of task 07 does not use it.
5. **Baselines.** Replace the `AGENTS.md` baseline paragraph with a table: package, nodes, edges,
   the warning rules of C6, and the date verified on 0.423. Keep the reasons for the deliberate
   warnings (F6), and remove the history sentences that only describe 0.362 node counts. Task 12
   checks the final text.
6. **Optional loop budgets.** For each `info.budget.default` note (F7), decide whether the
   500-firing cap can be reached. Poll loops are the risk (`watch_checks` and other `sleep`
   loops). For a loop that can approach 500 firings, set `max_visits` on its node with a
   comment that states the bound, or restructure the loop. Record each decision.
7. **The adapters.** Keep the 0.362 paths of `stream.py`, the Rust adapter, the ops scripts and
   `discord-notify.sh` for 30 days after cutover. The reversal runbook may need them. Add a dated
   line to each: "remove the 0.362 path after <date>". Open a GitHub issue in this repository for
   the removal.

## Verify

- `make check` passes. `make check-host` passes on 0.423.
- After step 1: the next PR-opened notice arrives with its link and its PR URL.

## Acceptance criteria

- `grep -rn 'checkpoint_saved' .fabro/workflows/` matches only comments.
- The removal issue for the 0.362 paths exists, and its number is in this report.

## Report
