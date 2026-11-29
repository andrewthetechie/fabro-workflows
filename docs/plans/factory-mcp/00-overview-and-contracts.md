# Factory MCP: overview and canonical contracts

Issue #83, ADR 0035 (proposed). **Planned 2026-11-28. Nothing is built.**

This file is the one place where decisions and contracts live. The numbered files are build tasks.
Where a task disagrees with this file, this file wins: stop and report the conflict. The issue body
of #83 is the request. Where it and this file differ, this file is the amended version (the
*Amendments to #83* table says what changed).

Read with: ADR 0035, `CONTEXT.md` (**Factory MCP**, **Run history**, **Run outcome**, **Rank tier**,
**Held issue**, **Box**, **Coder pool**, **Drain**), `ops/README.md` *The coder scheduler* and
*Secrets*, `docs/agents/invariants-host.md` (the sandbox rule), `docs/agents/deploying.md`.

## How to work this series

1. One task, one fresh agent, in the order of the *Tasks* table. Read this file and the task file
   whole. **Before you write Rust, invoke `/ms-rust`.** Before you touch `ops/scheduler/`, read
   `ops/README.md` *The coder scheduler*.
2. Work on local `main`. The operator commits this folder before task 01. Start each task with
   `git fetch`. When `origin/main` has moved, `git rebase origin/main`, and stop on a conflict.
   Commit at the end of each task with the message the task gives, plus the session's attribution
   lines. **Do not push. Do not deploy. Do not change the host.** The only host contact allowed is
   the read-only recording in C13. Task 12 belongs to the operator and the reviewer.
3. `make check` passes before each commit, with `gawk` first on `PATH` (the Mac's BSD awk fails two
   `backlog` gate tests). Run it with `CHECK_CARGO=always` from task 02 on. A task that changes
   `ops/scheduler/` also runs `uv run pytest` in `ops/scheduler/` and records the passed count in
   its commit message, because `make check` does not run that suite.
4. Every decision is made here. If a task cannot be done as written, **stop, change nothing more,
   and report** the file, the line and the conflict. Do not choose an alternative. In particular,
   stop if a quoted file, function or field does not exist as quoted, if a recorded upstream shape
   lacks a field this file names, or if a test would need a production change this file does not
   name.
5. Report at the end of each task: the commit hash, the last lines of `make check`, each "Done
   when" line with yes or no, and anything you saw that looks wrong but was out of scope.

## Operator decisions (2026-11-28)

| # | Decision |
|---|---|
| O1 | AFK agents build tasks 01–11 on local `main` and commit without pushing. The reviewer and the operator review, push and deploy in task 12. |
| O2 | Fixtures are trimmed recordings of real responses, anonymized: no target-repository names, no issue text, no logins (C13). |
| O3 | The two writes are on from the first deploy: `FACTORY_MCP_READONLY` defaults to `0`. |
| O4 | The live proof of the writes is `set_pool_drain(drained=true)` on a pool that is already drained, and `cancel_run` on a run that holds no lease (`not_found`). No live cancel of a real run. |
| O5 | The pools tool is `get_pools`, not `get_boxes`, and it groups pool rows by box. |
| O6 | Claude Code registers the server at user scope (`claude mcp add --scope user`), with the token read from `~/.fabro-deploy/factory-mcp.token`. The skill is symlinked into `~/.claude/skills/`. |
| O7 | ADR 0035 is `proposed` now. Task 12 marks it `accepted` after the live verification. |
| O8 | The four **Rank tier** names are `override`, `priority_label`, `past_ceiling` and `repo_priority`. |
| O9 | The tools say `outcome` where the scheduler's API says `kind` (**Run outcome**). |
| O10 | `held` means a **Held issue**: `agent-held` (`child`) or `agent-remainder` (`remainder`). |
| O11 | No scheduler change for the cancel's two 409s (C10 `cancel_run`). |
| O12 | `/api/history` publishes five more columns and gains `issue` and `pr` filters (C1). |
| O13 | `AGENTS.md` *The server* points a session to the tools and `/factory-ops` before ssh and curl. |

## Amendments to #83

