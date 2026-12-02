# The server: firing runs and the coder scheduler

`AGENTS.md`, *The server*, has ssh, the CLI and the fire helpers. This file holds why the
helpers are the only way to fire, which arm the scheduler gives an issue, the scheduler's
switches, the background lane and issue sharpening. `ops/README.md` has the runbooks.

## Firing a run by hand

The graph a run used is its `workflow_sha` label: the `fabro-workflows` commit the run's clone came from. The scheduler and the fire helpers all set it (ADR 0020, #13), so a recheck reads it from `fabro-export-runs.sh`'s index rather than comparing dispatch times with commit times.

```sh
~/bin/fabro-fire-pr-review.sh andrewthetechie/jelly-swipe 123
```

That helper registers the `pr-review` package, creates the run and **starts** it —
three calls, because `POST /runs` creates a `submitted` run that never executes and
never reports anything.

The obvious-looking curl does **not** work and must not be reconstructed from the API
surface: it was `POST /automations/pr-review-<repo>/runs` with a JSON body carrying
`inputs.pr_number`. That endpoint declares **no request body** — it fires the
automation's enabled API trigger and drops whatever is sent. The `inputs` never
arrive, so compilation then fails on `{{ inputs.pr_number }}` in `validate_input`
and the call returns `422 run_compile_invalid` having created nothing. That is exactly
what the node's deliberate "`pr_number` unbound" validation warning exists to catch.
Binding `[run.inputs] pr_number` would silence the warning and turn a no-input fire
into a review of PR #1. Send no body to that endpoint, or use the helper above.

**Firing `backlog` or `ralph` that way fails the same way.** Each requires `issue_number`,
deliberately unbound in `workflow.toml` for the same reason `pr_number` is, so the automation
endpoint drops the input it cannot carry and the run dies at compile with `422
run_compile_invalid`, having created nothing. Use the helpers, which do the three-POST sequence
with the input attached:

```sh
~/bin/fabro-fire-backlog.sh andrewthetechie/jelly-swipe 123
~/bin/fabro-fire-ralph.sh andrewthetechie/jelly-swipe 123
```

The `backlog-<repo>` automations still exist, because their rows are where the per-repo
`environment_id` is looked up, but their schedules are off (draft 13, 2026-09-19). The
helpers are the escape hatch for when the scheduler is down.

## The coder scheduler (`ops/scheduler/`)

The coder scheduler is an external service that owns admission to the two strix coder boxes —
four pools, two slots per box — because fabro's own queue is FIFO-on-creation with no priority
and no per-pool concurrency (ADR 0005, ADR 0006). It is the only producer of `backlog`,
`ralph` and `ralph-v2` runs: the four `backlog-<repo>` schedules are off, and
`ops/fabro-automation-schedule.sh` turning one back on puts a second admission controller on
the same boxes. Its LAN page is `http://10.10.0.32:32280/`.

