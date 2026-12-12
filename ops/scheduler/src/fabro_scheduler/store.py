"""The scheduler's SQLite state: the issue cache, the per-repo ETag record, and the
coder leases.

Four tables, all owned exclusively by this service. The database is at
`/data/scheduler.db` on the compose `scheduler-data` volume, so it survives a
restart — and two of the things it holds are *only* safe because it does:

* `first_seen` — the starvation ceiling is measured from when *this scheduler*
  first saw an issue, and a restart that reset it would reset every item's wait;
* the `leases` table — a restart must adopt the leases it already holds rather
  than forget them and put a second run on a busy box. Draft 09's recovery
  reconciles those rows against fabro; it does not rebuild them.

**Only a successful fetch writes a cache row.** A failed fetch records the failure
against the repo and leaves every cached issue row alone, which is the difference
between a stale page and a page that says "starvation" because GitHub had a bad
minute. The lease tables are not inventory and are not covered by that rule: they
are written by dispatch, which never touches the cache.

`repo_affinity` is the one table not named in draft 08's contract, and it exists
because decision 11's soft affinity has to outlive a lease. `leases` holds only the
*active* claim — one row per box, deleted when the run ends — so after draft 09
releases a row there would be nothing left anywhere to say which box last ran a
repo, and `last_pool_for_repo` would always answer `None`.

Draft 11 adds two more, and both are operator state rather than inventory:
`overrides` (the UI's "make this next" mark, ephemeral by design — overview
decision 4) and `pool_state` (the **Drain** flag per coder instance). They live in
SQLite for the same reason the leases do: a restart that forgot a drained box would
quietly put new work straight back onto it, and an operator who drained a
misbehaving instance would have to notice and drain it again.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .github import Issue
from .prfacts import PrFacts
from .summary import RunSummary
from .usage import ModelUsage

log = logging.getLogger(__name__)

# How many times the collector tries to summarize a run whose events could not be
# read before it gives up on it. A 404 is not retried at all (`missing`).
SUMMARY_MAX_ATTEMPTS = 3

# `first_seen` is set once, on the first sighting, and never updated. `last_seen`
# is the observation time of the most recent sighting; both are ISO-8601 UTC.
SCHEMA = """
CREATE TABLE IF NOT EXISTS issue_cache (
  repo       TEXT    NOT NULL,
  number     INTEGER NOT NULL,
  title      TEXT    NOT NULL,
  labels     TEXT    NOT NULL,  -- JSON array of label names
  first_seen TEXT    NOT NULL,  -- ISO-8601 UTC; never rewritten
  last_seen  TEXT    NOT NULL,  -- ISO-8601 UTC; every successful sighting
  PRIMARY KEY (repo, number)
);

CREATE TABLE IF NOT EXISTS repo_etag (
  repo            TEXT PRIMARY KEY,
  etag            TEXT,
  last_attempt_at TEXT,
  last_success_at TEXT,
  last_error      TEXT
);