| # | Amendment | Why |
|---|---|---|
| M1 | `get_boxes` is `get_pools` (O5). | Since the two-slot boxes, a box holds two pools. The rows are pools. |
| M2 | Rank tiers are renamed (O8). | `starved` reads as **Starvation** (no work at all), and "priority" alone means repo priority (**Priority label**). |
| M3 | `list_runs`'s `kind` input and field are `outcome` (O9). | The background lane uses "kind" for a job type. |
| M4 | `list_issues` reports `held` and `held_count: {child, remainder}`, not `agent_held_count` (O10). | The glossary's **Held issue** covers both labels. #95 takes the same definition (task 12 comments there). |
| M5 | `/api/history` publishes `workflow`, `target_kind`, `precheck_verdict`, `had_pack` and `had_orientation`. `list_runs` gains `issue` (O12). | The fact check found that the route publishes none of the five, although the table has them. |
| M6 | `get_scheduler` reads the scheduler's `/health` and `/api/background/calibration`. | The issue named no source. `/health` is the one route with the disk gate, the peak window, the override and the credential flags. |
| M7 | `cancel_run` maps every 409 to `conflict` (O11). | The two 409s differ only in their `detail` text. The pool is resolved first, so "no lease" is `not_found` before any POST. |
| M8 | `get_run` for a live run reports the age of the last event from the run record. It does not report the age of the last edge. | The last edge needs a scan of every event page. `get_run_routing` does that scan. |
| M9 | The writes default to on (O3). The AFK agents never push. A review task comes before the deploy (O1). | Operator decisions. |
| M10 | The upstream base URLs default to the host's LAN addresses, as the scheduler's `FABRO_API_URL` does (C7). | One proven route, with no assumption about the compose network. |
| M11 | Task 12 writes the ADR's status, not the ADR. Its text is `docs/adr/0035-factory-mcp-server.md` and the `CONTEXT.md` entries are already in place. | They were written in the planning session. |

## Facts (checked against `main` at `fee82f6` on 2026-11-28)

Paths below shorten `ops/scheduler/src/fabro_scheduler/` to `fs/`.

- F1. `/api/history` (`fs/app.py:655`) takes `sort`, `dir` and `limit` only. `DEFAULT_HISTORY_LIMIT = 200`
  (`fs/store.py:579`). `limit=all` has no cap. Rows are ordered `ORDER BY {column} {dir}, run_id {dir}`,
  by default `finished_at DESC` (`fs/store.py:837`). `_history_payload` (`fs/app.py:1619`) publishes
  `run_id, coder_pool, repo, issue_number, dispatched_at, finished_at, kind, reason, category,
  requeue_attempt, pr_lookup, pr_number, pr_url, merged, local_tokens, hosted_tokens,
  local_cost_usd_micros, hosted_cost_usd_micros`. The table also has `workflow, target_kind,
  had_pack, pack_run, precheck_verdict, had_orientation, task_sources` (`fs/store.py:258-266`).
- F2. `kind` is `succeeded | failed | dead | lost` (`fs/store.py:246`). A cancel is `failed` with
  reason `cancelled` (`fs/app.py:1497`). `target_kind` is `issue | pr | sharpen`.
- F3. `queue.rank` (`fs/queue.py:108`) builds four groups in order: an `override_rank`, then the
  `priority` label, then `waited > ceiling`, then the rest by `(repo_priority, number)`.
  `/api/queue` items (`_queue_item_payload`, `fs/app.py:1520`) carry no group.
- F4. `run_summary` columns (`fs/store.py:277-315` and the migration at `:544`): `run_id, status
  (ok|missing|error), attempts, summarized_at, terminal_node, path, refute, events, error,
  first_edit_ms, dispositions, task_validations, task_validation_unchecked,
  task_validation_untested, final_routes, post_iterations, loop_exhausted, task_sources,
  pre_review_arm, pre_review_verdict, first_round, task_plans, model_usage, model_usage_at`. JSON
  columns are TEXT from `json.dumps`. `run_task_reviews` (`fs/store.py:324`) has PK `(run_id, seq)`.
  `PATH_TAIL = 8` (`fs/summary.py:96`): `path` holds the last 8 edges as `"from>to"` strings.
- F5. The scheduler's `/health` (`fs/app.py:458`) returns `status`, `repos[]`, `coder_pools` (names),
  `github{configured, poll_seconds}`, `fabro{configured}`, `starvation_ceiling_seconds`,
  `peak_hours{…, in_block, override, blocking, until, next_block}`, `background{switch, jobs}` and
  `disk{gated, free_gb, …}|null`.
- F6. `/api/pools` items: `{coder_pool, drained, lease: null | {repo, issue_number, run_id,
  dispatched_at, target_kind}, box_host}`. `/api/box-health?hours=` takes 1..168 (default 24) and
  returns 400 outside that range.
