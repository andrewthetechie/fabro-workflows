# 08 · Discord notices on 0.423

## Outcome

`discord-notify.sh` finds the run and its enrichment (repository, issue, PR URL, triage
questions, summaries) on both versions. The design for moving the five `checkpoint_saved` hooks
is ready for task 11 (contract C5). The script ships before cutover with `make deploy-notify`.

## Why

On 0.423, `checkpoint_saved` hooks never run (F9), `/runs/{id}/state` has no run context (F15),
and `FABRO_RUN_ID` is `petri` (F11). Each fact alone would stop the PR-opened, merged and blocked
notices, or empty them.

## Read first

- `.fabro/workflows/backlog/scripts/discord-notify.sh` whole. It runs in the fabro server
  container (Alpine: `/bin/sh`, `wget`, no `jq`, no `curl`). `backlog/scripts/` changes are a
  deploy (`AGENTS.md`).
- `docs/research_improvements/04-confirmed-dead-ends.md` #1 and #2 (why the script exists).
- `probe-report.md` U1 (the run id in a host hook) and U8 (the stream is readable at
  `stage_complete`).
- The report hooks in `backlog/workflow.toml` lines 290–400 and their comments, and their copies
  in `ralph`, `ralph-v2`, `pr-review` and `dependabot` (R7 keeps them the same).

## Steps

1. **The run id.** Add the shell form of C2 to the script, as `resolve_run_id`:
   1. `FABRO_RUN_ID`, when it is a ULID.
   2. Else the hook context's `run_id` from stdin, when it is a ULID.
   3. Else the U1 source for host hooks.

   If U1 found no source for host hooks, use the fallback: list the active runs
   (`GET /runs?status=running`). Select the one run whose `workflow` matches `FABRO_WORKFLOW`
   and whose running stage (`/stages`) is `FABRO_NODE_ID`. When zero or two runs match, send the
   notice without a link and with the text `run: unknown`. Never guess between two runs.
2. **The enrichment.** Add a reader that pages the run's stream with `wget` and `grep` and pulls
   the newest value of each key from `step.finished` `context_updates`. Keep the `/state`
   reader. Select the reader by the presence of `"event_contract_version"` in the first page.
   The keys are the ones the script reads today: `issue_number`, `pr_url`, `triage_questions`,
   `arch_summary`, `dep_summary`, `mq_summary`, `scout_summary`, and any other key that
   `grep -n 'state"' discord-notify.sh` shows.
3. **Size.** A stream can be large. Keep the script's rule of one pass per field, or write the
   pages to a temporary file once and grep the file. Delete the file on exit. Set a time limit
   on each `wget` as the script already does.
4. **Tests.** The script has no test today. Add `ops/gate_tests/test_discord_notify.py`. It runs
   the script under `busybox sh` (or `/bin/sh`) with a stub `wget` that serves a 0.362 `/state`
   fixture or a 0.423 stream fixture, and a stub webhook that records the posted body. Assert the
   message for `complete`, `merged`, `blocked` and `needs-human` on both shapes.
5. **Deploy.** `make deploy-notify`. Confirm on 0.362 that the next merged or blocked notice is
   unchanged.
6. **Task 11's edit, prepared now.** Write the exact `workflow.toml` diff for C5 in this file's
   report: `event = "checkpoint_saved"` → `event = "stage_complete"` on the five hooks in each of
   the five packages, and the new comment text. The old comment explains the race that made
   `checkpoint_saved` necessary on 0.362. The new one cites U8. Do not push the diff before
   cutover. On 0.362, `stage_complete` has the race.

## Acceptance criteria

- The new gate test passes for both shapes in `make check`.
- `discord-notify.sh` is deployed. One real 0.362 notice after the deploy has its link and its
  enrichment.
- The task 11 diff is in the report and passes C6 on the 0.423 binary.

## Report