-- How many open issues of each repo carry a label that keeps them out of the queue
-- and that the operator wants to see counted (`agent-held`, `agent-stuck`, `needs-info`;
-- issue #95).
-- Written by the inventory poll. No row means never read, which the page shows as
-- unknown and never as zero. `etag` is NULL when the list ran to more than one page.
CREATE TABLE IF NOT EXISTS label_counts (
  repo       TEXT    NOT NULL,
  label      TEXT    NOT NULL,
  count      INTEGER NOT NULL,
  etag       TEXT,
  fetched_at TEXT    NOT NULL,  -- ISO-8601 UTC
  PRIMARY KEY (repo, label)
);

-- One row per coder instance currently holding a run. The primary key on
-- `coder_pool` is what makes double-dispatch to one pool impossible: it is the
-- database enforcing it, not the loop, so it holds even if the loop is entered
-- twice or two scheduler processes share the file. `run_id` is UNIQUE as a
-- second, different guard — the same run must never hold two boxes.
--
-- `queued_since` is the item's `first_seen`, copied off the `issue_cache` row at
-- dispatch, and it is the one column here that draft 08's contract does not name.
-- It is load-bearing for draft 09: the issue leaves the `agent` collection the
-- moment the scheduler labels it `agent-in-progress`, so `sync_repo` deletes the
-- cache row within a minute of dispatch and `first_seen` goes with it. Without a
-- copy here, a requeued item would come back with a fresh wait, its starvation
-- ceiling would restart, and decision 5's "nothing waits more than T" would be
-- quietly false for every item that ever failed. Nullable because it is optional
-- knowledge: draft 09 falls back to "now" when it is absent. Added now rather
-- than by draft 09 because `CREATE TABLE IF NOT EXISTS` will not add a column to
-- a table that already exists, and this one will exist on the host as soon as
-- draft 08 is deployed.
CREATE TABLE IF NOT EXISTS leases (
  coder_pool    TEXT PRIMARY KEY,
  repo          TEXT NOT NULL,
  issue_number  INTEGER NOT NULL,
  run_id        TEXT NOT NULL UNIQUE,
  dispatched_at TEXT NOT NULL,  -- ISO-8601 UTC
  queued_since  TEXT,           -- ISO-8601 UTC; `issue_cache.first_seen`
  workflow      TEXT NOT NULL DEFAULT 'backlog',  -- ADR 0029 O21: the arm
  -- 'issue', always, since the PR doctor was removed (2026-10-31); 'pr' was its follow-up
  -- review's kind, with the PR number in `issue_number`. Issue-shaped readers still filter on
  -- it, so a hand-written 'pr' row can never be counted as an issue run.
  target_kind   TEXT NOT NULL DEFAULT 'issue',
  -- A `ralph` run's Task list counted by `source`, as JSON. Written by the live run
  -- probe (`probe.py`), which is the only component allowed to read a sandbox. It is
  -- carried on the lease for the same reason `workflow` is: the release copies it
  -- into `run_history`, and by then the sandbox is stopped and must not be read.
  task_sources  TEXT                   -- JSON object: a Task's source -> count
);

-- The box that last ran each repo, kept after its lease is gone. Rewritten on
-- every acquire; one row per repo, most recent wins.
CREATE TABLE IF NOT EXISTS repo_affinity (
  repo        TEXT PRIMARY KEY,
  coder_pool  TEXT NOT NULL,
  recorded_at TEXT NOT NULL     -- ISO-8601 UTC
);

-- Draft 11. One row per issue the operator has bumped to the front. `override_rank`
-- is a signed integer that sorts *before* the starvation ceiling, ascending, so
-- `bump_override` takes `MIN(...) - 1` and the most recent bump wins. The row is
-- deleted the moment the item is dispatched: it means "next", not "forever"
-- (overview decision 4), and a mark that outlived its dispatch would pin an item
-- to the front of the queue for a reason nobody remembers.
--
-- Not a `priority` column and not in `repos.toml` on purpose: repo priority is a
-- reviewed policy decision, this is one operator's click, which is why the two
-- never share a field.
CREATE TABLE IF NOT EXISTS overrides (
  repo          TEXT    NOT NULL,
  issue_number  INTEGER NOT NULL,
  override_rank INTEGER NOT NULL,
  created_at    TEXT    NOT NULL,  -- ISO-8601 UTC
  PRIMARY KEY (repo, issue_number)
);

-- Draft 11. The **Drain** flag, one row per coder instance. A row is written only
-- when the operator drains or undrains a box, so "no row" and `drained = 0` mean
-- the same thing; `drained_pools` reads only the `1`s. Draining never touches the
-- lease column: the run already on the box keeps running (overview decision 15),
-- which is why this is a separate table and not a column on `leases`.
CREATE TABLE IF NOT EXISTS pool_state (
  coder_pool TEXT PRIMARY KEY,
  drained    INTEGER NOT NULL DEFAULT 0
);

-- Operator switches that apply to the whole scheduler, one row per switch, written
-- only by a click. `peak_override` = 1 lets the dispatch loop run through the
-- provider's peak hours (`peak.py`); no row reads as 0. In SQLite for the same
-- reason as `pool_state`: a restart must not silently flip what the operator chose.
CREATE TABLE IF NOT EXISTS scheduler_flags (
  name  TEXT PRIMARY KEY,
  value INTEGER NOT NULL
);

-- How many times each issue has been requeued after a failure. The requeue rule
-- is what keeps work moving across a fabro restart, and it is also the one rule
-- that can loop: it puts the issue straight back at the front of the queue, so a
-- failure that recurs every time reserves a coder box forever and never reaches a
-- human.
--
-- That is not hypothetical. On 2026-09-19 fabro classified a **flaky unit test**
-- as `category: "transient_infra"` (run 01M2X2MVPC2NXY1BW5CVKPFF3S, a test the run
-- never touched, on a `main` whose own CI was green). Until the same day's fix to
-- `last_failure_category` that category could never be read, so the predicate was
-- dead code and the loop was unreachable; repairing the read is what arms it.
--
-- Cleared when the issue reaches an ending that is NOT a requeue, because that is
-- the issue leaving the queue on its own terms.
CREATE TABLE IF NOT EXISTS requeue_counts (
  repo         TEXT    NOT NULL,
  issue_number INTEGER NOT NULL,
  count        INTEGER NOT NULL DEFAULT 0,
  last_at      TEXT    NOT NULL,  -- ISO-8601 UTC
  PRIMARY KEY (repo, issue_number)
);

-- The background lane (more-local-inference C7). One row per box-only job, which is a
-- queue entry of its own: it takes no lease, so it is not in `leases` and not in
-- `run_history`, and the lane's whole state is here. `target` is what the job is about
-- inside its repo (a PR number, an issue number, or an empty string for a job with no
-- target, like `box-noop`); `(kind, repo, target)` is unique while a job is `queued` or
-- `running`, which is what makes a producer idempotent.
--
-- `typical_box_minutes` is the run's whole expected wall time, from dispatch to finish,
-- including sandbox start, clone and dependency install, so it is compared with the
-- coder loop's predicted remaining gap. `cancels` counts the cancels a job has taken;
-- at 3 it needs a gap twice that long before it is picked again (D9), so a job that
-- keeps losing its box cannot starve the others.
CREATE TABLE IF NOT EXISTS background_jobs (
  job_id              INTEGER PRIMARY KEY AUTOINCREMENT,
  kind                TEXT    NOT NULL,
  repo                TEXT    NOT NULL,
  target              TEXT    NOT NULL DEFAULT '',
  inputs_json         TEXT    NOT NULL DEFAULT '{}',
  priority            INTEGER NOT NULL,
  typical_box_minutes INTEGER NOT NULL,
  created_at          TEXT    NOT NULL,  -- ISO-8601 UTC
  state               TEXT    NOT NULL,  -- queued | running | done | failed | skipped
  run_id              TEXT,
  box                 TEXT,
  cancels             INTEGER NOT NULL DEFAULT 0,
  last_started_at     TEXT,
  last_finished_at    TEXT,
  outcome             TEXT,
  -- Unused since 2026-10-31: the retired PR doctor's follow-up review (more-local-inference
  -- D13, D14). Kept so existing databases need no migration; nothing reads or writes them.
  review_run_id       TEXT,
  review_dispatched_at TEXT,    -- ISO-8601 UTC; set only on a dispatch that succeeded
  review_failures     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS background_jobs_pick
  ON background_jobs (state, priority, created_at);

-- One row per released coder lease: what the run turned out to be. Written inside
-- the same transaction that deletes the lease, so a crash cannot lose the row and
-- the lease together (ADR 0008). Point-in-time: it records what the ending WAS, not
-- what became of the PR afterwards.
--
-- Every column the series needs is here, including the four the PR lookup does not
-- fill until a later task, because `CREATE TABLE IF NOT EXISTS` will not add a
-- column to a table that already exists -- the same constraint that put
-- `queued_since` on `leases` a draft early.
--
-- `run_id` is the key because it is already UNIQUE on `leases` and one dispatch
-- produces exactly one run. A requeued issue comes back under a NEW run id, so a
-- second attempt is a second row rather than a collision.
--
-- The four usage columns are token counts and costs at release time, split by
-- where the tokens were spent: `local` (the LAN box providers `box-a`/`box-b`/
-- `spark`) versus `hosted` (zai/kimi/moonshot etc.). They are NULL when fabro
-- could not answer `/runs/{id}/usage` at release (— on the page, like a PR
-- lookup that failed). Cost is in US dollars × 1e6 (micros) so it stays an
-- integer and never drifts through a float.
CREATE TABLE IF NOT EXISTS run_history (
  run_id          TEXT PRIMARY KEY,
  coder_pool      TEXT NOT NULL,
  repo            TEXT NOT NULL,
  issue_number    INTEGER NOT NULL,
  dispatched_at   TEXT NOT NULL,  -- ISO-8601 UTC, copied from `leases.dispatched_at`
  finished_at     TEXT NOT NULL,  -- ISO-8601 UTC
  kind            TEXT NOT NULL,  -- "succeeded" | "failed" | "dead" | "lost"
  reason          TEXT,
  category        TEXT,
  requeue_attempt INTEGER NOT NULL DEFAULT 0,
  pr_lookup       TEXT NOT NULL,  -- "found" | "none" | "failed"
  pr_number       INTEGER,
  pr_url          TEXT,
  merged          INTEGER,        -- 0 | 1 | NULL
  local_tokens    INTEGER,        -- token counts at release; NULL = no usage data
  hosted_tokens   INTEGER,
  local_cost_usd_micros  INTEGER,
  hosted_cost_usd_micros INTEGER,
  workflow      TEXT NOT NULL DEFAULT 'backlog',  -- ADR 0029 O21: `backlog` | `ralph` | `pr-review`
  target_kind   TEXT NOT NULL DEFAULT 'issue',    -- 'issue' | 'pr' (more-local-inference 06)
  had_pack         INTEGER,     -- 0 | 1: a context pack was posted before dispatch (08, D21)
  pack_run         TEXT,        -- that pack's run id
  precheck_verdict TEXT,        -- the precheck's verdict before dispatch, or NULL
  had_orientation  INTEGER,     -- 0 | 1: a repository orientation was written before dispatch (10)
  -- Copied off the lease at release, exactly as `workflow` is. NULL on a run released
  -- before the column existed, and on a run whose probe never saw a `tasks.json`.
  task_sources     TEXT         -- JSON object: a Task's source -> count, from the probe
);

-- Issue #22, the scorecard. Six tables the collector fills after a run is released
-- (`collector.py`), and nothing else writes. They are derived data: dropping them
-- loses nothing that the fabro run store and GitHub cannot rebuild, which the
-- collector does on its own (every `run_history` row without a summary is work).
--
-- `run_summary` is one row per summarized run, and its `status` is the collector's
-- bookkeeping: `ok`, `missing` (fabro answered 404, so the run was pruned; never
-- retried) or `error` (retried up to `attempts` times).
CREATE TABLE IF NOT EXISTS run_summary (
  run_id        TEXT PRIMARY KEY,
  status        TEXT    NOT NULL,
  attempts      INTEGER NOT NULL DEFAULT 1,
  summarized_at TEXT    NOT NULL,  -- ISO-8601 UTC
  terminal_node TEXT,              -- the last node the run started, other than exit
  path          TEXT,              -- JSON array of "from>to": the run's last edges
  refute        TEXT,              -- JSON array, in order, of {verdict, not_met, unverifiable_only,
                                       -- ci_credited, hygiene_cleared, hygiene_unsure, hygiene_tampering}.
                                       -- The last three are NULL on a pass from before #92's rulings
  events        INTEGER,
  error         TEXT,
  first_edit_ms TEXT,              -- JSON array: per coder attempt, ms to its first edit
  dispositions  TEXT,              -- JSON object: improve_gate disposition -> count
  task_validations TEXT,           -- JSON array: per `validate` visit {mode, reason_class, ok, ms}
  task_validation_unchecked INTEGER, -- summed task_validation_unchecked over validate visits
  task_validation_untested INTEGER, -- summed task_validation_untested over validate visits
  final_routes  TEXT,              -- JSON array: each open_pr_prep visit's final_route, in order
  -- ralph only (ADR 0029 C12). Zero/empty/NULL for a backlog run, and NULL for any
  -- run summarized before the trial: the scorecard reads NULL as "not measured".
  post_iterations INTEGER,
  loop_exhausted  INTEGER,
  task_sources    TEXT,            -- JSON object: a Task's source -> count
  -- The box pre-review (pre-review-and-calibration, Part B). `pre_review_arm` is
  -- `pre_review_prep`'s `on`/`off` (bit 2 of the issue number), `pre_review_verdict` is
  -- `pre_review_check`'s ending. NULL means the run was summarized before the stage
  -- existed, or never reached that node; never read it as "arm off" or "unchanged".
  pre_review_arm     TEXT,
  pre_review_verdict TEXT,
  -- The ralph-v2 trial's two measures (ralph-v2 11). `first_round` is the experiment's
  -- quality measure: the first completed `refute`, `standards` and `spec` of a `ralph` or
  -- `ralph-v2` run, from what each of them submitted, as {refute_not_met, refute_defects,
  -- refute_tampering, standards_errors, spec_errors}; a field is NULL when its stage never
  -- completed. `task_plans` is {types: {plan_type: count}, goals, edges} over the
  -- `task_plan_gate` visits that routed `go`. Both NULL on a run summarized before them,
  -- which the scorecard reads as "not measured", never as 0.
  first_round   TEXT,
  task_plans    TEXT,
  -- Plan criterion coverage (issue #74, shadow): the last ready plan_gate visit's
  -- plan_uncovered. NULL = no ready plan, or summarized before the gate published it;
  -- -1 = the criteria could not be measured. A measurement only; it routes nothing.
  plan_uncovered INTEGER,
  -- How many of those uncovered criteria a Refuter visit ruled not_met. NULL whenever
  -- plan_uncovered is NULL or -1.
  plan_uncovered_not_met INTEGER,
  -- The Refuter hold's escalation (refuter-escalation, C9): a JSON array, in order, of
  -- {outcome, cleared, upheld}, one entry per refute_escalate_gate visit that published an
  -- outcome (ralph and ralph-v2 only). NULL on a run summarized before the escalation
  -- existed; [] on a run that had none, which the scorecard reads the same way.
  refute_escalation TEXT
);

-- One row per Task review round of a `ralph-v2` run (ralph-v2 11, C5 step 9): the thirteen
-- keys `task_review_gate` publishes, plus what the round cost. `seq` is the round's position
-- in the run, 1-based, so a run's rounds stay in order however its Tasks interleave.
-- `refute_served` and `review_served` say whether each reviewer answered on the box, on the
-- fallback model or not at all (`missed`, E13); a reviewer that rejects the work is neither,
-- and never counts as a miss (E11). Written and replaced inside `save_run_summary`'s
-- transaction, and dropped with the run's other summary rows by `resummarize_window`.
CREATE TABLE IF NOT EXISTS run_task_reviews (
  run_id        TEXT    NOT NULL,
  seq           INTEGER NOT NULL,
  task          TEXT    NOT NULL,
  source        TEXT    NOT NULL,  -- the Task's source: plan, refute, review, final_fix, ci
  round         INTEGER NOT NULL,  -- the Task's review number, 1-4 (E10)
  verdict       TEXT    NOT NULL,  -- pass, missed, rework or blocked
  errors        INTEGER NOT NULL,  -- surviving error findings
  warnings      INTEGER NOT NULL,
  disputed      INTEGER NOT NULL,  -- findings the coder disputed (E12), answered this round
  withdrawn     INTEGER NOT NULL,  -- the disputed ones the reviewer did not uphold
  dropped       INTEGER NOT NULL,  -- findings the gate threw out: evidence or file that
                                    -- fails its rule, withdrawn, or an unchanged repeat
  refute_served TEXT    NOT NULL,  -- box, fallback or missed
  review_served TEXT    NOT NULL,
  edges         INTEGER NOT NULL,  -- the Task's edge cases, from its plan
  edges_covered INTEGER NOT NULL,
  tries         INTEGER NOT NULL,  -- both checks' tries: the fallback ladder (E13, A3)
  ms            INTEGER NOT NULL,  -- the four reviewer visits' wall time
  failover      INTEGER NOT NULL,  -- 0 | 1: a reviewer ran on a fallback model
  PRIMARY KEY (run_id, seq)
);

-- One row per node per run: every visit's totals. `box_ms` is the part of
-- `wall_ms` spent on the run's coder pool (`summary.CODER_MODEL_PREFIX`).
CREATE TABLE IF NOT EXISTS run_stage_stats (
  run_id   TEXT    NOT NULL,
  node_id  TEXT    NOT NULL,
  handler  TEXT    NOT NULL,
  visits   INTEGER NOT NULL,
  wall_ms  INTEGER NOT NULL,
  box_ms   INTEGER NOT NULL,
  timeouts INTEGER NOT NULL,
  failures TEXT    NOT NULL,       -- JSON object, failure category -> count
  input_tokens      INTEGER,       -- summed over visits; NULL = summarized before #25
  output_tokens     INTEGER,       -- output plus reasoning
  cache_read_tokens INTEGER,
  PRIMARY KEY (run_id, node_id)
);

CREATE TABLE IF NOT EXISTS run_failovers (
  run_id     TEXT    NOT NULL,
  node_id    TEXT    NOT NULL,
  from_model TEXT    NOT NULL,     -- "kimi/kimi-k3"
  to_model   TEXT    NOT NULL,     -- "zai/glm-5.3"
  error_kind TEXT    NOT NULL,     -- the provider error's llm_kind: "access_denied"
  count      INTEGER NOT NULL,
  PRIMARY KEY (run_id, node_id, from_model, to_model, error_kind)
);

-- One row per model per run: `GET /runs/{id}/usage`'s `by_model`, kept whole for the
-- Metrics tab's "Tokens by model" table (`usage.model_rows`). Filled by the collector
-- after the run is summarized; `run_summary.model_usage` says whether it has been read.
-- `output_tokens` includes reasoning. `cost_usd_micros` is NULL when fabro priced none of it.
CREATE TABLE IF NOT EXISTS run_model_usage (
  run_id             TEXT    NOT NULL,
  provider           TEXT    NOT NULL,  -- "zai", "box-a", "kimi"
  model_id           TEXT    NOT NULL,  -- "glm-5.3"
  stages             INTEGER NOT NULL,  -- usage-bearing stage visits on this model
  input_tokens       INTEGER NOT NULL,
  output_tokens      INTEGER NOT NULL,
  cache_read_tokens  INTEGER NOT NULL,
  cache_write_tokens INTEGER NOT NULL,
  cost_usd_micros    INTEGER,
  PRIMARY KEY (run_id, provider, model_id)
);

-- What became of each factory PR (`prfacts.py`). Refetched while `state` is
-- `open`; a merged or closed PR is final and is not fetched again.
CREATE TABLE IF NOT EXISTS pr_facts (
  repo             TEXT    NOT NULL,
  pr_number        INTEGER NOT NULL,
  fetched_at       TEXT    NOT NULL,  -- ISO-8601 UTC
  state            TEXT    NOT NULL,  -- "open" | "merged" | "closed"
  created_at       TEXT,
  merged_at        TEXT,
  closed_at        TEXT,
  labels           TEXT    NOT NULL,  -- JSON array of label names
  additions        INTEGER NOT NULL,
  deletions        INTEGER NOT NULL,
  commits          INTEGER NOT NULL,
  operator_commits INTEGER NOT NULL,
  report           TEXT,              -- the last merge-phase report's kind
  reason           TEXT,              -- its **Reason:** line, when it has one
  queue_approved   INTEGER NOT NULL,  -- 0 | 1: the merge phase queued it (ADR 0024)
  queue_handoff    INTEGER NOT NULL,  -- 0 | 1: the merge queue then handed it off
  -- Added for the retired PR doctor (more-local-inference 06). `head_sha` and
  -- `head_committed_at` are the PR head as GitHub reports it, `report_at` the report comment's
  -- `created_at`. `doctor_marker` has been unused since 2026-10-31 and is always NULL.
  head_sha         TEXT,
  head_committed_at TEXT,
  report_at        TEXT,
  report_items     INTEGER,        -- 0 | 1: the report lists a concrete leftover (decision 1)
  doctor_marker    TEXT,
  PRIMARY KEY (repo, pr_number)
);

-- The sharpening queue (issue-sharpening C7, C11, C12; ADR 0033): one row per attempt to
-- rewrite one issue's acceptance criteria. `body_hash` is the text the row was queued for and
-- `applied_hash` the text the run left behind, so the hold rule can tell an issue that was
-- already sharpened (either hash) from one that was not. `state` is `queued` or `running`
-- until a run's record arrives, then one of `applied`, `capped`, `churn`, `stale`,
-- `cannot_sharpen`, `not_needed`, `failed` or `superseded`. `attempts` counts dispatches and
-- `next_eligible_at` spaces the retries of a faulted run (D12). The partial unique index is the
-- database refusing a second non-terminal row for one issue.
CREATE TABLE IF NOT EXISTS sharpen (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  repo             TEXT    NOT NULL,
  issue_number     INTEGER NOT NULL,
  body_hash        TEXT    NOT NULL,
  state            TEXT    NOT NULL,
  attempts         INTEGER NOT NULL DEFAULT 0,
  next_eligible_at TEXT,           -- ISO-8601 UTC; NULL: eligible now
  run_id           TEXT,
  applied_hash     TEXT,
  recheck          TEXT,
  round            INTEGER,
  rule             TEXT,
  transformations  TEXT,
  created_at       TEXT    NOT NULL,
  finished_at      TEXT,
  box_minutes      REAL
);

CREATE UNIQUE INDEX IF NOT EXISTS sharpen_one_open
  ON sharpen (repo, issue_number) WHERE state IN ('queued', 'running');
"""

# The states a `sharpen` row ends in (C11). `queued` and `running` are the two live ones.
SHARPEN_TERMINAL_STATES = (
    "applied", "capped", "churn", "stale", "cannot_sharpen", "not_needed", "failed", "superseded",
)

# Columns added to `run_history` after the table already exists. `CREATE TABLE IF
# NOT EXISTS` will not add a column, and the table ships on the host's volume, so
# `_apply_migrations` ALTERs these in on open. Keeping the DDL here (rather than
# inline in the migration) means the fresh-table shape and the migrated shape
# cannot diverge.
RUN_HISTORY_COLUMNS = {
    # ADR 0029 O21. A row written before the trial is a `backlog` run by
    # construction, which is what the DEFAULT says.
    "workflow": "workflow TEXT NOT NULL DEFAULT 'backlog'",
    # more-local-inference 06. A row written before the doctor's review is an issue run by
    # construction, which is what the DEFAULT says.
    "target_kind": "target_kind TEXT NOT NULL DEFAULT 'issue'",
    "local_tokens": "local_tokens INTEGER",
    "hosted_tokens": "hosted_tokens INTEGER",
    "local_cost_usd_micros": "local_cost_usd_micros INTEGER",
    "hosted_cost_usd_micros": "hosted_cost_usd_micros INTEGER",
    # more-local-inference 08 (D21): what the background lane had posted on the issue when
    # the run was dispatched, so a run's credits can be compared with and without a pack,
    # and a precheck's verdict with how the run ended. Read from `background_jobs` when the
    # run is archived (`_background_at_dispatch`). NULL on a row written before, and on a PR
    # run; `had_pack` is 0 or 1 on every issue run since.
    "had_pack": "had_pack INTEGER",
    "pack_run": "pack_run TEXT",
    "precheck_verdict": "precheck_verdict TEXT",
    # more-local-inference 10: whether the repository had an orientation map when the run was
    # dispatched. Same shape as `had_pack`, and Phase 4 compares credits per `decompose` visit
    # with and without it. NULL on a row written before, and on a PR run.
    "had_orientation": "had_orientation INTEGER",
    # The probe's Task-source counts, copied off the lease at release. NULL on a row
    # written before it, which the scorecard reads as "not measured".
    "task_sources": "task_sources TEXT",
}

# The same, for the scorecard tables: the plan trial (#25) added per-stage tokens and
# the coder's time to first edit. A run summarized before them keeps NULLs, which the
# scorecard reads as "not measured", never as zero.
ADDED_COLUMNS = {
    "run_history": RUN_HISTORY_COLUMNS,
    # issue-sharpening 04: the text of the issue the cached row describes, and the text a
    # precheck job was queued for. NULL on a row written before them: the cache's is refilled by
    # the next poll, and a precheck job with none matches no hash.
    "issue_cache": {"body_hash": "body_hash TEXT"},
    # The lease carries the arm from dispatch to release, so `run_history` can copy
    # it there without asking fabro about a run it no longer has.
    "leases": {
        "workflow": "workflow TEXT NOT NULL DEFAULT 'backlog'",
        # The loop's box stages, read from the generated Stage manifest when its version
        # was registered (more-local-inference C7 step 6). Persisted, not cached, so the
        # lane can judge a lease that outlived a scheduler restart; NULL on a lease from
        # an older row, which the lane reads as "no box stages known".
        "box_stages": "box_stages TEXT",
        # The probe's Task-source counts as JSON. An older lease has none, which the
        # release records as NULL rather than as an empty Task list.
        "task_sources": "task_sources TEXT",
        # more-local-inference 06: 'issue' or 'pr'. An older lease is an issue lease.
        "target_kind": "target_kind TEXT NOT NULL DEFAULT 'issue'",
    },
    "run_stage_stats": {
        "input_tokens": "input_tokens INTEGER",
        "output_tokens": "output_tokens INTEGER",
        "cache_read_tokens": "cache_read_tokens INTEGER",
    },
    "pr_facts": {
        "head_sha": "head_sha TEXT",
        "head_committed_at": "head_committed_at TEXT",
        "report_at": "report_at TEXT",
        "report_items": "report_items INTEGER",
        "doctor_marker": "doctor_marker TEXT",
    },
    "background_jobs": {
        "target_hash": "target_hash TEXT",
        "review_run_id": "review_run_id TEXT",
        "review_dispatched_at": "review_dispatched_at TEXT",
        # NOT NULL with a DEFAULT is the one form ALTER TABLE accepts on a populated table.
        "review_failures": "review_failures INTEGER NOT NULL DEFAULT 0",
    },
    "run_summary": {
        "first_edit_ms": "first_edit_ms TEXT",
        "dispositions": "dispositions TEXT",
        # Task validation (ADR 0025). Kept as JSON so the whole visit list fits one row;
        # a run summarized before it keeps NULLs, read as "not measured".
        "task_validations": "task_validations TEXT",
        "task_validation_unchecked": "task_validation_unchecked INTEGER",
        "task_validation_untested": "task_validation_untested INTEGER",
        "final_routes": "final_routes TEXT",
        # Whether `run_model_usage` has been read for the run: NULL (not yet), `ok`,
        # `none` (fabro reported no model usage), `missing` (404) or `error` (retried).
        "model_usage": "model_usage TEXT",
        "model_usage_at": "model_usage_at TEXT",
        # ADR 0029 C12, the trial's ralph line. NULL on a run summarized before it.
        "post_iterations": "post_iterations INTEGER",
        "loop_exhausted": "loop_exhausted INTEGER",
        "task_sources": "task_sources TEXT",
        # The box pre-review's arm and verdict (pre-review-and-calibration, Part B). NULL on
        # a run summarized before the stage existed, or one that never reached the node.
        "pre_review_arm": "pre_review_arm TEXT",
        "pre_review_verdict": "pre_review_verdict TEXT",
        # The ralph-v2 trial's two measures (ralph-v2 11): the experiment's first-round
        # counts and the accepted Task plans. NULL on a run summarized before them.
        "first_round": "first_round TEXT",
        "task_plans": "task_plans TEXT",
        # Plan criterion coverage (issue #74, shadow). NULL on a run summarized before the
        # gate published it, or with no ready plan; -1 is "not measured by the gate".
        "plan_uncovered": "plan_uncovered INTEGER",
        "plan_uncovered_not_met": "plan_uncovered_not_met INTEGER",
        # The Refuter hold's escalation (refuter-escalation, C9): a JSON array of
        # {outcome, cleared, upheld} per refute_escalate_gate visit. NULL on a run
        # summarized before the escalation existed, which is every row older than it.
        "refute_escalation": "refute_escalation TEXT",
    },
}


# The columns `/history` may be sorted by. This is a WHITELIST, not documentation:
# SQLite cannot parameterise an ORDER BY column, so the name is interpolated into
# the statement and membership here is the only thing between a URL query string
# and arbitrary SQL. Adding a column to `run_history` does not add it here.
HISTORY_SORT_COLUMNS = frozenset({
    "finished_at",
    "repo",
    "coder_pool",
    "workflow",
    "kind",
    "merged",
    "requeue_attempt",
})

# Most-recently-finished first, and the page size the operator gets when they ask
# for nothing in particular.
DEFAULT_HISTORY_SORT = "finished_at"
DEFAULT_HISTORY_LIMIT = 200


@dataclass(frozen=True)
class HistoryFilter:
    """The optional `/api/history` filters (factory-mcp C1), already validated.

    Every value is bound as a SQL parameter, never interpolated. `since` and
    `until` are normalized to ISO-8601 UTC by the route, so comparing them
    against the stored `finished_at` (also ISO-8601 UTC) as strings is
    chronological. `cursor` is the `(finished_at, run_id)` key of the last row
    of the previous page; `history_rows` applies it in the sort's direction.
    The route rejects a cursor with any sort but `finished_at`, so the
    comparison here always matches the `ORDER BY ... run_id` tie-break.
    """

    since: str | None = None
    until: str | None = None
    repo: str | None = None
    workflow: str | None = None
    kind: str | None = None
    issue: int | None = None
    pr: int | None = None
    cursor: tuple[str, str] | None = None


@dataclass(frozen=True)
class RunOutcome:
    """What a released run turned out to be, for its `run_history` row.

    Every field after `kind` has a default, so the paths that know less -- a run
    fabro has lost, a release taken before the PR lookup exists -- construct one
    without inventing facts they do not have. `finished_at=None` means "use the
    release time", which is the only answer the lost-run path has.
    """

    kind: str                              # "succeeded" | "failed" | "dead" | "lost"
    reason: str | None = None
    category: str | None = None
    finished_at: datetime | None = None
    requeue_attempt: int = 0
    pr_lookup: str = "none"                # "found" | "none" | "failed"
    pr_number: int | None = None
    pr_url: str | None = None
    merged: bool | None = None
    # Usage at release, split local (LAN boxes) vs hosted. None = fabro had no
    # usage answer, rendered as "—" on the history page.
    local_tokens: int | None = None
    hosted_tokens: int | None = None
    local_cost_usd_micros: int | None = None
    hosted_cost_usd_micros: int | None = None


@dataclass(frozen=True)
class ScorecardRows:
    """The raw rows one scorecard window is computed from (`scorecard.compute`)."""

    history: list[sqlite3.Row]
    summaries: list[sqlite3.Row]
    stages: list[sqlite3.Row]
    failovers: list[sqlite3.Row]
    prs: list[sqlite3.Row]
    models: list[sqlite3.Row] = field(default_factory=list)  # run_model_usage
    # `sharpen` rows that ended in the window (issue-sharpening 06): the scorecard's *Sharpened*
    # row and the retro's `sharpen:<state>` classes read them. Empty before the first one.
    sharpen: list[sqlite3.Row] = field(default_factory=list)
    # `run_task_reviews`: one row per `ralph-v2` Task review round (ralph-v2 11). Empty before
    # the first v2 run, which is every window before the switch.
    task_reviews: list[sqlite3.Row] = field(default_factory=list)


@dataclass(frozen=True)
class RepoFetch:
    """What is known about one repo's last attempt at the inventory.

    Raw facts only. Whether a repo is *stale* or merely *pending* is presentation,
    and that decision lives in exactly one place: `queue.RepoStatus`.
    """

    repo: str
    etag: str | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None


class Store:
    """The scheduler's SQLite handle.

    One connection, shared. FastAPI runs sync endpoints in a worker thread while
    the poller runs in its own, so `check_same_thread=False` plus an explicit lock
    around **every** statement — reads included — is the honest arrangement: the
    invariant is "one statement at a time on this connection", and it is far
    cheaper to keep than to reason about which statements are safe to interleave.
    The contention is a handful of statements per minute.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        # The parent directory is deliberately not created. `/data` is built into
        # the image and seeded from it by the named volume; if it is missing, the
        # volume is not mounted and a clear "unable to open database file" is the
        # failure the operator needs, not a directory that quietly appears inside
        # the container's writable layer and is lost on the next recreate.
        self._conn = sqlite3.connect(
            self.path, check_same_thread=False, timeout=5.0
        )
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()

        # WAL: the poller writes while request threads read. Readers never block
        # the writer and vice versa.
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(SCHEMA)
        self._apply_migrations()
        self._conn.commit()

    def _apply_migrations(self) -> None:
        """Add columns introduced after their table first shipped (`ADDED_COLUMNS`).

        `CREATE TABLE IF NOT EXISTS` never alters an existing table, and the real
        database lives on the `scheduler-data` volume, so every added column has
        to be `ALTER TABLE ... ADD COLUMN`ed here. A missing column is the only
        case that runs, and `ADD COLUMN` is idempotent per column under the
        `table_info` guard. String interpolation is safe: the table names and keys
        come from the static `ADDED_COLUMNS`, never from a caller.
        """
        with self._lock:
            for table, columns in ADDED_COLUMNS.items():
                present = {
                    row["name"]
                    for row in self._conn.execute(f"PRAGMA table_info({table})")
                }
                for name, ddl in columns.items():
                    if name not in present:
                        self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


    # --- reads ------------------------------------------------------------------

    def override_ranks(self) -> dict[tuple[str, int], int]:
        """Every operator override, keyed by `(repo, issue_number)`.

        Read whole by `build_queue`, which needs the rank for each cached issue
        anyway — one SELECT beats one per item, and the table is a handful of rows.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT repo, issue_number, override_rank FROM overrides"
            ).fetchall()
        return {
            (row["repo"], row["issue_number"]): row["override_rank"] for row in rows
        }

    def get_override(self, repo: str, number: int) -> int | None:
        """This issue's override rank, or `None` if the operator never bumped it."""
        with self._lock:
            row = self._conn.execute(
                "SELECT override_rank FROM overrides "
                "WHERE repo = ? AND issue_number = ?",
                (repo, number),
            ).fetchone()
        return None if row is None else int(row["override_rank"])

    def drained_pools(self) -> set[str]:
        """The coder instances taken out of rotation, by name.

        Only the `drained = 1` rows: a row exists for a box that was drained and
        then undrained, and it must not read as drained. Unknown names are returned
        as they are stored — filtering against `config.coder_pools` is
        `LeaseStore.free_pools`'s job, which already only walks the configured set.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT coder_pool FROM pool_state WHERE drained = 1"
            ).fetchall()
        return {row["coder_pool"] for row in rows}

    def peak_override(self) -> bool:
        """Whether the operator has told dispatch to ignore the peak-hours block."""
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM scheduler_flags WHERE name = 'peak_override'"
            ).fetchone()
        return row is not None and bool(row["value"])

    def get_issue(self, repo: str, number: int) -> Issue | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT repo, number, title, labels, first_seen, body_hash "
                "FROM issue_cache WHERE repo = ? AND number = ?",
                (repo, number),
            ).fetchone()
        return None if row is None else _row_to_issue(row)

    def issues(self) -> list[Issue]:
        """Every cached queue item, across every repo.

        Includes repos that are no longer in `repos.toml` or are `enabled = false`
        — the caller decides which repos it will schedule for, and a disabled
        repo's rows are harmless. Nothing here filters.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT repo, number, title, labels, first_seen, body_hash FROM issue_cache "
                "ORDER BY repo, number"
            ).fetchall()
        return [_row_to_issue(row) for row in rows]

    def held_issues(self) -> list[Issue]:
        """Every cached issue carrying a `precheck-*` label, in repo then number order.

        The page's *Held* list (D20): these are in the cache because they are open and labelled
        `agent`, and they are out of the ranked queue because `queue.holding_labels` found one of
        these labels on them. One row per issue, whichever labels it has.
        """
        prefix = "precheck-"
        out: list[Issue] = []
        for issue in self.issues():
            if any(
                isinstance(name, str) and name.startswith(prefix) and len(name) > len(prefix)
                for name in issue.labels
            ):
                out.append(issue)
        return sorted(out, key=lambda issue: (issue.repo, issue.number))

    def label_counts(self) -> dict[tuple[str, str], sqlite3.Row]:
        """Every stored label count, keyed by `(repo, label)`."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT repo, label, count, etag, fetched_at FROM label_counts"
            ).fetchall()
        return {(row["repo"], row["label"]): row for row in rows}

    def set_label_count(
        self, repo: str, label: str, count: int, etag: str | None, at: datetime
    ) -> None:
        """Replace one repo's count for one label with a fresh read."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO label_counts (repo, label, count, etag, fetched_at) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT (repo, label) DO UPDATE SET "
                "count = excluded.count, etag = excluded.etag, "
                "fetched_at = excluded.fetched_at",
                (repo, label, count, etag, at.isoformat()),
            )

    def touch_label_count(self, repo: str, label: str, at: datetime) -> None:
        """A `304`: the stored count is still current as of `at`."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE label_counts SET fetched_at = ? WHERE repo = ? AND label = ?",
                (at.isoformat(), repo, label),
            )

    def issue_counts(self) -> dict[str, int]:
        """Cached queue-item count per repo, for repos that have any rows.

        A repo absent from the result has none — the page renders that as `0`,
        which is the same thing.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT repo, COUNT(*) AS n FROM issue_cache GROUP BY repo"
            ).fetchall()
        return {row["repo"]: row["n"] for row in rows}

    def lease_rows(self) -> list[sqlite3.Row]:
        """Every active lease, one row per coder instance, ordered by pool.

        Plain columns rather than a `Lease`: that dataclass lives in `lease.py`,
        which imports this module, and a persistence layer that returned a domain
        type would have to import it back. `LeaseStore` is where the mapping
        belongs.
        """
        with self._lock:
            return self._conn.execute(
                "SELECT coder_pool, repo, issue_number, run_id, dispatched_at, "
                "queued_since, workflow, box_stages, target_kind, task_sources "
                "FROM leases ORDER BY coder_pool"
            ).fetchall()

    def history_rows(
        self,
        *,
        sort: str = DEFAULT_HISTORY_SORT,
        descending: bool = True,
        limit: int | None = DEFAULT_HISTORY_LIMIT,
        filters: HistoryFilter | None = None,
    ) -> list[sqlite3.Row]:
        """Released runs, newest first by default.

        `sort` is interpolated, not parameterised -- SQLite has no placeholder for an
        ORDER BY column -- so it is checked against `HISTORY_SORT_COLUMNS` first. An
        unknown column falls back to the default rather than raising: this is reached
        from a URL query string, and a typo should show the operator the ordinary page
        rather than a 500.

        `filters` is factory-mcp's C1: a typed object of already-validated values,
        combined with AND, every one a bound parameter. The cursor clause follows
        the sort's direction so "the rows after this key" means the next page in
        either direction.

        `limit=None` means every row, which is what `?limit=all` asks for.

        The WHERE, ORDER BY and LIMIT are one statement on purpose. Filtering or
        sorting a fetched page in Python would answer a different question -- "the
        longest of the most recent 200" rather than "the longest" -- and it would
        look right.

        `run_id` is the tiebreaker on every sort so the order is total and a page does
        not reshuffle between two requests that sort on equal values.
        """
        column = sort if sort in HISTORY_SORT_COLUMNS else DEFAULT_HISTORY_SORT
        direction = "DESC" if descending else "ASC"
        statement = "SELECT * FROM run_history"
        clauses: list[str] = []
        params: list[object] = []
        if filters is not None:
            if filters.since is not None:
                clauses.append("finished_at >= ?")
                params.append(filters.since)
            if filters.until is not None:
                clauses.append("finished_at < ?")
                params.append(filters.until)
            if filters.repo is not None:
                clauses.append("repo = ?")
                params.append(filters.repo)
            if filters.workflow is not None:
                clauses.append("workflow = ?")
                params.append(filters.workflow)
            if filters.kind is not None:
                clauses.append("kind = ?")
                params.append(filters.kind)
            if filters.issue is not None:
                clauses.append("issue_number = ?")
                params.append(filters.issue)
            if filters.pr is not None:
                clauses.append("pr_number = ?")
                params.append(filters.pr)
            if filters.cursor is not None:
                op = "<" if descending else ">"
                clauses.append(
                    f"(finished_at {op} ? OR (finished_at = ? AND run_id {op} ?))"
                )
                params.extend((filters.cursor[0], filters.cursor[0], filters.cursor[1]))
        if clauses:
            statement += " WHERE " + " AND ".join(clauses)
        statement += f" ORDER BY {column} {direction}, run_id {direction}"
        if limit is not None:
            statement += " LIMIT ?"
            params.append(limit)
        with self._lock:
            return self._conn.execute(statement, tuple(params)).fetchall()

    def run_detail(
        self, run_id: str
    ) -> tuple[sqlite3.Row, sqlite3.Row | None, list[sqlite3.Row]] | None:
        """One released run's three rows (factory-mcp C2): history, summary, reviews.

        `None` when the run has no `run_history` row; the summary is `None` when the
        collector has not reached the run. All three reads are one connection under
        one lock, so the payload cannot mix a history row with a summary a
        re-summarize replaced between two selects.
        """
        with self._lock:
            history = self._conn.execute(
                "SELECT * FROM run_history WHERE run_id = ?", (run_id,)
            ).fetchone()
            if history is None:
                return None
            summary = self._conn.execute(
                "SELECT * FROM run_summary WHERE run_id = ?", (run_id,)
            ).fetchone()
            reviews = self._conn.execute(
                "SELECT * FROM run_task_reviews WHERE run_id = ? ORDER BY seq", (run_id,)
            ).fetchall()
        return history, summary, reviews

    def last_pool_for_repo(self, repo: str) -> str | None:
        """The coder instance this repo most recently ran on, if it ever has.

        Read from `repo_affinity`, not from `leases`, so the answer survives the
        lease being released — which is exactly the moment affinity is useful.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT coder_pool FROM repo_affinity WHERE repo = ?", (repo,)
            ).fetchone()
        return None if row is None else row["coder_pool"]

    def fetch_state(self, repo: str) -> RepoFetch | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT etag, last_attempt_at, last_success_at, last_error "
                "FROM repo_etag WHERE repo = ?",
                (repo,),
            ).fetchone()
        if row is None:
            return None
        return RepoFetch(
            repo=repo,
            etag=row["etag"],
            last_attempt_at=_parse_or_none(row["last_attempt_at"]),
            last_success_at=_parse_or_none(row["last_success_at"]),
            last_error=row["last_error"],
        )

    # --- writes -----------------------------------------------------------------

    def bump_override(
        self, repo: str, number: int, *, created_at: datetime | None = None
    ) -> int:
        """Mark one issue to be dispatched next, and return the rank it got.

        `MIN(override_rank) - 1` (`-1` when the table is empty), so the most recent
        bump is the smallest number and sorts first — `rank()` orders this tier
        ascending. The read and the write are one transaction under one lock: two
        operators clicking at the same instant must not both be handed `-1` for
        different issues, and the rank is what the response reports.
        """
        stamp = _stamp(created_at)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT MIN(override_rank) AS lowest FROM overrides"
            ).fetchone()
            lowest = None if row is None else row["lowest"]
            rank = -1 if lowest is None else int(lowest) - 1
            self._upsert_override(repo, number, rank, stamp)
        return rank

    def set_override(
        self,
        repo: str,
        number: int,
        override_rank: int,
        *,
        created_at: datetime | None = None,
    ) -> None:
        """Write one override rank verbatim. Upserts, so a re-set replaces it.

        The explicit-rank half of `bump_override`, kept separate because the two
        have different callers: this one is what a test (or a future "set the
        order" control) needs, and that one is what the UI's bump button needs.
        """
        with self._lock, self._conn:
            self._upsert_override(repo, number, override_rank, _stamp(created_at))

    def set_queue_order(self, ordered: Sequence[tuple[str, int]]) -> None:
        """Persist an explicit queue order for the given items, in one transaction.

        `ordered` is `(repo, number)` in the order they should appear; each gets
        `override_rank` equal to its index (0, 1, 2, …, so the front sorts first,
        the same ascending rule every override tier already uses). `rank()` puts
        everything with a rank before everything without one, so this is how an
        operator takes manual control of the queue's front: the items listed here
        become the ranked prefix in exactly this order, and anything not listed
        (a freshly arrived issue) stays unranked and sorts after them by the
        computed tiers.

        One write under one lock so a drag and a dispatch-facing clear cannot
        interleave and leave a half-applied order.
        """
        stamp = _stamp(datetime.now(UTC))
        with self._lock, self._conn:
            for rank, (repo, number) in enumerate(ordered):
                self._upsert_override(repo, number, rank, stamp)

    def avg_run_duration(self, repo: str) -> timedelta | None:
        """Mean wall duration of released runs for one repo, or `None` with none.

        Feeds the queue page's time-left estimate (feature: ETA). An average over
        the repo's own history is more predictive than a global one — waste-tool
        and womens-fantasy-sports do not run in the same time. Returns `None`,
        not an error, when the repo has no released runs yet, so the caller can
        fall back to its next-best estimate (see `queue_page`).
        """
        with self._lock:
            # Issue runs only: the estimate is for an issue waiting in the queue.
            rows = self._conn.execute(
                "SELECT finished_at, dispatched_at FROM run_history "
                "WHERE repo = ? AND finished_at IS NOT NULL AND dispatched_at IS NOT NULL "
                "AND target_kind = 'issue'",
                (repo,),
            ).fetchall()
        total = timedelta(0)
        count = 0
        for row in rows:
            try:
                started = datetime.fromisoformat(row["dispatched_at"])
                ended = datetime.fromisoformat(row["finished_at"])
            except (TypeError, ValueError):
                continue
            total += ended - started
            count += 1
        return total / count if count else None


    def ralph_stage_rows(self, limit: int = 150) -> list[sqlite3.Row]:
        """Stage wall time per node of the newest ralph runs that reached a PR.

        One row per `(run, node)`, newest run first: what the queue page's time-left
        estimate compares a live run with (`progress.past_runs`). Only runs that
        succeeded with a PR count -- one that stopped early says nothing about how long
        a whole run takes -- and only ones the collector summarized.
        """
        with self._lock:
            return self._conn.execute(
                "WITH recent AS ("
                "  SELECT h.run_id, h.repo, h.workflow, h.finished_at,"
                "         COALESCE(s.task_sources, h.task_sources) AS task_sources"
                "  FROM run_history h JOIN run_summary s ON s.run_id = h.run_id"
                "  WHERE h.workflow IN ('ralph', 'ralph-v2') AND h.kind = 'succeeded'"
                "    AND h.pr_lookup = 'found' AND s.status = 'ok'"
                "  ORDER BY h.finished_at DESC LIMIT ?"
                ") "
                "SELECT r.run_id, r.repo, r.workflow, r.task_sources, st.node_id, st.wall_ms "
                "FROM recent r JOIN run_stage_stats st ON st.run_id = r.run_id "
                "ORDER BY r.finished_at DESC, r.run_id, st.node_id",
                (limit,),
            ).fetchall()

    def clear_override_on_dispatch(self, repo: str, number: int) -> bool:
        """Drop an issue's override, returning whether one was there.

        Called when the item is dispatched, because the mark means "next" and the
        item is no longer waiting for it. Returning the boolean is what lets the
        dispatch loop log the clear only when there was something to clear.
        """
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM overrides WHERE repo = ? AND issue_number = ?",
                (repo, number),
            )
        return cursor.rowcount > 0

    def requeue_count(self, repo: str, number: int) -> int:
        """How many times this issue has been requeued. `0` when never."""
        with self._lock:
            row = self._conn.execute(
                "SELECT count FROM requeue_counts WHERE repo = ? AND issue_number = ?",
                (repo, number),
            ).fetchone()
        return 0 if row is None else int(row["count"])

    def bump_requeue_count(
        self, repo: str, number: int, *, at: datetime | None = None
    ) -> int:
        """Record one more requeue for this issue, returning the new total.

        Read and write in one statement under one lock, so two paths requeueing
        the same issue cannot both read the same number and write it back.
        """
        stamp = _stamp(at)
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO requeue_counts (repo, issue_number, count, last_at) "
                "VALUES (?, ?, 1, ?) "
                "ON CONFLICT(repo, issue_number) DO UPDATE SET "
                "  count = requeue_counts.count + 1, "
                "  last_at = excluded.last_at",
                (repo, number, stamp),
            )
            row = self._conn.execute(
                "SELECT count FROM requeue_counts WHERE repo = ? AND issue_number = ?",
                (repo, number),
            ).fetchone()
        return int(row["count"])

    def clear_requeue_count(self, repo: str, number: int) -> None:
        """Forget this issue's requeue history.

        Called on an ending that is not a requeue — the issue left the queue on its
        own terms, so the next time it appears it starts with a clean budget.
        """
        with self._lock, self._conn:
            self._conn.execute(
                "DELETE FROM requeue_counts WHERE repo = ? AND issue_number = ?",
                (repo, number),
            )

    def set_drained(self, coder_pool: str, drained: bool) -> None:
        """Put a coder instance in or out of rotation for *new* dispatch.

        The current lease is untouched and runs to completion — that is the whole
        difference between **Drain** and cancel (CONTEXT.md; decision 15). The row
        is written for the undrained case too, rather than deleted: the flag is the
        record, and an absent row and `drained = 0` are read the same way.
        """
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO pool_state (coder_pool, drained) VALUES (?, ?) "
                "ON CONFLICT(coder_pool) DO UPDATE SET drained = excluded.drained",
                (coder_pool, 1 if drained else 0),
            )

    def set_peak_override(self, override: bool) -> None:
        """Turn the peak-hours override on or off. Read fresh on every dispatch tick."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO scheduler_flags (name, value) VALUES ('peak_override', ?) "
                "ON CONFLICT(name) DO UPDATE SET value = excluded.value",
                (1 if override else 0,),
            )

    def upsert_issue(self, issue: Issue) -> None:
        """Insert one item, or update it without disturbing `first_seen`."""
        with self._lock, self._conn:
            self._upsert_issue(issue)

    def sync_repo(
        self,
        repo: str,
        issues: Sequence[Issue],
        etag: str | None,
        fetched_at: datetime,
    ) -> None:
        """Replace one repo's cache with a `200` response's contents.

        The upsert runs **before** the delete, so an issue present in both the old
        and the new response keeps its original `first_seen` — it is updated in
        place rather than deleted and re-inserted. Only issues that are genuinely
        gone from the collection (closed, relabelled out of `agent`, converted to
        a PR) lose their row.
        """
        with self._lock, self._conn:
            for issue in issues:
                self._upsert_issue(issue)

            numbers = [issue.number for issue in issues]
            if numbers:
                placeholders = ",".join("?" * len(numbers))
                self._conn.execute(
                    f"DELETE FROM issue_cache WHERE repo = ? "
                    f"AND number NOT IN ({placeholders})",
                    (repo, *numbers),
                )
            else:
                self._conn.execute("DELETE FROM issue_cache WHERE repo = ?", (repo,))

            # A 200 carries the ETag for the next conditional request.
            self._conn.execute(
                "INSERT INTO repo_etag "
                "(repo, etag, last_attempt_at, last_success_at, last_error) "
                "VALUES (?, ?, ?, ?, NULL) "
                "ON CONFLICT(repo) DO UPDATE SET "
                "  etag = excluded.etag, "
                "  last_attempt_at = excluded.last_attempt_at, "
                "  last_success_at = excluded.last_success_at, "
                "  last_error = NULL",
                (repo, etag, fetched_at.isoformat(), fetched_at.isoformat()),
            )

    def note_not_modified(self, repo: str, etag: str | None, checked_at: datetime) -> None:
        """Record a `304`.

        A `304` is a success: it proves the cached contents are still current, so
        the attempt time, the success time and the clearing of any previous error
        are all the same as for a `200`. The issue rows and their `first_seen` are
        left exactly as they are.
        """
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO repo_etag "
                "(repo, etag, last_attempt_at, last_success_at, last_error) "
                "VALUES (?, ?, ?, ?, NULL) "
                "ON CONFLICT(repo) DO UPDATE SET "
                "  etag = COALESCE(excluded.etag, repo_etag.etag), "
                "  last_attempt_at = excluded.last_attempt_at, "
                "  last_success_at = excluded.last_success_at, "
                "  last_error = NULL",
                (repo, etag, checked_at.isoformat(), checked_at.isoformat()),
            )

    def note_failure(self, repo: str, attempted_at: datetime, error: str) -> None:
        """Record a failed attempt, keeping every cached item and the ETag.

        The ETag is kept on purpose: the next attempt should be conditional again,
        and a failed request is not evidence that the cached copy is wrong.
        """
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO repo_etag "
                "(repo, etag, last_attempt_at, last_success_at, last_error) "
                "VALUES (?, NULL, ?, NULL, ?) "
                "ON CONFLICT(repo) DO UPDATE SET "
                "  last_attempt_at = excluded.last_attempt_at, "
                "  last_error = excluded.last_error",
                (repo, attempted_at.isoformat(), error),
            )

    def save_lease_task_sources(self, run_id: str, sources: str) -> int:
        """Store the probe's Task-source counts on the live lease. Rows changed.

        An UPDATE only, never an insert: a lease that is already gone has had its
        `run_history` row written without these counts, and re-inserting a lease to
        catch the value would hand a box to nobody. The caller re-reads on the next
        beat, so the row simply keeps the earlier value.
        """
        with self._lock, self._conn:
            return self._conn.execute(
                "UPDATE leases SET task_sources = ? WHERE run_id = ?",
                (sources, run_id),
            ).rowcount

    def release_lease(self, run_id: str) -> sqlite3.Row | None:
        """Drop the lease for `run_id`, returning the row it held (or `None`).

        The single delete, and the reason it reads before it deletes: draft 09's
        requeue needs the `queued_since` (and the repo/issue) off the row *after*
        the decision to release has been made, and the only safe way to hand them
        out is to read and delete in the same transaction so a concurrent
        dispatch cannot re-take the box in between. Returns `None` when `run_id`
        is not leased at all, which a recovery pass treats as already-released.
        """
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT coder_pool, repo, issue_number, run_id, dispatched_at, "
                "queued_since, workflow, box_stages, target_kind, task_sources FROM leases WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute("DELETE FROM leases WHERE run_id = ?", (run_id,))
            return row

    def archive_and_release_lease(
        self, run_id: str, outcome: RunOutcome, *, at: datetime | None = None
    ) -> sqlite3.Row | None:
        """Record the run in `run_history` and drop its lease, in one transaction.

        The archiving counterpart to `release_lease`, and the only way a release
        should be taken once a run's ending is known. Returns the lease row exactly
        as `release_lease` does -- the requeue rule reads `queued_since` off it --
        or `None` when `run_id` is not leased, in which case nothing is written.

        One transaction is the whole point. The row and the lease are the same fact
        seen from two sides, and a crash between a delete and a separate insert
        would lose both.

        `at` is the release time, defaulting to now. It is what `finished_at`
        becomes when the outcome does not carry one, which is every path that has no
        run projection to read `timestamps.completed_at` from.
        """
        released = _stamp(at)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT coder_pool, repo, issue_number, run_id, dispatched_at, "
                "queued_since, workflow, box_stages, target_kind, task_sources FROM leases WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                return None
            background = (
                self._background_at_dispatch(
                    row["repo"], str(row["issue_number"]), row["dispatched_at"]
                )
                if row["target_kind"] == "issue"
                else (None, None, None, None)
            )
            self._conn.execute(
                "INSERT INTO run_history ("
                "  run_id, coder_pool, repo, issue_number, dispatched_at, finished_at,"
                "  kind, reason, category, requeue_attempt, pr_lookup, pr_number,"
                "  pr_url, merged, local_tokens, hosted_tokens,"
                "  local_cost_usd_micros, hosted_cost_usd_micros, workflow, target_kind,"
                "  had_pack, pack_run, precheck_verdict, had_orientation, task_sources"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(run_id) DO NOTHING",
                (
                    row["run_id"],
                    row["coder_pool"],
                    row["repo"],
                    row["issue_number"],
                    row["dispatched_at"],
                    (
                        released
                        if outcome.finished_at is None
                        else outcome.finished_at.isoformat()
                    ),
                    outcome.kind,
                    outcome.reason,
                    outcome.category,
                    outcome.requeue_attempt,
                    outcome.pr_lookup,
                    outcome.pr_number,
                    outcome.pr_url,
                    outcome.merged,
                    outcome.local_tokens,
                    outcome.hosted_tokens,
                    outcome.local_cost_usd_micros,
                    outcome.hosted_cost_usd_micros,
                    row["workflow"],
                    row["target_kind"],
                    *background,
                    row["task_sources"],
                ),
            )
            self._conn.execute("DELETE FROM leases WHERE run_id = ?", (run_id,))
            return row

    def _background_at_dispatch(
        self, repo: str, target: str, dispatched_at: str
    ) -> tuple[int, str | None, str | None, int]:
        """`(had_pack, pack_run, precheck_verdict, had_orientation)` for an issue run, as of its
        dispatch.

        The newest `done` job of each kind that finished before the run was dispatched, read
        from the outcomes the lane records (`pack.outcome_for`, `precheck.outcome_for`). The
        kinds and prefixes are spelled out here because those modules import this one. Called
        inside `archive_and_release_lease`'s transaction, with the lock held.
        """
        found: dict[str, str | None] = {}
        for kind, prefix in (("context-pack", "pack run="), ("issue-precheck", "verdict=")):
            hit = self._conn.execute(
                "SELECT outcome FROM background_jobs WHERE kind = ? AND repo = ? AND target = ? "
                "AND state = 'done' AND outcome LIKE ? AND last_finished_at <= ? "
                "ORDER BY last_finished_at DESC, job_id DESC LIMIT 1",
                (kind, repo, target, prefix + "%", dispatched_at),
            ).fetchone()
            # A precheck outcome is `verdict=<v> body=<hash>` since issue-sharpening 04: the
            # verdict is the first word.
            found[kind] = (
                None if hit is None
                else str(hit["outcome"])[len(prefix):].split(" body=")[0]
            )
        pack_run = found["context-pack"]
        # The orientation is about the repository, not the issue: its job's target is empty, so
        # it is matched by repository and kind alone. `had_orientation` is 0 or 1 on every issue
        # run since, exactly as `had_pack` is.
        orientation = self._conn.execute(
            "SELECT 1 FROM background_jobs WHERE kind = 'repo-orientation' AND repo = ?"
            " AND state = 'done' AND last_finished_at <= ? LIMIT 1",
            (repo, dispatched_at),
        ).fetchone()
        return (
            0 if pack_run is None else 1,
            pack_run,
            found["issue-precheck"],
            0 if orientation is None else 1,
        )

    def forget_issue(self, repo: str, number: int) -> bool:
        """Drop one cached queue item. Returns whether a row was there to drop.

        The counterpart to `requeue`, and it exists for the release that does
        **not** requeue. Dispatch removes `agent` from the issue, so from that
        moment the cached row is stale by construction — but only the 60-second
        inventory poll notices, and the dispatch loop ticks every 5 seconds. While
        the lease is held that gap is harmless (`choose_next`'s running-keys guard
        excludes the leased repo#issue from its saturation pass), and at the
        instant the lease is released it
        is exactly wrong: a run that ended agent-shaped would be dispatched again
        off a row describing a queue membership GitHub no longer has. So the row
        goes when the box does.

        Deliberately **not** used on the requeue path, and the difference is
        `first_seen`. This drops the wait along with the row, so an issue that is
        somehow still `agent`-labelled comes back on the next poll as a brand-new
        sighting. That is right here — every non-requeued ending (`mark_stuck`,
        `close_noop`, a merged PR, a cancel) leaves the issue out of the `agent`
        collection, so there is nothing to come back — and it is precisely wrong
        for a requeue, which is why `requeue` restores the row itself from
        `lease.queued_since` instead.
        """
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM issue_cache WHERE repo = ? AND number = ?",
                (repo, number),
            )
        return cursor.rowcount > 0

    def requeue(
        self,
        repo: str,
        number: int,
        *,
        first_seen: datetime | None = None,
    ) -> None:
        """Put an item back in the queue without resetting its wait.

        Draft 09: a requeued item must keep its original `first_seen` or its
        starvation ceiling restsarts, which makes decision 5's "nothing waits
        longer than `T`" quietly false for everything that ever failed. The
        caller hands it the lease's `queued_since`; when that is `None` (an
        orphan adopted with no lease to read it from) and the row does not
        already exist, the wait falls back to now.

        Idempotent: if the row is already in the cache (a manual-path lease
        never evicted it, so its `first_seen` is still there and authoritative)
        nothing is written at all. The re-inserted title/labels are a placeholder
        until the next inventory poll repopulates them from GitHub; what dispatch
        needs is `(repo, number)` and the wait.
        """
        existing = self.get_issue(repo, number)
        if existing is not None:
            return
        stamp = (
            first_seen.isoformat()
            if first_seen is not None
            else datetime.now(UTC).isoformat()
        )
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO issue_cache "
                "(repo, number, title, labels, first_seen, last_seen) "
                "VALUES (?, ?, '', ?, ?, ?)",
                (repo, number, json.dumps(["agent"]), stamp, stamp),
            )

    def acquire_lease(
        self,
        *,
        coder_pool: str,
        repo: str,
        issue_number: int,
        run_id: str,
        dispatched_at: datetime,
        queued_since: datetime | None = None,
        workflow: str = "backlog",
        box_stages: Mapping[str, str] | None = None,
        target_kind: str = "issue",
    ) -> bool:
        """Take one coder instance, or report that someone else holds it.

        Returns `False` when `coder_pool` is already leased and `True` when this
        call took it. `ON CONFLICT(coder_pool) DO NOTHING` is the whole mechanism:
        the conflict is resolved inside SQLite, in the same statement that would
        insert, so there is no read-then-write window for a second caller to slip
        through. A conflicting `run_id` still raises — that is a bug in the
        caller, not a race, and silently ignoring it would hide it.

        The affinity row is written in the same transaction and only on success,
        so "this repo last ran on this box" is never recorded for a lease that was
        refused.
        """
        stamp = dispatched_at.isoformat()
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "INSERT INTO leases "
                "(coder_pool, repo, issue_number, run_id, dispatched_at, queued_since, "
                " workflow, box_stages, target_kind) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(coder_pool) DO NOTHING",
                (
                    coder_pool,
                    repo,
                    issue_number,
                    run_id,
                    stamp,
                    None if queued_since is None else queued_since.isoformat(),
                    workflow,
                    None
                    if not box_stages
                    else json.dumps(dict(box_stages), sort_keys=True),
                    target_kind,
                ),
            )
            if cursor.rowcount == 0:
                return False
            self._conn.execute(
                "INSERT INTO repo_affinity (repo, coder_pool, recorded_at) "
                "VALUES (?, ?, ?) "
                "ON CONFLICT(repo) DO UPDATE SET "
                "  coder_pool = excluded.coder_pool, "
                "  recorded_at = excluded.recorded_at",
                (repo, coder_pool, stamp),
            )
            return True

    # --- the background lane (C7) -----------------------------------------------

    def enqueue_background_job(
        self,
        *,
        kind: str,
        repo: str,
        target: str,
        inputs: Mapping[str, object],
        priority: int,
        typical_box_minutes: int,
        now: datetime,
        target_hash: str | None = None,
    ) -> int | None:
        """Insert one job, unless an identical one is already `queued` or `running`.

        `target_hash` is the text of the issue a precheck was queued for (D13): the producer
        asks `background_job_exists_for_hash` before it queues one.

        Idempotent on `(kind, repo, target)` in those two states, which is what lets a
        producer run on every tick: a job whose marker is still fresh is simply not
        enqueued again. Returns the new `job_id`, or `None` when one was already there.
        A `done` or `failed` row does not block a new job: the producers decide whether a
        rerun is warranted, and the marker comment is their record of it (C6).
        """
        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT job_id FROM background_jobs "
                "WHERE kind = ? AND repo = ? AND target = ? AND state IN ('queued','running')",
                (kind, repo, target),
            ).fetchone()
            if existing is not None:
                return None
            cursor = self._conn.execute(
                "INSERT INTO background_jobs "
                "(kind, repo, target, inputs_json, priority, typical_box_minutes, "
                " created_at, state, target_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
                (
                    kind,
                    repo,
                    target,
                    json.dumps(dict(inputs), sort_keys=True),
                    priority,
                    typical_box_minutes,
                    now.isoformat(),
                    target_hash,
                ),
            )
            return int(cursor.lastrowid or 0)

    def background_jobs(self, *, limit: int = 200) -> list[sqlite3.Row]:
        """Every job, newest first: what the page and `/api/background` list."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM background_jobs ORDER BY job_id DESC LIMIT ?", (limit,)
            ).fetchall()

    def queued_background_jobs(self) -> list[sqlite3.Row]:
        """Every `queued` job in the order the lane may pick from: priority, then age."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM background_jobs WHERE state = 'queued' "
                "ORDER BY priority, created_at, job_id"
            ).fetchall()

    def running_background_jobs(self) -> list[sqlite3.Row]:
        """Every `running` job, oldest start first."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM background_jobs WHERE state = 'running' "
                "ORDER BY last_started_at, job_id"
            ).fetchall()

    def finished_background_jobs(self, *, limit: int = 10) -> list[sqlite3.Row]:
        """The most recently finished jobs, in any end state, newest finish first."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM background_jobs WHERE state NOT IN ('queued', 'running') "
                "ORDER BY last_finished_at DESC, job_id DESC LIMIT ?",
                (limit,),
            ).fetchall()

    def runs_to_calibrate(self, *, since: str, limit: int) -> list[sqlite3.Row]:
        """Finished issue runs worth re-checking with the precheck, newest first.

        One row per **issue**: its first finished run, because a later run of the same issue
        saw a changed issue and measuring it would answer a different question. A run counts
        when it is an issue run, its summary is `ok`, and it has a `terminal_node` that is an
        ending rather than a launch failure, a cancel or a lost run — so the calibration is
        only ever compared with runs that did something. `since` is an ISO date compared as a
        string prefix against `dispatched_at` (both UTC, both ISO-8601), so `2026-09-25`
        includes everything from that day on.

        A run that already has a calibration job, in any state, is left out here rather than
        by the caller: with the dedupe after the `LIMIT`, the newest `limit` runs came back on
        every tick once they had jobs, and the producer stalled after its first batch (review
        F2). The test is on the first run, after `rn = 1`, so an issue whose first run was
        calibrated never offers its second.

        The kind and the excluded nodes are spelled out here rather than imported from
        `calibration`, which imports this module.
        """
        with self._lock:
            rows = self._conn.execute(
                "WITH firsts AS ("
                "  SELECT h.run_id, h.repo, h.issue_number, h.dispatched_at, s.terminal_node,"
                "         ROW_NUMBER() OVER (PARTITION BY h.repo, h.issue_number"
                "                            ORDER BY h.dispatched_at, h.run_id) AS rn"
                "  FROM run_history h JOIN run_summary s ON s.run_id = h.run_id"
                "  WHERE h.target_kind = 'issue' AND h.dispatched_at >= ?"
                "    AND s.status = 'ok' AND s.terminal_node IS NOT NULL"
                "    AND s.terminal_node NOT IN ('launch_failed', 'cancelled', 'lost')"
                ") SELECT run_id, repo, issue_number, dispatched_at, terminal_node FROM firsts"
                " WHERE rn = 1 AND NOT EXISTS (SELECT 1 FROM background_jobs j"
                "   WHERE j.kind = 'precheck-calibration' AND j.repo = firsts.repo"
                "     AND j.target = firsts.run_id)"
                " ORDER BY dispatched_at DESC, run_id DESC LIMIT ?",
                (since, limit),
            ).fetchall()
        return rows

    def calibration_rows(self) -> list[sqlite3.Row]:
        """One row per `precheck-calibration` job, joined to the run it calibrated.

        Everything the verdict-against-outcome report needs: the job's outcome (which carries
        the verdict), how the calibrated run ended (`terminal_node`), whether it merged, and
        the PR's reason when it opened one without merging. Plus `run_summary.refute`, the
        Refuter's per-pass verdicts, which the `unverifiable` line compares with.

        The shaping is `calibration.report`'s; the kind is spelled out here because that module
        imports this one.
        """
        with self._lock:
            return self._conn.execute(
                "SELECT j.job_id, j.repo, j.target AS run_id, j.state, j.outcome,"
                "       j.last_finished_at, h.issue_number, h.merged, h.pr_number,"
                "       s.terminal_node, f.reason AS pr_reason, s.refute"
                "  FROM background_jobs j"
                "  LEFT JOIN run_history h ON h.run_id = j.target"
                "  LEFT JOIN run_summary s ON s.run_id = j.target"
                "  LEFT JOIN pr_facts f ON f.repo = h.repo AND f.pr_number = h.pr_number"
                " WHERE j.kind = 'precheck-calibration'"
                " ORDER BY j.job_id DESC",
            ).fetchall()

    def background_job(self, job_id: int) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM background_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()

    def start_background_job(
        self, job_id: int, *, run_id: str, box: str, now: datetime
    ) -> bool:
        """Mark one job `running` on `box` with `run_id`. False if it was not queued."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE background_jobs SET state = 'running', run_id = ?, box = ?, "
                "last_started_at = ? WHERE job_id = ? AND state = 'queued'",
                (run_id, box, now.isoformat(), job_id),
            )
            return cursor.rowcount == 1

    def finish_background_job(
        self, job_id: int, *, state: str, outcome: str | None, now: datetime
    ) -> None:
        """Record a terminal state: `done`, `failed` or `skipped`.

        `box` is **kept**: `last_started_at` to `last_finished_at` is the job's box time, and
        without the box on the row that time belongs to no box, which is exactly the number
        task 12's Phase 3 exit check needs (`measure.box_use`). `run_id` is cleared because the
        run is over and the column means "the run holding this job".
        """
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE background_jobs SET state = ?, outcome = ?, run_id = NULL, "
                "last_finished_at = ? WHERE job_id = ?",
                (state, outcome, now.isoformat(), job_id),
            )

    def requeue_background_job(
        self, job_id: int, *, now: datetime, count_cancel: bool = True
    ) -> None:
        """Put a job back on the queue, counting the cancel unless it was not one.

        A `cancelled` run counts (D9: at 3 the job needs twice its length in gap). A run
        fabro `terminated` in a restart does not: that is not the job's fault, and
        counting it would sideline every job the lane ran at that moment.
        """
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE background_jobs SET state = 'queued', run_id = NULL, box = NULL, "
                "cancels = cancels + ?, last_finished_at = ? WHERE job_id = ?",
                (1 if count_cancel else 0, now.isoformat(), job_id),
            )

    def background_counts(self) -> dict[str, int]:
        """How many jobs are in each state, for the page and the monitor."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT state, COUNT(*) AS n FROM background_jobs GROUP BY state"
            ).fetchall()
        return {row["state"]: int(row["n"]) for row in rows}

    def latest_background_outcome(self, kind: str, repo: str, target: str) -> str | None:
        """The outcome of the newest `done` job of this kind for `(repo, target)`, or None.

        What the context-pack producer reads to find an issue the precheck passed.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT outcome FROM background_jobs WHERE kind = ? AND repo = ? AND target = ? "
                "AND state = 'done' ORDER BY job_id DESC LIMIT 1",
                (kind, repo, target),
            ).fetchone()
        return None if row is None else row["outcome"]

    def issues_without_job(self, kind: str) -> set[tuple[str, int]]:
        """Every cached queue item that has never had a `kind` background job, in any state.

        The producers' one-job-per-issue rule, as a query rather than a check after the
        window: filtering *after* a `LIMIT` makes a producer that reads a fixed set seed
        nothing once that set is covered (the calibration's stall, fixed in `runs_to_calibrate`
        on 2026-10-31). A cancelled attempt comes back as the same row
        (`requeue_background_job`), so it stays in this set's complement and is not queued
        twice.

        The kind is spelled out here rather than imported from `flaky`, which imports this
        module.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT i.repo, i.number FROM issue_cache i"
                " WHERE NOT EXISTS (SELECT 1 FROM background_jobs j"
                "   WHERE j.kind = ? AND j.repo = i.repo"
                "     AND j.target = CAST(i.number AS TEXT))",
                (kind,),
            ).fetchall()
        return {(str(row["repo"]), int(row["number"])) for row in rows}

    def repos_due_for_job(
        self, kind: str, repos: Sequence[str], *, since: str
    ) -> set[str]:
        """Which of `repos` are due for a `kind` job: never had one, or its newest is older.

        The orientation's producer (`orientation.py`): one job per repository per day, and never
        a second while one is queued or running. The two conditions are one aggregate over the
        table — a repository with no row at all is due, which a `WHERE state = ...` filter would
        have made invisible — so a repository whose job was cancelled stays out until its row
        settles, and the answer does not depend on how much the table holds (the review's
        trap 3). The kind is spelled out by the caller rather than imported, because the module
        that names it imports this one.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT repo, MAX(last_finished_at) AS last,"
                "       MAX(CASE WHEN state IN ('queued','running') THEN 1 ELSE 0 END) AS live"
                "  FROM background_jobs WHERE kind = ? GROUP BY repo",
                (kind,),
            ).fetchall()
        state = {str(row["repo"]): row for row in rows}
        due: set[str] = set()
        for repo in repos:
            row = state.get(repo)
            if row is None:
                due.add(repo)
                continue
            if int(row["live"] or 0):
                continue
            last = row["last"]
            if last is None or str(last) < since:
                due.add(repo)
        return due

    def background_job_exists(self, kind: str, repo: str, target: str) -> bool:
        """Whether any job of this kind ever existed for `(repo, target)`, in any state.

        The producers' one-job-per-target rule: a finished or failed job still blocks a second.
        A cancelled attempt comes back as the SAME row (`requeue_background_job`), so this
        stays true and the retry still happens through the row that already exists.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM background_jobs WHERE kind = ? AND repo = ? AND target = ? LIMIT 1",
                (kind, repo, target),
            ).fetchone()
        return row is not None

    def background_job_exists_for_hash(
        self, kind: str, repo: str, target: str, target_hash: str
    ) -> bool:
        """Whether a job of this kind was ever queued for this exact text of `(repo, target)`.

        The precheck's one-job-per-text rule (D13). A job from before the column has no hash
        and matches nothing, so each queued issue is checked once more after the deploy: the
        package stops on a marker that already carries the hash, which costs about a minute.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM background_jobs "
                "WHERE kind = ? AND repo = ? AND target = ? AND target_hash = ? LIMIT 1",
                (kind, repo, target, target_hash),
            ).fetchone()
        return row is not None

    def newest_done_precheck(self, repo: str, number: int) -> sqlite3.Row | None:
        """The newest `done` precheck job of an issue that recorded a verdict, or `None`.

        Its `outcome` is `verdict=<v> body=<hash>` (the hash is absent from a job recorded
        before issue-sharpening 04).
        """
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM background_jobs WHERE kind = 'issue-precheck' AND repo = ? "
                "AND target = ? AND state = 'done' AND outcome LIKE 'verdict=%' "
                "ORDER BY last_finished_at DESC, job_id DESC LIMIT 1",
                (repo, str(number)),
            ).fetchone()

    def set_background_outcome(
        self, job_id: int, *, outcome: str, now: datetime
    ) -> None:
        """Replace a finished job's outcome, keeping `state = 'done'`.

        The lane finishes a run as plain `succeeded`, then records what the run produced (a
        precheck verdict, a pack, a calibration line) here once it has read it.
        """
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE background_jobs SET state = 'done', outcome = ?, "
                "last_finished_at = ? WHERE job_id = ?",
                (outcome, now.isoformat(), job_id),
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- scorecard (issue #22) ----------------------------------------------------

    def runs_to_summarize(
        self,
        *,
        finished_before: datetime,
        retry_before: datetime,
        limit: int,
        max_attempts: int = SUMMARY_MAX_ATTEMPTS,
    ) -> list[str]:
        """Released runs the collector has not summarized yet, newest first.

        Newest first so the current week fills before the backfill reaches old ones.
        A run is left alone until `finished_before`, giving fabro a moment to
        write its last events. An `error` row is retried once its last attempt is
        older than `retry_before`, up to `max_attempts`; a `missing` row never is.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT h.run_id FROM run_history h "
                "LEFT JOIN run_summary s ON s.run_id = h.run_id "
                "WHERE h.finished_at <= ? AND ("
                "  s.run_id IS NULL OR "
                "  (s.status = 'error' AND s.attempts < ? AND s.summarized_at <= ?)"
                ") ORDER BY h.finished_at DESC, h.run_id DESC LIMIT ?",
                (finished_before.isoformat(), max_attempts, retry_before.isoformat(), limit),
            ).fetchall()
        return [row["run_id"] for row in rows]

    def history_workflow(self, run_id: str) -> str:
        """The workflow a released run ran, from its `run_history` row (C12).

        Defaults to `backlog` for a row that predates the column, which is what it
        was. Read per summarized run rather than joined into `runs_to_summarize`,
        so that query keeps returning ids.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT workflow FROM run_history WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            return "backlog"
        return row["workflow"] or "backlog"

    def history_task_sources(self, run_id: str) -> dict[str, int]:
        """The Task-source counts the live probe recorded for a released run.

        `{}` when there are none — a run released before the column existed, one the
        probe never reached, or one whose graph wrote no `tasks.json`. Callers render
        that as "not measured", never as a Task list of zero.

        Read here rather than from the sandbox because a terminal run's sandbox is
        stopped, and fabro answers a file read by starting the container again.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT task_sources FROM run_history WHERE run_id = ?", (run_id,)
            ).fetchone()
        raw = row["task_sources"] if row is not None else None
        if not isinstance(raw, str) or not raw.strip():
            return {}
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {
            str(k): int(v)
            for k, v in parsed.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
        }

    def save_run_summary(self, summary: RunSummary, *, at: datetime | None = None) -> None:
        """Replace one run's summary rows, in one transaction."""
        stamp = _stamp(at)
        refute = [
            {
                "verdict": verdict.verdict,
                "not_met": verdict.not_met,
                "unverifiable_only": verdict.unverifiable_only,
                "ci_credited": verdict.ci_credited,
                # #92: the refuter's rulings on diff-hygiene hits. NULL on a pass whose gate
                # published none, which the scorecard never reads as 0.
                "hygiene_cleared": verdict.hygiene_cleared,
                "hygiene_unsure": verdict.hygiene_unsure,
                "hygiene_tampering": verdict.hygiene_tampering,
            }
            for verdict in summary.refute
        ]
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM run_stage_stats WHERE run_id = ?", (summary.run_id,))
            self._conn.execute("DELETE FROM run_failovers WHERE run_id = ?", (summary.run_id,))
            self._conn.execute("DELETE FROM run_task_reviews WHERE run_id = ?", (summary.run_id,))
            self._conn.executemany(
                "INSERT INTO run_stage_stats (run_id, node_id, handler, visits, wall_ms,"
                " box_ms, timeouts, failures, input_tokens, output_tokens, cache_read_tokens)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        summary.run_id,
                        stat.node_id,
                        stat.handler,
                        stat.visits,
                        stat.wall_ms,
                        stat.box_ms,
                        stat.timeouts,
                        json.dumps(dict(sorted(stat.failures.items()))),
                        stat.input_tokens,
                        stat.output_tokens,
                        stat.cache_read_tokens,
                    )
                    for stat in summary.stages.values()
                ],
            )
            self._conn.executemany(
                "INSERT INTO run_failovers (run_id, node_id, from_model, to_model,"
                " error_kind, count) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (summary.run_id, node, src, dst, kind, count)
                    for (node, src, dst, kind), count in summary.failovers.items()
                ],
            )
            self._conn.execute(
                "INSERT INTO run_summary (run_id, status, attempts, summarized_at,"
                " terminal_node, path, refute, events, error, first_edit_ms, dispositions,"
                " task_validations, task_validation_unchecked, task_validation_untested,"
                " final_routes, post_iterations, loop_exhausted, task_sources,"
                " pre_review_arm, pre_review_verdict, first_round, task_plans, plan_uncovered,"
                " plan_uncovered_not_met, refute_escalation)"
                " VALUES (?, 'ok', 1, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(run_id) DO UPDATE SET status = 'ok',"
                "  attempts = run_summary.attempts + 1, summarized_at = excluded.summarized_at,"
                "  terminal_node = excluded.terminal_node, path = excluded.path,"
                "  refute = excluded.refute, events = excluded.events, error = NULL,"
                "  first_edit_ms = excluded.first_edit_ms, dispositions = excluded.dispositions,"
                "  task_validations = excluded.task_validations,"
                "  task_validation_unchecked = excluded.task_validation_unchecked,"
                "  task_validation_untested = excluded.task_validation_untested,"
                "  final_routes = excluded.final_routes,"
                "  post_iterations = excluded.post_iterations,"
                "  loop_exhausted = excluded.loop_exhausted,"
                "  task_sources = excluded.task_sources,"
                "  pre_review_arm = excluded.pre_review_arm,"
                "  pre_review_verdict = excluded.pre_review_verdict,"
                "  first_round = excluded.first_round,"
                "  task_plans = excluded.task_plans,"
                "  plan_uncovered = excluded.plan_uncovered,"
                "  plan_uncovered_not_met = excluded.plan_uncovered_not_met,"
                "  refute_escalation = excluded.refute_escalation",
                (
                    summary.run_id,
                    stamp,
                    summary.terminal_node,
                    json.dumps(summary.path),
                    json.dumps(refute),
                    summary.events,
                    json.dumps(summary.first_edit_ms),
                    json.dumps(dict(sorted(summary.dispositions.items()))),
                    json.dumps([asdict(visit) for visit in summary.task_validations]),
                    summary.task_validation_unchecked,
                    summary.task_validation_untested,
                    json.dumps(summary.final_routes),
                    summary.post_iterations,
                    1 if summary.loop_exhausted else 0,
                    json.dumps(dict(sorted(summary.task_sources.items()))),
                    summary.pre_review_arm,
                    summary.pre_review_verdict,
                    # None, not "{}": a workflow that has no such round was never measured.
                    None if summary.first_round is None else json.dumps(asdict(summary.first_round)),
                    json.dumps(
                        {
                            "types": dict(sorted(summary.task_plans.types.items())),
                            "goals": summary.task_plans.goals,
                            "edges": summary.task_plans.edges,
                        }
                    ),
                    summary.plan_uncovered,
                    summary.plan_uncovered_not_met,
                    # [] for a run with no escalation visit, NULL never: the column is
                    # NULL only on a row written before it existed.
                    json.dumps([asdict(pass_) for pass_ in summary.refute_escalation]),
                ),
            )
            self._conn.executemany(
                "INSERT INTO run_task_reviews (run_id, seq, task, source, round, verdict, errors,"
                " warnings, disputed, withdrawn, dropped, refute_served, review_served, edges,"
                " edges_covered, tries, ms, failover) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?, ?)",
                [
                    (
                        summary.run_id,
                        seq,
                        review.task,
                        review.source,
                        review.round,
                        review.verdict,
                        review.errors,
                        review.warnings,
                        review.disputed,
                        review.withdrawn,
                        review.dropped,
                        review.refute_served,
                        review.review_served,
                        review.edges,
                        review.edges_covered,
                        review.tries,
                        review.ms,
                        1 if review.failover else 0,
                    )
                    for seq, review in enumerate(summary.task_reviews, start=1)
                ],
            )

    def save_summary_failure(
        self, run_id: str, status: str, error: str, *, at: datetime | None = None
    ) -> None:
        """Record that a run could not be summarized: `missing` or `error`."""
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO run_summary (run_id, status, attempts, summarized_at, error)"
                " VALUES (?, ?, 1, ?, ?) "
                "ON CONFLICT(run_id) DO UPDATE SET status = excluded.status,"
                "  attempts = run_summary.attempts + 1,"
                "  summarized_at = excluded.summarized_at, error = excluded.error",
                (run_id, status, _stamp(at), error[:500]),
            )

    def resummarize_window(self, start: datetime, end: datetime) -> tuple[int, int, int]:
        """Drop the summaries of the runs dispatched in `[start, end)`, for a rebuild.

        The collector's only entry point (`runs_to_summarize`) is a `LEFT JOIN` on
        `run_summary`, so deleting the summary rows is what puts a window back in the
        queue; it streams the events again and writes the current fields. The window's
        `run_task_reviews` rows go with them, so a re-summarized run cannot keep a round
        its events no longer show. Returns the number of runs in the window and the
        `run_summary` / `run_stage_stats` rows deleted. `run_history`, the leases and the
        PR facts are never touched: they are the window's own record, not a summary of it.
        """
        bounds = (start.isoformat(), end.isoformat())
        with self._lock, self._conn:
            run_ids = [
                row["run_id"]
                for row in self._conn.execute(
                    "SELECT run_id FROM run_history WHERE dispatched_at >= ? AND"
                    " dispatched_at < ?",
                    bounds,
                )
            ]
            if not run_ids:
                return 0, 0, 0
            placeholders = ",".join("?" * len(run_ids))
            summaries = self._conn.execute(
                f"DELETE FROM run_summary WHERE run_id IN ({placeholders})", run_ids
            ).rowcount
            stages = self._conn.execute(
                f"DELETE FROM run_stage_stats WHERE run_id IN ({placeholders})", run_ids
            ).rowcount
            self._conn.execute(
                f"DELETE FROM run_task_reviews WHERE run_id IN ({placeholders})", run_ids
            )
        return len(run_ids), summaries, stages

    def runs_to_read_models(self, *, retry_before: datetime, limit: int) -> list[str]:
        """Summarized runs whose model usage has not been read, newest first.

        Only `ok` summaries: a `missing` run is gone from fabro, and an `error` one is
        read once its summary succeeds. An `error` read is retried once its last
        attempt is older than `retry_before`. One small GET per run, so the whole
        history backfills within a few ticks of a deploy.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT s.run_id FROM run_summary s JOIN run_history h ON h.run_id = s.run_id "
                "WHERE s.status = 'ok' AND (s.model_usage IS NULL OR "
                "  (s.model_usage = 'error' AND s.model_usage_at <= ?)) "
                "ORDER BY h.finished_at DESC, h.run_id DESC LIMIT ?",
                (retry_before.isoformat(), limit),
            ).fetchall()
        return [row["run_id"] for row in rows]

    def save_model_usage(
        self, run_id: str, rows: Sequence[ModelUsage], *, at: datetime | None = None
    ) -> None:
        """Replace one run's model rows and mark it read (`ok`, or `none` if empty)."""
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM run_model_usage WHERE run_id = ?", (run_id,))
            self._conn.executemany(
                "INSERT INTO run_model_usage (run_id, provider, model_id, stages, input_tokens,"
                " output_tokens, cache_read_tokens, cache_write_tokens, cost_usd_micros)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        row.provider,
                        row.model_id,
                        row.stages,
                        row.input_tokens,
                        row.output_tokens,
                        row.cache_read_tokens,
                        row.cache_write_tokens,
                        row.cost_usd_micros,
                    )
                    for row in rows
                ],
            )
            self._conn.execute(
                "UPDATE run_summary SET model_usage = ?, model_usage_at = ? WHERE run_id = ?",
                ("ok" if rows else "none", _stamp(at), run_id),
            )

    def save_model_usage_failure(
        self, run_id: str, status: str, *, at: datetime | None = None
    ) -> None:
        """Record that a run's model usage could not be read: `missing` or `error`."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE run_summary SET model_usage = ?, model_usage_at = ? WHERE run_id = ?",
                (status, _stamp(at), run_id),
            )

    def prs_to_refresh(self, *, stale_before: datetime, limit: int) -> list[tuple[str, int]]:
        """Factory PRs whose facts are missing, or open and older than `stale_before`.

        Never-fetched PRs first, then the stalest open ones. A merged or closed PR
        is final and is never returned again.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT h.repo, h.pr_number, MAX(h.finished_at) AS last_finished,"
                "  f.fetched_at FROM run_history h "
                "LEFT JOIN pr_facts f ON f.repo = h.repo AND f.pr_number = h.pr_number "
                "WHERE h.pr_lookup = 'found' AND h.pr_number IS NOT NULL "
                "  AND (f.repo IS NULL OR (f.state = 'open' AND f.fetched_at <= ?)) "
                "GROUP BY h.repo, h.pr_number "
                "ORDER BY f.fetched_at IS NOT NULL, f.fetched_at, last_finished DESC "
                "LIMIT ?",
                (stale_before.isoformat(), limit),
            ).fetchall()
        return [(row["repo"], row["pr_number"]) for row in rows]

    def save_pr_facts(
        self, repo: str, number: int, facts: PrFacts, *, at: datetime | None = None
    ) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO pr_facts (repo, pr_number, fetched_at, state, created_at,"
                " merged_at, closed_at, labels, additions, deletions, commits,"
                " operator_commits, report, reason, queue_approved, queue_handoff,"
                " head_sha, head_committed_at, report_at, report_items)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(repo, pr_number) DO UPDATE SET"
                "  fetched_at = excluded.fetched_at, state = excluded.state,"
                "  created_at = excluded.created_at, merged_at = excluded.merged_at,"
                "  closed_at = excluded.closed_at, labels = excluded.labels,"
                "  additions = excluded.additions, deletions = excluded.deletions,"
                "  commits = excluded.commits, operator_commits = excluded.operator_commits,"
                "  report = excluded.report, reason = excluded.reason,"
                "  queue_approved = excluded.queue_approved,"
                "  queue_handoff = excluded.queue_handoff,"
                "  head_sha = excluded.head_sha,"
                "  head_committed_at = excluded.head_committed_at,"
                "  report_at = excluded.report_at,"
                "  report_items = excluded.report_items",
                (
                    repo,
                    number,
                    _stamp(at),
                    facts.state,
                    facts.created_at,
                    facts.merged_at,
                    facts.closed_at,
                    json.dumps(list(facts.labels)),
                    facts.additions,
                    facts.deletions,
                    facts.commits,
                    facts.operator_commits,
                    facts.report,
                    facts.reason,
                    int(facts.queue_approved),
                    int(facts.queue_handoff),
                    facts.head_sha,
                    facts.head_committed_at,
                    facts.report_at,
                    None if facts.report_items is None else int(facts.report_items),
                ),
            )

    def scorecard_rows(self, start: datetime, end: datetime) -> ScorecardRows:
        """Everything the scorecard reads for runs dispatched in `[start, end)`.

        Seven SELECTs under one lock, so the window is one consistent snapshot.

        Issue runs only (`target_kind = 'issue'`). A `pr` row (the retired PR doctor's follow-up
        reviews, none ever written) would give a PR a second "PR opened" and credit its merge
        to the issue workflows.
        """
        bounds = (start.isoformat(), end.isoformat())
        in_window = (
            "SELECT run_id FROM run_history WHERE dispatched_at >= ? AND dispatched_at < ? "
            "AND target_kind = 'issue'"
        )
        with self._lock:
            history = self._conn.execute(
                "SELECT * FROM run_history WHERE dispatched_at >= ? AND dispatched_at < ? "
                "AND target_kind = 'issue' ORDER BY dispatched_at",
                bounds,
            ).fetchall()
            summaries = self._conn.execute(
                f"SELECT * FROM run_summary WHERE run_id IN ({in_window})", bounds
            ).fetchall()
            stages = self._conn.execute(
                f"SELECT * FROM run_stage_stats WHERE run_id IN ({in_window})", bounds
            ).fetchall()
            failovers = self._conn.execute(
                f"SELECT * FROM run_failovers WHERE run_id IN ({in_window})", bounds
            ).fetchall()
            prs = self._conn.execute(
                "SELECT f.* FROM pr_facts f WHERE EXISTS (SELECT 1 FROM run_history h"
                "  WHERE h.repo = f.repo AND h.pr_number = f.pr_number"
                "  AND h.dispatched_at >= ? AND h.dispatched_at < ?"
                "  AND h.target_kind = 'issue')",
                bounds,
            ).fetchall()
            models = self._conn.execute(
                f"SELECT * FROM run_model_usage WHERE run_id IN ({in_window})", bounds
            ).fetchall()
            task_reviews = self._conn.execute(
                f"SELECT * FROM run_task_reviews WHERE run_id IN ({in_window})"
                " ORDER BY run_id, seq",
                bounds,
            ).fetchall()
            sharpen = self._conn.execute(
                "SELECT * FROM sharpen WHERE finished_at >= ? AND finished_at < ? "
                "ORDER BY finished_at, id",
                bounds,
            ).fetchall()
        return ScorecardRows(
            history, summaries, stages, failovers, prs, models, sharpen, task_reviews
        )

    def measure_rows(self, *, since: datetime, baseline_since: datetime) -> dict[str, list]:
        """The rows `measure.report` computes task 12's Phase 3 and Phase 4 numbers from.

        One snapshot under the lock. `since` bounds the window; `baseline_since` reaches back
        far enough to include the 14 days before the precheck went live, because the endings are
        compared with that period. `background_jobs` are the lane's rows since `baseline_since`
        (their `last_started_at` to `last_finished_at` is the box time), `issue_cache` is the
        held issues, and the precheck jobs are every done one with a verdict, in any window: a
        hold applied months ago is still a hold.

        Issue runs only, for the same reason `scorecard_rows` filters: a `pr` row would count a
        pull request as an issue.
        """
        bounds = (baseline_since.isoformat(), datetime.now(UTC).isoformat())
        with self._lock:
            history = self._conn.execute(
                "SELECT * FROM run_history WHERE dispatched_at >= ? AND target_kind = 'issue'"
                " ORDER BY dispatched_at",
                (bounds[0],),
            ).fetchall()
            run_ids = [row["run_id"] for row in history]
            placeholders = ",".join("?" * len(run_ids)) or "''"
            summaries = (
                self._conn.execute(
                    f"SELECT * FROM run_summary WHERE run_id IN ({placeholders})", run_ids
                ).fetchall()
                if run_ids else []
            )
            stages = (
                self._conn.execute(
                    f"SELECT * FROM run_stage_stats WHERE run_id IN ({placeholders})", run_ids
                ).fetchall()
                if run_ids else []
            )
            jobs = self._conn.execute(
                "SELECT * FROM background_jobs WHERE state IN ('running', 'done', 'failed')"
                " AND ((last_started_at IS NOT NULL AND last_started_at >= ?)"
                "  OR (last_finished_at IS NOT NULL AND last_finished_at >= ?))",
                (since.isoformat(), bounds[0]),
            ).fetchall()
            cache = self._conn.execute("SELECT * FROM issue_cache").fetchall()
            sharpen = self._conn.execute(
                "SELECT * FROM sharpen WHERE state IN ('queued', 'running') OR finished_at >= ?"
                " ORDER BY id",
                (since.isoformat(),),
            ).fetchall()
            sharpen_history = self._conn.execute(
                "SELECT * FROM run_history WHERE target_kind = 'sharpen' AND dispatched_at >= ?"
                " ORDER BY dispatched_at",
                (since.isoformat(),),
            ).fetchall()
            sharpen_runs = [row["run_id"] for row in sharpen_history]
            sharpen_stages = (
                self._conn.execute(
                    "SELECT * FROM run_stage_stats WHERE run_id IN ("
                    + ",".join("?" * len(sharpen_runs)) + ")",
                    sharpen_runs,
                ).fetchall()
                if sharpen_runs else []
            )
            calibration = self._conn.execute(
                "SELECT j.job_id, j.repo, j.target AS run_id, j.state, j.outcome,"
                "       j.last_finished_at, h.issue_number, h.merged, h.pr_number,"
                "       s.terminal_node, f.reason AS pr_reason, s.refute"
                "  FROM background_jobs j"
                "  LEFT JOIN run_history h ON h.run_id = j.target"
                "  LEFT JOIN run_summary s ON s.run_id = j.target"
                "  LEFT JOIN pr_facts f ON f.repo = h.repo AND f.pr_number = h.pr_number"
                " WHERE j.kind = 'precheck-calibration' AND j.last_finished_at >= ?",
                (since.isoformat(),),
            ).fetchall()
            prechecks = self._conn.execute(
                "SELECT * FROM background_jobs WHERE kind = 'issue-precheck'"
                " AND state = 'done'"
            ).fetchall()
        return {
            "history": history,
            "summaries": summaries,
            "stages": stages,
            "jobs": jobs,
            "cache": cache,
            "prechecks": prechecks,
            "sharpen": sharpen,
            "sharpen_history": sharpen_history,
            "sharpen_stages": sharpen_stages,
            "calibration": calibration,
        }

    def box_health_rows(self, *, since: datetime) -> dict[str, list]:
        """The rows `measure.box_health` reads for `GET /api/box-health` (C11).

        Issue runs released at or after `since` whose `run_summary` is `ok`: an
        unsummarized run has no `run_stage_stats` and no `run_failovers` of its own, so
        counting it in `runs` would divide a failover count by visits it did not have.
        The three derived tables are fetched for exactly those runs, so `failover_rate`
        and the Task-review miss rate are one numerator and one denominator over one set
        of runs. `reviews` is `run_task_reviews`, empty on a window with no `ralph-v2` run.
        """
        with self._lock:
            history = self._conn.execute(
                "SELECT h.* FROM run_history h JOIN run_summary s ON s.run_id = h.run_id"
                " WHERE h.target_kind = 'issue' AND h.finished_at >= ? AND s.status = 'ok'"
                " ORDER BY h.finished_at",
                (since.isoformat(),),
            ).fetchall()
            run_ids = [row["run_id"] for row in history]
            placeholders = ",".join("?" * len(run_ids)) or "''"
            stages = (
                self._conn.execute(
                    f"SELECT * FROM run_stage_stats WHERE run_id IN ({placeholders})",
                    run_ids,
                ).fetchall()
                if run_ids else []
            )
            failovers = (
                self._conn.execute(
                    f"SELECT * FROM run_failovers WHERE run_id IN ({placeholders})", run_ids
                ).fetchall()
                if run_ids else []
            )
            reviews = (
                self._conn.execute(
                    f"SELECT * FROM run_task_reviews WHERE run_id IN ({placeholders})", run_ids
                ).fetchall()
                if run_ids else []
            )
        return {
            "history": history,
            "stages": stages,
            "failovers": failovers,
            "reviews": reviews,
        }

    def first_dispatch(self) -> datetime | None:
        """When the oldest `run_history` row was dispatched, or None if there is none."""
        with self._lock:
            row = self._conn.execute("SELECT MIN(dispatched_at) AS d FROM run_history").fetchone()
        return _parse_or_none(row["d"]) if row is not None else None

    # --- internals --------------------------------------------------------------

    def _upsert_override(
        self, repo: str, number: int, override_rank: int, stamp: str
    ) -> None:
        """The one `overrides` upsert. Callers hold the lock and the transaction."""
        self._conn.execute(
            "INSERT INTO overrides (repo, issue_number, override_rank, created_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(repo, issue_number) DO UPDATE SET "
            "  override_rank = excluded.override_rank, "
            "  created_at = excluded.created_at",
            (repo, number, override_rank, stamp),
        )

    # --- the sharpening queue (issue-sharpening C7, C11, C12) ---------------------------

    def sharpen_enqueue(
        self, repo: str, number: int, body_hash: str, now: datetime
    ) -> int | None:
        """Queue one sharpening of `(repo, number)` for the text `body_hash`.

        `None` when the issue already has a `queued` or `running` row: the partial unique
        index refuses the second, and a producer that runs every pass relies on that.
        """
        with self._lock, self._conn:
            try:
                cursor = self._conn.execute(
                    "INSERT INTO sharpen (repo, issue_number, body_hash, state, created_at) "
                    "VALUES (?, ?, ?, 'queued', ?)",
                    (repo, number, body_hash, now.isoformat()),
                )
            except sqlite3.IntegrityError:
                return None
            return int(cursor.lastrowid or 0)

    def sharpen_row(self, row_id: int) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute("SELECT * FROM sharpen WHERE id = ?", (row_id,)).fetchone()

    def sharpen_rows(self, repo: str, number: int) -> list[sqlite3.Row]:
        """Every row of one issue, newest first."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM sharpen WHERE repo = ? AND issue_number = ? ORDER BY id DESC",
                (repo, number),
            ).fetchall()

    def sharpen_live_row(self, repo: str, number: int) -> sqlite3.Row | None:
        """The issue's `queued` or `running` row, if it has one."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM sharpen WHERE repo = ? AND issue_number = ? "
                "AND state IN ('queued', 'running')",
                (repo, number),
            ).fetchone()

    def sharpen_live_rows(self) -> list[sqlite3.Row]:
        """Every `queued` or `running` row, oldest first."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM sharpen WHERE state IN ('queued', 'running') ORDER BY id"
            ).fetchall()

    def sharpen_names_hash(self, repo: str, number: int, body_hash: str) -> bool:
        """Whether any row of the issue names `body_hash` as its `body_hash` or `applied_hash`.

        C7's rule 2 (D15): one sharpening per original body, and a body a sharpening produced
        is never sharpened again.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM sharpen WHERE repo = ? AND issue_number = ? "
                "AND (body_hash = ? OR applied_hash = ?) LIMIT 1",
                (repo, number, body_hash, body_hash),
            ).fetchone()
        return row is not None

    def sharpen_has_any_row(self, repo: str, number: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM sharpen WHERE repo = ? AND issue_number = ? LIMIT 1",
                (repo, number),
            ).fetchone()
        return row is not None

    def sharpen_rechecked(self, repo: str, number: int, body_hash: str) -> bool:
        """Whether a sharpening of this issue left `body_hash` and judged it already (D14).

        The precheck producer skips such a text: `recheck` posted its precheck marker.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM sharpen WHERE repo = ? AND issue_number = ? AND applied_hash = ? "
                "AND recheck IS NOT NULL AND recheck != '' LIMIT 1",
                (repo, number, body_hash),
            ).fetchone()
        return row is not None

    def sharpen_claim(self, row_id: int, run_id: str, now: datetime) -> bool:
        """`queued` -> `running` for a dispatched run: counts the attempt. `False` if the row
        was no longer queued (superseded in the meantime)."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE sharpen SET state = 'running', run_id = ?, attempts = attempts + 1, "
                "  next_eligible_at = NULL WHERE id = ? AND state = 'queued'",
                (run_id, row_id),
            )
            return cursor.rowcount == 1

    def sharpen_finish(
        self,
        row_id: int,
        *,
        state: str,
        now: datetime,
        applied_hash: str | None = None,
        recheck: str | None = None,
        round_: int | None = None,
        rule: str | None = None,
        transformations: str | None = None,
        box_minutes: float | None = None,
    ) -> None:
        """End a row in a terminal `state` with what the run's record said (C11)."""
        if state not in SHARPEN_TERMINAL_STATES:
            raise ValueError(f"{state!r} is not a terminal sharpen state")
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE sharpen SET state = ?, finished_at = ?, applied_hash = ?, recheck = ?, "
                "  round = ?, rule = ?, transformations = ?, box_minutes = ? WHERE id = ?",
                (state, now.isoformat(), applied_hash or None, recheck or None, round_,
                 rule or None, transformations or None, box_minutes, row_id),
            )

    def sharpen_retry(self, row_id: int, *, next_eligible_at: datetime, rule: str | None = None) -> None:
        """`running` -> `queued` after a fault, not eligible again before `next_eligible_at` (D12)."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE sharpen SET state = 'queued', run_id = NULL, next_eligible_at = ?, "
                "  rule = COALESCE(?, rule) WHERE id = ? AND state = 'running'",
                (next_eligible_at.isoformat(), rule, row_id),
            )

    def sharpen_defer(self, row_id: int, until: datetime) -> None:
        """A `queued` row that could not be dispatched: not eligible again before `until`."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE sharpen SET next_eligible_at = ? WHERE id = ? AND state = 'queued'",
                (until.isoformat(), row_id),
            )

    def sharpen_requeue(self, row_id: int) -> None:
        """`running` -> `queued` without counting the attempt (a fabro restart, an operator's
        cancel). The attempt `sharpen_claim` counted is given back."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE sharpen SET state = 'queued', run_id = NULL, next_eligible_at = NULL, "
                "  attempts = MAX(attempts - 1, 0) WHERE id = ? AND state = 'running'",
                (row_id,),
            )

    def sharpen_by_run(self, run_id: str) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM sharpen WHERE run_id = ? AND state = 'running'", (run_id,)
            ).fetchone()

    def sharpen_recent(self, limit: int = 10) -> list[sqlite3.Row]:
        """The last `limit` finished rows, newest first: the queue page's *Sharpening* strip."""
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM sharpen WHERE state NOT IN ('queued', 'running') "
                "ORDER BY finished_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()

    def sharpen_supersede(self, row_id: int, now: datetime) -> bool:
        """A `queued` row whose issue's text changed: it ends `superseded`. A `running` row is
        left to its run (`apply`'s stale check handles it)."""
        with self._lock, self._conn:
            cursor = self._conn.execute(
                "UPDATE sharpen SET state = 'superseded', finished_at = ? "
                "WHERE id = ? AND state = 'queued'",
                (now.isoformat(), row_id),
            )
            return cursor.rowcount == 1

    def add_cached_label(self, repo: str, number: int, label: str) -> None:
        """Add `label` to a cached issue's labels, so a hold the scheduler just wrote reaches the
        queue before the next poll does. The poll replaces the row's labels with GitHub's."""
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT labels FROM issue_cache WHERE repo = ? AND number = ?", (repo, number)
            ).fetchone()
            if row is None:
                return
            labels = sorted(set(json.loads(row["labels"])) | {label})
            self._conn.execute(
                "UPDATE issue_cache SET labels = ? WHERE repo = ? AND number = ?",
                (json.dumps(labels), repo, number),
            )

    def _upsert_issue(self, issue: Issue) -> None:
        self._conn.execute(
            "INSERT INTO issue_cache "
            "(repo, number, title, labels, first_seen, last_seen, body_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(repo, number) DO UPDATE SET "
            "  title = excluded.title, "
            "  labels = excluded.labels, "
            "  last_seen = excluded.last_seen, "
            "  body_hash = excluded.body_hash",
            (
                issue.repo,
                issue.number,
                issue.title,
                json.dumps(sorted(issue.labels)),
                issue.first_seen.isoformat(),
                # `fetch_issues` stamps `first_seen` with the observation time, so
                # for a fresh sighting this is "when we last saw it". The conflict
                # clause above is what keeps the *stored* `first_seen` intact.
                issue.first_seen.isoformat(),
                issue.body_hash or None,
            ),
        )


def _row_to_issue(row: sqlite3.Row) -> Issue:
    return Issue(
        repo=row["repo"],
        number=row["number"],
        title=row["title"],
        labels=frozenset(json.loads(row["labels"])),
        first_seen=datetime.fromisoformat(row["first_seen"]),
        body_hash=row["body_hash"] or "",
    )


def _parse_or_none(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _stamp(value: datetime | None) -> str:
    """An ISO-8601 UTC timestamp, defaulting to now."""
    return (datetime.now(UTC) if value is None else value).isoformat()