- F7. `POST /api/pools/{p}/cancel` (`fs/app.py:1025`) returns `{"cancelled_run_id"}`. It answers 404 for
  an unknown pool, 409 for "no active lease", 503 without a fabro token, 409 when fabro says the run is
  over, and 502 on any other fabro error. Both 409s carry only a `detail` string. `/drain` and
  `/undrain` return `{"drained": bool}`. No route has auth (decision 16, `fs/app.py:15`).
- F8. `/api/scorecard` takes `from, to, days, format, repo`. `/api/scorecard/workflows` takes no
  `repo` (`fs/app.py:694`).
- F9. Fabro: `GET /runs/{id}` holds `lifecycle.status.kind`, `lifecycle.pending_control`,
  `timestamps.last_event_at`, `workflow.graph_name` and `repository.name`
  (`ops/fabro-run-status.sh:72-80`). `GET /runs/{id}/stages` returns `data[]` with `node_id, visit, status,
  started_at` (`fs/fabro.py:217`). `GET /runs/{id}/events?limit=1000&since_seq=N` returns
  `data[]` and `meta.has_more`, and an event's discriminator is `event`. `edge.selected` carries
  `properties.{from_node, to_node}` (`fs/summary.py:30`). A run's events are 5–25 MB. The scheduler
  stops at 200 pages (`fs/fabro.py:445`).
- F10. The precheck marker is `<!-- fabro:precheck verdict=$V body=$HASH main=$MAIN at=$AT
  run=$RUN$EXTRA -->`, where `EXTRA=' blocker=N'` is present only for `blocked`
  (`.fabro/workflows/issue-precheck/workflow.fabro:217`). The scheduler's parser is
  `fs/precheck.py:56`.
- F11. `fabro-io`: `rmcp = "=3.5.0"` with `server` and `transport-streamable-http-server`, `ureq 3.4` with no
  TLS, axum with `LocalSessionManager` (`ops/fabro-io/src/serve.rs:302`). It is built as static musl
  in `rust:1.98.1-trixie` (`ops/profile-images/build-images.sh:411`).
- F12. `ops/check.sh` step 7 runs `cargo test` in `ops/fabro-io` when `ops/fabro-io` or
  `.fabro/workflows/_io/schemas` differ from `origin/main` (`CHECK_CARGO=auto`). CI sets
  `CHECK_CARGO=always`. `deploy-host.sh`'s `step_scheduler` dies without `~/fabro/scheduler.env`. It
  rebuilds on an rsync change, on a stale stamp, on `COMPOSE_CHANGED=1` (set only by `step_compose`
  in the same invocation) or on `FORCE=1`. `step_verify` checks copies, the scheduler tree and stamp,
  and `/health`.
- F13. `CONTEXT.md` terms are `**Term**:` paragraphs under the one `## Language` heading, each ending
  in an `_Avoid_:` line. Retired terms are `**Term** *(retired)*:`.
  `skills/setup-repo-for-factory/data/labels.toml` is `[[label]]` tables of `name, color,
  description` (31 labels).
- F14. The scheduler serves six repositories (`ops/scheduler/repos.toml`).

## Contracts

### C1. Scheduler: `/api/history` filters and payload (task 01)

New query parameters, all optional, combined with AND:

| Param | Meaning | Bad value |
|---|---|---|
| `since` | `finished_at >= since` (ISO 8601, a date or a timestamp, UTC when no zone) | 400 |
| `until` | `finished_at < until` | 400 |
| `repo` | equals `repo` | — |
| `workflow` | equals `workflow` | — |
| `kind` | one of the four of F2 | 400 |
| `issue` | equals `issue_number` (integer) | 400 |
| `pr` | equals `pr_number` (integer) | 400 |
| `cursor` | `<finished_at>,<run_id>`: only rows after that key in the current order | 400 |

- `cursor` is legal only with the default sort (`finished_at`), and is 400 with any other `sort`.
  "After" means `(finished_at, run_id) < key` when descending and `> key` when ascending, matching
  F1's tie-break.
- Filters work in SQL with bound parameters, never string formatting.
- `_history_payload` adds `workflow`, `target_kind`, `precheck_verdict`, `had_pack` and
  `had_orientation`. A 0/1/NULL integer column is published as `true`/`false`/`null`, as `merged` is.
- The `/history` HTML page keeps working unchanged.

### C2. Scheduler: `GET /api/history/{run_id}` (task 01)

```json
{"history": <_history_payload row>,
 "summary": null | {<every run_summary column, JSON columns parsed>},
 "task_reviews": [<run_task_reviews rows ordered by seq, JSON columns parsed>]}
```