**It stops dispatching new coder and background runs when free space on the fabro storage
volume or its own temp filesystem falls below `SCHEDULER_DISPATCH_MIN_FREE_GB` (50 GB by
default)**; it resumes at 60 GB, and `/health`'s `disk` field and the queue page show the gate
(ADR 0032, issue #51). A full host on 2026-10-19 let the loop claim issues every 5 seconds with
no run able to start; leases, release and receipt recovery keep running while the gate is
engaged.

**Every scheduler switch is a variable** that reaches the container only through
`ops/docker-compose.yaml`'s `environment:` lines and `~/fabro/scheduler.env`, never `.env` as an
env file. Set it in `~/fabro/.env` and apply it with `docker compose up -d --no-deps scheduler`,
which recreates the scheduler alone and lets running runs finish. A scheduler rebuild re-dates
its start time; read it with `docker inspect -f '{{.State.StartedAt}}' fabro-scheduler`.

### Which arm an issue runs

- `fast-path` issues always run `backlog`.
- Every other issue runs `ralph` while `SCHEDULER_RALPH_SHARE=100`, which
  `ops/docker-compose.yaml` has set since the trial's result on 2026-11-02 (ADR 0029, O24). 50 is
  the trial's parity split, and 0 is the kill switch.
- `SCHEDULER_RALPH_V2_SHARE` (ADR 0034 D1; E2, C8) splits only the issues the rule above gives
  `ralph`, so a `backlog` answer never changes: `0` (the default, and the kill switch), `50` (the
  trial's parity: an even issue number runs `ralph-v2`, an odd one `ralph`) or `100` (every
  issue `ralph` would have worked). `ops/README.md` has the trial's runbook.

A hand fire of the second arm is `WORKFLOW=ralph-v2 ~/bin/fabro-fire-ralph.sh <owner/repo>
<issue>`. It takes no lease, so it is absent from the scorecard by construction.

### The background lane

The lane fills a coder box's gaps with box-only runs (more-local-inference, ADR 0031). One switch
turns it off: `SCHEDULER_BACKGROUND=off` (the default); running background runs finish.
`GET :32280/api/background` is the lane's state, and the queue page's *Background* strip is the
same document.

| Kind | What it does |
|---|---|
| `issue-precheck` | Rates an issue before a coder takes it and posts a verdict comment. It holds an issue only for the verdicts the operator turned on. |
| `context-pack` | A code map of an issue the precheck passed; the coder loops' `claim` copies it into `background.md` for `decompose` and `plan`. |
| `flaky-investigation` | A diagnosis of one queued `flaky-test` issue from FlakeRadar's records and the code, posted as its marker comment for the run that takes the issue. |
| `repo-orientation` | A map of one repository per day, kept in a pinned `fabro-orientation` issue that the coder loops' `prep` read into `orientation.md`. |
| `precheck-calibration` | The live precheck re-run on issues whose runs have finished, against `main` as it stood when each was dispatched. It posts nothing; its verdict is read from its own run's events. `GET :32280/api/background/calibration` is its verdict-against-outcome report. |
| `box-noop` | A measuring job, queued by hand: `POST /api/background/box-noop` with `{"repo"}`. |

The precheck, pack and flaky producers queue jobs for the next `SCHEDULER_PRECHECK_PER_REPO`
issues of each repository, and the orientation producer one job per repository per day; the
calibration producer keeps `SCHEDULER_CALIBRATION_QUEUED` jobs queued from finished runs.
`GET :32280/api/background/measure` computes task 12's Phase 3 and Phase 4 exit numbers from the
store (`&format=md` for the log); ADR 0031 is decided on Phase 3's.

**No new kind turns itself on.** `precheck-calibration`, `flaky-investigation` and
`repo-orientation` are absent from the compose default, and the operator adds each to
`SCHEDULER_BG_KINDS`. **The precheck's holds ship off** (`SCHEDULER_PRECHECK_HOLDS=off`) and are
turned on per verdict from the calibration's numbers; an issue that already carries a
`precheck-*` label stays out of the queue whatever the switch says.

### Issue sharpening

Issue sharpening (ADR 0033, `docs/plans/issue-sharpening/`) is the exception to "no new kind
turns itself on": it is always on from its deploy, and its off path is a revert and `make
deploy-scheduler`. The scheduler holds an issue the precheck rates `unverifiable` as
`precheck-unverifiable` and queues one `issue-sharpen` run for it: a coder lease dispatched ahead
of every issue run, one at a time across the fleet, during peak hours too (it spends no hosted
credits), never under the disk gate. The run drafts the criteria again with a closed list of
transformations, passes a mechanical preservation gate and a fresh three-lens audit, and applies
only a converged proposal; anything else leaves the issue to run as written. The original body is
kept in a `fabro:sharpen-original` comment and the change table is in the `fabro:sharpen`
comment. `GET :32280/api/background/measure` has a `sharpening` section, the queue page a
*Sharpening* strip, and the scorecard a *Sharpened* row.

## The other schedules

`merge-queue` runs come only from the four `merge-queue-<repo>` schedules (every 20 minutes since 2026-10-15, created disabled) and each row's `api:manual` trigger. They take no input and never take a coder slot. `prep` ends a sweep early when an older `merge-queue` run for the same repository is still active (fabro has no overlap policy; `GET /runs` ignores `workflow=`, so the guard filters on `.automation.id`). Pause: `ops/fabro-automation-schedule.sh merge-queue-<repo> off`, or turn a merge switch off.

`dependabot` runs come only from the four `dependabot-<repo>` schedules and from each row's `api:manual` trigger. They take no input. The coder scheduler does not see them, so a `dependabot` run never takes a coder slot or blocks a `backlog` dispatch (ADR 0022 D10). Its per-repository switch is the `auto_merge` token in the row's description, read once in `prep` (`ops/fabro-auto-merge-switch.sh --workflow dependabot <owner/repo> on|off`).

`scout` runs come only from the four `scout-<repo>` daily schedules (created disabled) and each row's `api:manual` trigger. They take no input and have no agent stage.