- No `run_history` row: 404 with `detail` `"run <id> has no run_history row; Run history holds
  released leased runs only"`.
- No `run_summary` row: `summary: null`. A `NULL` column stays `null`. Nothing is defaulted to `0`.
- A JSON TEXT column that fails to parse is published as `{"unparsed": "<text>"}`.
- A run id that is not 26 Crockford base32 characters: 400.

### C3. Scheduler: `rank_tier` (task 01)

- `queue.py` gains one function, `rank_tier(item, ceiling) -> str`, returning one of the O8 names.
- `rank` builds its four groups by calling it, so there is one definition.
- `_queue_item_payload` publishes `rank_tier`, which means the payload function takes the ceiling.
- A test pins each tier and the order `override, priority_label, past_ceiling, repo_priority`.

### C4. The crate

- `ops/factory-mcp/`, package and binary `factory-mcp`, edition 2024. `Cargo.lock` is tracked and
  every build is `--locked`.
- Pins match `fabro-io` where it has the same crate: `rmcp = "=3.5.0"` (`server`,
  `transport-streamable-http-server`), and its axum and tokio.
- The HTTP client is `ureq` at `fabro-io`'s version, with its `rustls` feature and the embedded
  webpki roots, so the image needs no CA bundle. Every call runs in `tokio::task::spawn_blocking`.
- Subcommands: `serve` (the default) and `healthcheck`.
- `serve` binds `0.0.0.0:$FACTORY_MCP_PORT`. MCP is at `/mcp` (streamable HTTP,
  `LocalSessionManager`) and `/health` is on the same port. Every other path gets 404.
- `healthcheck` GETs `http://127.0.0.1:$FACTORY_MCP_PORT/health` with a 3 s timeout and exits 0
  on `200` with `status == "ok"`, or 1 otherwise.

### C5. Auth

- Every request to `/mcp` must carry `Authorization: Bearer <FACTORY_MCP_TOKEN>`, compared in
  constant time (`subtle` or equivalent). A missing or wrong token gets `401` with
  `WWW-Authenticate: Bearer` and an empty body, before rmcp sees the request.
- An empty or unset `FACTORY_MCP_TOKEN`, `FABRO_API_TOKEN` or `GITHUB_TOKEN` fails startup with
  exit 2 and names the variable, but never its value.
- `/health` needs no token and returns exactly `{"status":"ok","version":"<crate version>"}`.
- **No token in a log or a response.** Log one line per tool call: tool, outcome code (`ok` or the
  error code), result bytes, ms. Never log headers, bodies or upstream URLs with their query.

### C6. Inputs

Each string input is checked before any URL is built. Path segments are also percent-encoded.

| Input | Rule |
|---|---|
| `run_id` | `^[0-9A-HJKMNP-TV-Z]{26}$` |
| `repo` | `^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$`, and the name is not `.` or `..` |
| `issue`, `pr` | an integer from 1 to 1,000,000,000 |
| `since`, `until`, `from`, `to` | `YYYY-MM-DD` or RFC 3339 |
| `workflow` | `^[a-z0-9-]{1,40}$` |
| `outcome` | `succeeded`, `failed`, `dead` or `lost` |
| `labels` | at most 10, each `^[A-Za-z0-9:._ -]{1,50}$` |
| `cursor` | an RFC 3339 timestamp, a comma, then a `run_id` |
| `pool` | one of `coder_pools` in the scheduler's `/health` (read per call) |
| `section` | `packages`, `labels`, `terms` or `adrs` |
| `limit`, `hours` | an integer inside the tool's stated range |

A failed rule is `bad_argument` and reaches no upstream.

### C7. Configuration

All configuration comes from the environment. Secrets come from `env_file`, and the rest from compose
`environment:` lines.

| Variable | Default | Where |
|---|---|---|
| `FACTORY_MCP_TOKEN` | none (required) | `factory-mcp.env` |
| `FABRO_API_TOKEN` | none (required) | `factory-mcp.env` |
| `GITHUB_TOKEN` | none (required) | `factory-mcp.env` |
| `FACTORY_MCP_PORT` | `32281` | compose |
| `FACTORY_MCP_READONLY` | `0` | compose |
| `FACTORY_MCP_FABRO_URL` | `http://10.10.0.32:32276/api/v1` | compose |
| `FACTORY_MCP_SCHEDULER_URL` | `http://10.10.0.32:32280` | compose |

`FACTORY_MCP_READONLY` accepts `0` or `1`. Any other value fails startup.

### C8. Results and the cap

- A result is one text content item holding compact JSON (no pretty-printing), **at most 8192 bytes**.
  The byte cap wins over any row cap.
- A list that does not fit is cut at the last whole item that fits, and the result carries
  `"truncated": {"shown": <n>, "total": <m or null>, "next": {<the arguments of the next call>}}`.
  When no next call can continue the list, `next` is replaced by `"see": "<the skill's raw recipe name>"`.
- An object that does not fit drops its fields in the tool's stated order and lists them in
  `"truncated": {"omitted": [<field names>], "see": "…"}`.
- One helper owns the cap. Each tool hands it its items or its fields in priority order, and no
  tool measures bytes itself.
- **Never zero for missing.** A field the upstream did not send is absent or `null` in the
  result, never `0`, `false` or `""`.

### C9. Errors

- A failure is a tool result with `is_error: true` and text
  `{"error":"<code>","message":"<one sentence that names the fix>"}`.
- Codes: `not_found`, `bad_argument`, `conflict`, `upstream_unavailable`, `read_only`.
- **The server never answers a tool call with a JSON-RPC error**, because a protocol error ends
  the client's session (`fabro-io`'s rule).
- **Upstream shape.** A response that lacks a field the tool reads is `upstream_unavailable`, and
  the message names the route and the field. Parse into structs that require the fields the tool
  uses and ignore the rest.
- **Timeouts.** Each upstream call times out after 10 s. A tool that pages (`get_run_routing`,
  `get_precheck`) also has a 60 s total deadline. Either is `upstream_unavailable`.
- **Degradation.** Each tool needs only its own upstreams. With the scheduler down, `get_run` for a
  run fabro has still answers, with `"history": "upstream_unavailable"` in the result.

### C10. Tool contracts

Ranges are inclusive. "Default" applies when the input is absent.

The coverage sentence below is `COVERAGE`. `list_runs` and `get_run` put it in their tool
descriptions, and `list_runs` repeats it in its result:

> Run history holds released Coder leases only: the backlog, ralph and ralph-v2 issue runs and
> issue-sharpen leases. Automation-fired, background and hand-fired runs have no row.

(Task 12's review dropped "the pr-review runs the scheduler leases": the PR doctor, the one path
that leased a `pr-review` run, was removed in e193cbf, and `run_history` has no `pr-review` row.)

**`get_factory_map`** — inputs `section?`, `term?`. No upstream.
- No `section` returns `{"sections": [{name, one line}]}`.
- `packages`: `[{name, does, fired_by}]`.
- `labels`: `[{name, description}]`.
- `terms`: `[names]`, the retired terms marked `(retired)`.
- `adrs`: `[{number, title}]`.
- `term` (only with `section=terms`) returns that one entry in full, matched case-insensitively.
  An unknown term is `not_found`. `term` without `section=terms` is `bad_argument`.
- Each section must fit the cap whole. Task 04's test enforces that.

**`list_runs`** — inputs `since` (required), `until?`, `repo?`, `workflow?`, `outcome?`, `issue?`,
`pr?`, `limit?` (1–50, default 20), `cursor?`.
- Calls `/api/history` with C1's filters and `limit = limit + 1`, which tells it whether more rows exist.
- Returns `{"coverage": COVERAGE, "runs": [...]}`. Each row has `run_id, repo, issue_number,
  pr_number, workflow, target_kind, coder_pool, dispatched_at, finished_at, outcome, reason,
  category, requeue_attempt, pr_lookup, merged, precheck_verdict, had_pack, had_orientation,
  local_tokens, hosted_tokens, local_cost_usd_micros, hosted_cost_usd_micros`.
- `pr_url` is dropped, because it follows from repo and PR.
- `truncated.next` is the same arguments with `cursor` set to the last row's
  `finished_at,run_id`.

**`get_run`** — input `run_id`.
1. GET `/api/history/{run_id}`. On 200 the result is `{"source": "run_history", "history": <row as
   in list_runs>, "summary": …, "task_reviews": […]}`.
   - When `summary` is `null`, the result says `"summary": null, "note": "not summarized yet"`.
   - When `summary.status` is not `ok`, it carries `status` and `error` only.
   - Otherwise it carries the summary fields `status, terminal_node, refute, task_validations,
     dispositions, final_routes, post_iterations, loop_exhausted, task_sources, pre_review_arm,
     pre_review_verdict, first_round, task_plans`.
   - Cap order (dropped first): `task_reviews`, `task_plans`, `task_validations`, `first_round`,
     `dispositions`, `final_routes`, `refute`.
2. On 404 (or scheduler unreachable) GET fabro `/runs/{run_id}` and `/runs/{run_id}/stages`.
   - The result is `{"source": "fabro", "status": lifecycle.status.kind, "reason",
     "error", "pending_control" (only when non-null), "workflow", "repository",
     "last_event_age_s", "stage": {node_id, visit, status, started_at}}`.
   - `stage` is the newest stage with status `running`, else the newest stage.
3. Neither source has the run: `not_found`, and the message carries `COVERAGE`.

**`get_run_routing`** — inputs `run_id`, `limit?` (1–200, default 40).
- Streams fabro's event pages (F9) and keeps `edge.selected` only:
  `{seq, ts, from, to, why}`. `why` is the selection reason from the event's properties, under
  the key a real recording shows (C13). **If a recorded `edge.selected` has no reason field,
  stop and report**, and do not invent one.
- Returns the last `limit` edges and `total_edges`.
- When fabro answers 404, it falls back to `/api/history/{run_id}` `summary.path` and returns
  `{"source": "run_summary", "edges": ["from>to", …], "note": "the last 8 edges only (PATH_TAIL)"}`.
- Neither source: `not_found`.

**`get_scorecard`** — inputs `from?`, `to?`, `repo?`, `by_workflow?` (bool).
- Calls `/api/scorecard` or `/api/scorecard/workflows`. `by_workflow` with `repo` is
  `bad_argument` (F8).
- Keeps the scorecard's own key names for merges, merge rate, held by reason, rework, failovers,
  minutes, and the hosted against local tokens and cost. Drops per-run lists.
- Task 07 lists the exact kept keys from the recording in a test.

**`get_queue`** — no inputs.
- Returns `{"count", "items": [{repo, number, title (≤ 80 chars), labels, rank_tier,
  waited_seconds, override_rank, repo_priority}]}` in dispatch order.
- `rank_tier` is passed through as published, never derived.

**`get_pools`** — input `hours?` (1–168, default 24).
- From `/api/pools` it returns `{"boxes": [{"host": box_host, "pools": [{pool, drained, lease}]}]}`,
  grouped by `box_host` with sorted pools. A pool with a `null` `box_host` is in a group with
  `"host": null`.
- From `/api/box-health?hours=` it adds `"box_health"`: the route's object with `window`, `runs`,
  `visits`, `failovers`, `failover_rate`, `reviews`, `reviews_missed` and `miss_rate`.
- It returns no claim waits, cancellations or overlaps. Its description names
  `ops/fabro-box-claims.py` for those.

**`get_scheduler`** — no inputs.
- From `/health` it returns `status, disk, peak_hours, github.configured, fabro.configured,
  background{switch, jobs}, coder_pools, starvation_ceiling_seconds, repos[{name, priority,
  enabled}]`.
- From `/api/background/calibration` it adds `calibration{matrix, counts, ready_unproductive}`.
- A failed calibration read leaves the rest and sets `"calibration": "upstream_unavailable"`.

**`list_issues`** — inputs `repo` (required), `labels?`, `state?` (`open` (default), `closed`,
`all`), `limit?` (1–50, default 30).
- Calls GitHub `GET /repos/{repo}/issues` and drops pull requests.
- Each item is `{number, title (≤ 100 chars), labels, split_parent, held, precheck}`.
  - `split_parent` is whether the issue carries `agent-split`.
  - `held` is `"child"` (`agent-held`), `"remainder"` (`agent-remainder`) or `null`.
  - `precheck` is its `precheck-*` label or `null`.
- `held_count: {child, remainder}` comes from two `GET /search/issues` calls (`repo:X is:issue
  is:open label:agent-held`, the same with `label:agent-remainder`), as `total_count`. It counts the
  repository's open issues, not this page's.

**`get_precheck`** — inputs `repo` and `issue`, or neither. One without the other is `bad_argument`.
- With both:
  - It pages the issue's comments and takes the newest whose body starts with
    `<!-- fabro:precheck ` (F10).
  - It returns `{verdict, body_hash, main, at, run, blocker?, label, evidence}`. `label` is the
    issue's current `precheck-*` label or `null`. `evidence` is the comment body after the marker
    line, cut to fit.
  - No such comment: `not_found`.
- With neither, it calls `/api/background/calibration` and returns `{matrix, counts, verdicts,
  ready_unproductive, rows}`, with `rows` newest first, cut by the cap. `see` points to the raw recipe.

**`cancel_run`** — input `run_id`.
1. `read_only` if the switch is on.
2. It finds the pool whose `lease.run_id` equals `run_id` in `/api/pools`. None: `not_found`,
   "run X holds no lease; cancel_run reaches leased runs only".
3. It POSTs `/api/pools/{pool}/cancel`. It never calls fabro's cancel.
4. On 200 it compares `cancelled_run_id` with `run_id`. A different id is `conflict`, and the
   message names the run that was cancelled.
5. A 409 is `conflict` with the scheduler's `detail` quoted. A 404 is `bad_argument`. A 502 or
   503 is `upstream_unavailable` with the `detail` quoted.
6. Success returns `{cancelled_run_id, pool, expect}`. `expect` is: "the release poll frees the
   pool; the run's Run history row will read outcome failed, reason cancelled".

**`set_pool_drain`** — inputs `pool`, `drained` (bool).
1. `read_only` if the switch is on.
2. It validates `pool` (C6), then POSTs `/api/pools/{pool}/drain` or `/undrain`.
3. It returns `{pool, drained}` from the response.

### C11. The catalogue (task 04)

- `ops/factory-mcp/packages.toml` is hand-written. It has one `[[package]]` per directory in
  `.fabro/workflows/` that does not start with `_`, each with `name`, `does` (one line) and
  `fired_by`. `fired_by` is one of `scheduler`, `automation`, `schedule`, `background`,
  `sharpen-queue` and `hand`, a list when more than one applies.
- `ops/factory-mcp/catalogue.py` (python3.11, stdlib only) has two subcommands: `generate`, which
  writes `catalogue.json`, and `check`, which regenerates in memory and exits 1 on a difference or
  on a package directory with no row (or a row with no directory). It reads:
  - `packages.toml`
  - `labels.toml` (`name`, `description`)
  - `CONTEXT.md` (F13: each term's name, its full text, and whether it is retired)
  - `docs/adr/*.md` (the number from the file name, the title from the first `# ` line)
- `catalogue.json` is sorted and stable: `json.dumps(…, indent=1, sort_keys=True,
  ensure_ascii=False)` plus a final newline. The crate embeds it with `include_str!`.

### C12. Deployment (task 03)

`ops/docker-compose.yaml` gains:

```yaml
  factory-mcp:
    image: fabro-factory-mcp:local
    build:
      context: ./factory-mcp
    container_name: fabro-factory-mcp
    restart: unless-stopped
    ports:
      - "${FACTORY_MCP_PORT:-32281}:${FACTORY_MCP_PORT:-32281}"
    env_file:
      - path: factory-mcp.env
        required: true
    environment:
      FACTORY_MCP_PORT: "${FACTORY_MCP_PORT:-32281}"
      FACTORY_MCP_READONLY: "${FACTORY_MCP_READONLY:-0}"
      FACTORY_MCP_FABRO_URL: "${FACTORY_MCP_FABRO_URL:-http://10.10.0.32:32276/api/v1}"
      FACTORY_MCP_SCHEDULER_URL: "${FACTORY_MCP_SCHEDULER_URL:-http://10.10.0.32:32280}"
    healthcheck:
      test: ["CMD", "factory-mcp", "healthcheck"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 5s
```

- **Image.** `ops/factory-mcp/Dockerfile` has two stages:
  - Builder: `rust:1.98.1-trixie`, `musl-tools`, target `x86_64-unknown-linux-musl`, and
    `cargo build --release --locked`, with BuildKit cache mounts for the registry and `target`.
  - Final: `FROM scratch`, the binary at `/usr/local/bin/factory-mcp`, `USER 65532:65532`,
    `ENTRYPOINT ["factory-mcp"]` and `CMD ["serve"]`.
  - `.dockerignore` excludes `target/`.
- **Deploy step.** `deploy-host.sh` gains `step_mcp`, modelled on `step_scheduler`:
  - It dies when `~/fabro/factory-mcp.env` is missing, naming the `ops/README.md` section that
    creates it.
  - It rsyncs `ops/factory-mcp/` to `~/fabro/factory-mcp/` with `target` excluded.
  - It rebuilds on an rsync change, a stamp other than `tree_id ops/factory-mcp`,
    `COMPOSE_CHANGED=1` or `FORCE=1`. The rebuild is
    `docker compose up -d --build --no-deps factory-mcp`.
  - It polls `http://10.10.0.32:${FACTORY_MCP_PORT:-32281}/health` for 60 s, then writes the stamp.
- **`all`** runs `mcp` after `scheduler`. The Makefile gains `deploy-mcp: $(DEPLOY) mcp`.
- **`step_verify`** gains the tree check (an rsync dry run), the stamp check and the `/health` check,
  each with the existing `ok`/`DIFF`/`STALE`/`FAIL` wording.
- **`ops/factory-mcp/smoke.py`** (python3.11, stdlib only): `smoke.py <base_url> <token_file>`.
  1. It checks that `/health` is `ok`.
  2. It checks that `/mcp` with no token is `401`.
  3. With the token it runs the MCP `initialize`, `notifications/initialized`, `tools/list`
     (expecting the 12 names) and `tools/call get_factory_map` with no arguments.
  4. It exits 0 only when every step passes, and it never prints the token.
- **`ops/check-host.sh`** gains one step that runs
  `smoke.py http://10.10.0.32:32281 ~/.fabro-deploy/factory-mcp.token`. A missing token file is a
  FAIL that names the file.

### C13. Fixtures and recording

- Fixtures live in `ops/factory-mcp/tests/fixtures/{scheduler,fabro,github}/<route>-<case>.json`.
  Each is one real response shape, trimmed to 1–3 array items.
- **Anonymized** (O2):
  - Repositories become `owner/repo-a`, `owner/repo-b` and so on.
  - Issue and PR titles become `Title A`, comment bodies `Body A`, and logins `user-a`.
  - URLs are rewritten to match.
  - Run ids, timestamps, node names, labels and numbers stay as recorded.
- A cargo test, `fixtures_are_anonymous`, fails when any fixture file contains:
  - a repository name from `ops/scheduler/repos.toml`, checked on the part after `/`,
    case-insensitively
  - `ghp_`, `github_pat_`, `gho_` or `Bearer `
  - `discord.com/api/webhooks`
- **Recording** (the only host contact in tasks 01–11, all read-only):
  - **Scheduler:** `curl -s http://10.10.0.32:32280/<route>` from the Mac. Never a POST.
  - **Fabro:** one remote command per recording, so the token never leaves the host:
    `ssh andrew@10.10.0.32 'curl -s -H "Authorization: Bearer $(docker exec fabro-fabro-1 cat /storage/server.dev-token)" "http://127.0.0.1:32276/api/v1/runs/<id>/<route>"'`.
    Use `limit=50` for events. Never `/sandbox/file`.
  - **GitHub:** `gh api` from the Mac, GET only.
  - Write raw recordings to `$TMPDIR`. Only the trimmed, anonymized file enters the repository.
- The three task-01 shapes (`/api/history` with the new fields, `/api/history/{run_id}` and
  `/api/queue` with `rank_tier`) are not live until task 12. Task 01 writes them from its own test
  client's responses, with synthetic data.

## Tasks

| # | File | What | Needs |
|---|---|---|---|
| 01 | `01-scheduler-routes.md` | C1, C2, C3 in the scheduler, with tests and three fixtures | — |
| 02 | `02-crate-skeleton.md` | The crate: C4, C5, C6, C7, C8 and C9 helpers, the fixture gate, the cargo gate in `make check` | — |
| 03 | `03-compose-and-deploy.md` | C12: Dockerfile, compose, `step_mcp`, `deploy-mcp`, verify, `smoke.py`, check-host | 02 |
| 04 | `04-catalogue.md` | C11 and `get_factory_map` | 02 |
| 05 | `05-history-tools.md` | `list_runs`, the `run_history` half of `get_run` | 01, 02 |
| 06 | `06-fabro-tools.md` | the fabro half of `get_run`, `get_run_routing` | 05 |
| 07 | `07-scheduler-tools.md` | `get_queue`, `get_pools`, `get_scheduler`, `get_scorecard` | 01, 02 |
| 08 | `08-github-tools.md` | `list_issues`, `get_precheck` | 02 |
| 09 | `09-write-tools.md` | `cancel_run`, `set_pool_drain`, the read-only switch | 07 |
| 10 | `10-skill.md` | `skills/factory-ops/SKILL.md` | 04–09 |
| 11 | `11-docs.md` | invariants file, doc rows, the end-of-build check | 01–10 |
| 12 | `12-review-deploy.md` | Reviewer and operator: review, push, deploy, live checks, ADR accepted | 11 |

Work them in numeric order. Each of 01–11 ends with `make check` green and one local commit.
`relay-prompt.md` runs 01–11 as a subagent relay, with a fresh builder and then a fresh reviewer
for each task.
