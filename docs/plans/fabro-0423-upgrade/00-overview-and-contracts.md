# Fabro upgrade 0.362 → 0.423 (the Petri line): overview and contracts

**Status: planned 2026-11-29. Nothing is built or deployed.** The host runs
`0.362.0-nightly.0`. The operator was away while this was planned. On 2026-11-29 the operator
answered the open questions, and the decisions below record those answers.

**Read this file first.** Every task in this folder assumes the findings, contracts and rules in
this file. If a task and this file disagree, this file is correct. Stop and report the conflict.

**When you write or change a `.fabro` file or a `workflow.toml`, invoke the `/fabro-workflow`
skill first.** That skill describes fabro 0.362. On 0.423 the DOT language belongs to Petri, and
`crates/attractor/FORMAT.md` in the Petri repository is the source of truth (F1). Where the skill
and Petri disagree, Petri is correct.

This series moves the fabro server on `10.10.0.32` from **`0.362.0-nightly.0`** (`a192bce`,
2026-09-20) to **`0.423.0-nightly.0`** (`526d61b`, 2026-11-20). It is step 2 of
`docs/factory-roadmap/B8-fabro-upgrades.md`. That record predicted most of what follows. The
jump is 24 nightlies and 494 upstream commits. Between them, fabro replaced its own workflow
engine with **Petri** (`lithoscomputer/petri`, pinned at `aaa924fbd620` in 0.423's
`Cargo.lock`). Petri's event log replaced fabro's run event log. Upstream `main` has had no
commit since the 0.423 tag (checked 2026-11-29), because of a declared `sandbox-driver`
freeze, so no newer release is waiting.

## How this plan was researched (so a task knows what is proven)

| Source | What it gave |
|---|---|
| `gh release view` of all 24 nightlies 0.370–0.423 | the change list (thin) |
| fabro source, `git diff v0.362.0-nightly.0 v0.423.0-nightly.0` | the OpenAPI spec diff, the SQL migrations, the public docs diff |
| Petri source at `aaa924f`: `crates/attractor/FORMAT.md`, `LINTS.md`, `crates/core/execution/EVENTS.md`, `HOOKS.md`, `crates/fabro/FORMAT.md`, `HANDOFF.md`, `MIGRATION.md`, the local hook service (`crates/attractor/steps/src/hooks/`) | the language, the event contract (version 6), the hook mapping |
| the 0.423 and 0.362 `aarch64-apple-darwin` release binaries (checksums verified), run on the Mac | `fabro validate` of all sixteen packages on both versions |
| a throwaway **local** 0.423 server on the Mac (scratch storage, `local` sandbox provider, dev-token auth, port 39998), with two command-only probe workflows and `--dry-run` admissions of the real packages | the run stream, hook contexts and environment, the edge-override rule, variables, inputs, admission of the importing packages |

A finding marked **verified** was observed on a 0.423 binary. A finding marked **source** was
read from code or docs and was not executed. A finding marked **unverified** is open, and task 01
must answer it on the host with the Docker provider. The local probes used the `local` provider.
Docker can differ (sandbox paths, container names, environment).

## Proposed operator decisions

| # | Decision |
|---|---|
| D1 | Target is exactly `0.423.0-nightly.0`, image `ghcr.io/fabro-sh/fabro:0.423.0-nightly.0`. Task 01 verifies that the tag exists. Not `nightly`, not upstream `main`. |
| D2 | **Push-forward**, as in `docs/fabro-upgrade/`. Runs can break for a short time. Roll back only for a fabro bug that makes 0.423 unable to run any workflow, with no fix in configuration or in this repo. |
| D3 | **Ship every change that is valid on both versions before cutover** (tasks 02–08). Readers of fabro's API detect the shape they receive (contract C1) and work on 0.362 and 0.423. Cutover day is then a version bump plus a small set of 0.423-only commits (task 11). This is the biggest change from the last series, and its reason is the size of the API change (F12). |
| D4 | Fabro's old run events are **not kept**. The 0.423 migration drops them, with no conversion (F15). Fabro keeps its `runs` rows. Before cutover, the scheduler must have summarized every finished run (task 10, precondition), because nothing can re-read those events afterwards. |
| D5 | **Auto-merge stays on** through the cutover and the canary watch, as in the last series (operator, 2026-11-29). Do not touch `FABRO_AUTO_MERGE` or the per-repository switches. The canary watch (task 12) compares each canary's route with a 0.362 run, because the routing engine changed (F1, F10). |
| D6 | **Nothing is posted upstream** (operator, 2026-11-29). The bugs are written up for the operator's review in `upstream-bugs.md`, and nobody files them. This plan works around each one in this repo. |
| D7 | The **ralph-v2 trial** (share 50 since 2026-11-28T02:40:58Z) and the open measurement windows (#92 hygiene read due 2026-12-08, ADR 0036 box session bounds) are **split at the cutover moment**. `ops/fabro-change-compare.py` takes the cutover time as its change moment. Runs on both engines are never pooled (operator, 2026-11-29). |
| D10 | The scratch fabro on the host (task 01) is approved: `127.0.0.1:32290`, the Docker socket mounted, test agent stages on the `coders-a-bg` row while the background lane is idle, no GitHub token (operator, 2026-11-29). |
| D11 | If task 01 finds no run-id source in a Docker sandbox, the five background packages enable `[run.run_branch] enabled = true, push = false` (task 04 step 6). Approved (operator, 2026-11-29). |
| D12 | The `fabro parse` parity step of ADR 0019 D2 is **replaced** by a node and edge count check (task 07 step 3). Approved (operator, 2026-11-29). |
| D13 | Updating the `/fabro-workflow` skill for 0.423 is **separate work**, outside this series (operator, 2026-11-29). |
| D8 | The scheduler's background lane (`SCHEDULER_BACKGROUND`) is **off** from the cutover until the first coder canaries pass, then on again. |
| D9 | An LLM executes every task, host steps included. Backups are taken exactly as task 09 writes them. |

## Findings

### The engine and the language

| # | Finding | Status |
|---|---|---|
| F1 | Every run is a Petri run. 0.423 deleted fabro's DOT parser, condition grammar, validator rules, routing and handlers (`lib/components/fabro-graphviz`, `fabro-validate`, most of `fabro-workflow`). Petri's Attractor frontend lowers our `.fabro` files, and `crates/attractor/FORMAT.md` defines them. `LINTS.md` maps each of fabro's 38 validator rules to a Petri code. | source |
| F2 | **All sixteen packages validate on 0.423 with node and edge counts equal to the `AGENTS.md` baselines** (Backlog 84/209, Ralph 59/155, RalphV2 68/176, PrReview 39/87, Dependabot 51/115, ArchReview 24/54, IssueTriage 16/36, IssueSharpen 18/35, MergeQueue 8/10, Scout 9/11, BoxNoop 4/3, IssuePrecheck 8/11, ContextPack 8/11, PrecheckCalibration 7/9, FlakyInvestigation 8/11, RepoOrientation 8/11). This holds only under the conditions in F3 and F5. No graph uses an attribute that Petri refuses. | verified |
| F3 | `fabro validate` fails every `@file` reference inside an imported graph unless the **current directory is the package directory**. Relative and absolute paths from any other directory fail the same way (`attractor.file_not_found`), and the reported node count drops (Backlog 55 instead of 84). `ops/check-host.sh` must `cd` into each package (contract C6). | verified |
| F4 | **Blocker: the server refuses to admit the five importing packages.** `backlog`, `pr-review` and `dependabot` import `_shared/review-merge/`. `issue-triage` and `arch-review` import `_shared/triage/`. Run creation fails with `run intent could not be compiled: … attractor.file_not_found: node review_merge.standards prompt refers to @../_shared/review-merge/prompts/standards.md.j2 … cannot be read`. Cause: Petri rewrites an `@file` reference inside an import relative to the *root* file (`imports.rs`, `relocate_file_references`), which gives `@../_shared/…`. Fabro's workflow file map forbids parent segments, which `workflow_version.py`'s docstring already records. **Workaround verified:** a copy of the shared phase inside the package, imported as `shared/review-merge/review-merge.fabro`, compiles on the 0.423 server and validates on 0.362 (contract C3, task 02). | verified |
| F5 | `{{ vars.* }}` in `[run.environment.env]` is an **error** under `fabro validate` when no server variable binds it (`unsupported.template.unbound_input`). The server binds variables: a value set with `fabro variable set` reached the command's environment. An offline or container validate must stub the variables (contract C6). | verified |
| F6 | An unbound `{{ inputs.* }}` is a **warning** under `fabro validate` with no inputs (`attractor.unbound_input`). At **run creation** it is an error: `could not create run … unsupported.template.unbound_input`. On 0.362 such a run started, and a fire without `coder_pool` claimed nothing. On 0.423 it is refused before it exists. The deliberate warnings in `AGENTS.md` keep their reason, but their text and the baselines' warning names change (task 12). | verified |
| F7 | Petri refuses unknown graph, node and edge attributes (`attractor.unknown_attribute`), outside the `x.` namespace. A loop node gets a hard cap of 500 firings when it sets no `max_visits` (the `info.budget.default` note on nine packages). The circuit breaker default is 3 (we set `loop_restart_signature_limit` to 20 and 100). The stall watchdog default is 30 minutes. `outcome=` accepts only the four outcomes. All our graphs already comply. | verified (validate) and source |
| F8 | Command-node `max_retries` behaviour is unchanged: a non-zero exit is never retried, on 0.362 (`handler/command.rs`, `retry_requested: false`) or on 0.423. All 54 `max_retries` attributes in our graphs are on agent nodes. | verified |

### Hooks and run identity

| # | Finding | Status |
|---|---|---|
| F9 | **`checkpoint_saved` hooks never run** (a fabro regression, `upstream-bugs.md` #3) (`fabro.hooks.checkpoint_saved`: "Petri does not write checkpoints, so this hook never runs"). Fabro still records checkpoint records and commits. Affected: the five Discord report hooks (`discord-complete`, `-merged`, `-queued`, `-blocked`, `-needs-human`) in `backlog`, and their copies in `ralph`, `ralph-v2`, `pr-review` and `dependabot`. Every PR-opened, merged, held and needs-human Discord notice stops at cutover unless task 08 moves them. | verified |
| F10 | **An `edge_selected` override works only toward the target of an existing edge out of the node.** Otherwise Petri ignores it with a warning (`edge_selected hook named X, which is not a target of Y; the override is ignored`, `hooks/mod.rs`). The #93 `stage-end` re-run overrides back to the same node. **None of its 30 listed stages has a self-edge**, so the #93 protection would stop with no error. A probe proved that a conditional self-edge whose condition never holds makes the override work (contract C4, task 03). | verified |
| F11 | **`FABRO_RUN_ID` and the hook context's `run_id` are the string `petri`, not the run's ULID**, in host and sandbox hooks. The value is the run directory's base name (`<run_dir>/petri`, `petri_worker.rs:256`). In command nodes, `FABRO_RUN_ID` is unset, and `stdin_source="context.internal.run_id"` also reads `petri`. The workspace's branch is `fabro/run/<ULID>` when `[run.run_branch] enabled = true`. Affected: the `*-run-id` hooks of five background packages (their marker comments would carry `run=petri`, and `pack.py` and `flaky.py` match a marker's run against the job's run), `discord-notify.sh` (its API lookups and links), and `fabro-io box-claim`'s `run=` source (it uses its own id only to exclude itself, so its decisions stay correct). Contract C2, task 04. | verified (local provider), Docker unverified |
| F12 | Host hooks (`sandbox = false`) receive the context on **stdin only**. `FABRO_HOOK_CONTEXT` is unset for them. Sandbox hooks get `FABRO_HOOK_CONTEXT`, a JSON file in the workspace. The context keeps fabro's field names: `event`, `run_id`, `workflow_name`, `cwd`, `node_id`, `node_label`, `handler_type`, `status`, `edge_from`, `edge_to`, `edge_label`, `failure_reason`, `attempt`, `max_attempts`, `tool_name`, `tool_input`, `tool_call_id`, `tool_output`, `error_message`. Matchers still test `node_id`, `handler_type`, `edge_from` and `edge_to`. Hook mapping (`HOOKS.md`): `stage_start` runs before every attempt, `stage_complete` and `stage_failed` run after the visit's final outcome, `edge_selected` runs at the route decision, `run_complete` and `run_failed` run at the run's end. Commands and hooks get `GIT_AUTHOR_*` and `GIT_COMMITTER_*`, which default to `Fabro <noreply@fabro.sh>` without `[run.git.author]`. | verified |

### The API and the data

| # | Finding | Status |
|---|---|---|
| F13 | **`GET /runs/{id}/events` is now the run stream** (`PaginatedRunStreamList`). The parameters are `after` (the last `stream_seq` seen, exclusive, `0` first) and `limit`. `order`, `since_seq` and `before_seq` are gone, so **no reader can fetch the tail first**. Each item is `{run_id, stream_seq, kind: petri\|platform, id, recorded_at (ms), item}`, and the page carries `event_contract_version` (6) and `meta.has_more`. **No fabro event name survives**: `stage.started`, `stage.completed`, `stage.failed`, `edge.selected`, `run.completed`, `run.failed` and every `agent.*` name are gone. Contract C1 maps each one we read. | verified |
| F14 | In the stream, a stage's `context_updates` are in `item.record.body.outcome.context_updates` of a `step.finished` record. A routing decision is a `route.applied` record: `subject.node.name` is the source, `derived.target.name` the target, and `subject.node.meta.edges[<edge id>].condition` the condition. A failure is `outcome.status.failure.{message, class}`, with classes such as `exit_status:3`. **No fabro failure `category` (`transient_infra`, `deterministic`) appeared on a command failure.** Platform items include `run.created`, `run.lifecycle` (`status.kind`, `status.reason`), `run.branch`, `git.identity`, `checkpoint`, `run.diff`. | verified (commands), agent stages unverified |
| F15 | `GET /runs/{id}/state` **no longer carries the run context**. A checkpoint is `{timestamp, current_node, git_commit_sha}`, without `context_values`. `discord-notify.sh` reads `issue_number`, `pr_url`, `triage_questions` and the summaries from `/state`, so every enrichment would be empty. It is the only reader of `/state`. | verified |
| F16 | Unchanged in the OpenAPI spec and observed in the probe: `GET /runs/{id}` (`lifecycle.status.{kind, reason}`, `labels`, `repository`), `GET /runs/{id}/stages` (`node_id`, `visit`, `status`, `handler`, `usage`, `wall_time_ms`, `started_at`), `/usage`, `/sandbox/file`, `POST /workflow-versions`, `POST /runs`, `/start`, `/cancel`, `GET /runs` with its filters. Removed: `/runs/{id}/checkpoint`, `/runs/{id}/events/{seq}`, `/runs/{id}/stages/{stageId}/events`. `RunSpec.graph` is now a typed `RunGraph`. New: `/runs/{id}/petri/*`, `/runs/{id}/artifacts/*`. | verified and source |
| F17 | Migration `2026091803_drop_run_events.sql` **drops `run_events`** and rebuilds `runs` (rows kept). Before a schema upgrade, fabro writes `fabro.sqlite3.pre-migration.bak` beside the database. Whether a 0.362 run's `GET /runs/{id}` and `/stages` still answer after the migration is unverified (task 09). | source |
| F18 | At startup, `[server.slatedb]` is removed from the overlay, with a backup `settings.toml.server-slatedb-migration.bak` and a warning. This was seen on a copy of `ops/settings.toml.example`, which then validated with no catalog error. `[run.prepare]` is removed (we do not use it). | verified |
| F19 | `fabro parse` is gone. `ops/check-host.sh`'s parity step (ADR 0019 D2) has nothing to compare against. `fabro validate --json` prints `{workflow_name, nodes, edges, valid, diagnostics[{rule, severity, message, node_id, …}]}`. `fabro events -p` prints Petri progress, with node ids rather than labels in its `▶` lines (`ops/fabro-run-status.sh` greps labels). New CLI commands: `retry`, `timeline`, `rewind`, `fork`. | verified |
| F20 | A checkpoint commit is still made when a stage changed nothing (a new SHA at every stage, `diff_summary` 0 files). Dead end #10 holds. | verified |
| F21 | A run whose failing node routes to `exit` (by `outcome=failed` or an unconditional edge) ended `succeeded / completed`. 0.362's behaviour for the same graph was not compared. | verified on 0.423 only |
| F22 | Petri's agent permission levels (`permissions="read-only"`) cannot be used on our agent stages: MCP tools need `full` (`docs/agent-permissions.md` in Petri), and every agent stage uses the `io` server's `submit`. | source |

### Unverified (task 01 answers each on the host, with Docker)

| # | Question |
|---|---|
| U1 | In a Docker sandbox and in the server container, where can a hook or a command read the real run ULID? Candidates: the hook context `cwd`, `$PWD`, the workspace branch, the container's name or labels. |
| U2 | The stream items of an **agent** stage: the Pebble backend events under `step.progress.recorded` (tool calls with their arguments, LLM requests, failover, warnings, loop detection), and the stage's usage. `summary.py`, `fabro-agent-tools.py` and `iterate-attempts.py` read the fabro equivalents today. |
| U3 | Does the `io` MCP server (`[run.agent.mcps.io]`, `type = "sandbox"`) start and serve `inputs` and `submit` under 0.423's Pebble? What `tool_name` does a `pre_tool_use` hook see for `submit`, `shell` and `read_file` (`fabro-io deadline`, `guard`, `git-guard` key on it)? |
| U4 | Where do the requeue facts live: the lifecycle `reason` for a fabro restart (`terminated`) and an operator cancel (`cancelled`), and any failure category for an infrastructure failure (a provider error, a sandbox that cannot be acquired: class `acquire`)? |
| U5 | The Docker sandbox container's name and labels (`fabro-sandbox-sweep.sh` and monitor C9 match `fabro-run-<ULID>`), and whether a stopped sandbox is still started again to answer `/sandbox/file`. |
| U6 | How a stage timeout, a stall-watchdog cancel and an operator cancel appear in the stream (`timed_out`, `invocation.cancel.requested`, the derived `run.stalled`). |
| U7 | Does a blocking `stage_start` hook's wait still count toward `stall_timeout` (it did on 0.362)? `box-claim` waits up to 60 seconds. |
| U8 | Does `stage_complete` (AfterVisit) run after the stage's `step.finished` is readable in the stream? Task 08 depends on it. |
| U9 | Do all stylesheet models resolve at admission (`fabro model test`, which now returns probe reports)? |

## Canonical contracts

### C1. Reading fabro's run events on both versions

Every reader of run events (scheduler, Factory MCP, ops scripts) reads through **one adapter per
language**. It detects the shape and translates the 0.423 stream into the 0.362 event records
the readers already parse. The readers keep their logic, and their tests keep their fixtures.

- Python: `ops/scheduler/src/fabro_scheduler/stream.py` (task 05). The ops scripts in
  `ops/*.py` import it or carry a checked copy (task 07 decides).
- Rust: a `stream` module beside `ops/factory-mcp/src/upstream/fabro.rs` (task 06).

**Detection.** A page with `event_contract_version` is a 0.423 stream. A page without it is
0.362's event list. The adapter pages with `after` on 0.423 and with `since_seq` on 0.362.
Because 0.423 cannot read the tail first, a reader that wanted the tail (`fabro.py`'s failure
category) reads the whole stream, or reads `GET /runs/{id}/petri/platform-records?kind=…` when
that answers the question (task 01 checks).

**Translation (each 0.362 name the code reads, and its 0.423 source).** `rec` is
`item.record.body` and `subj` is `item.subject`.

| 0.362 record the readers expect | 0.423 source | Fields |
|---|---|---|
| `stage.started` `{node_id, ts}` | petri `step.started`, attempt 1 | `node_id` = `subj.node.name`, `visit` = `subj.visit`, `ts` = `recorded_at` |
| `stage.completed` `{node_id, properties.{status, context_updates}}` | petri `step.finished` with `derived.final == true` and a status that is not a failure | `status`: `success` → `succeeded`, `partial_success` → `partially_succeeded`, `skipped` → `skipped`. `context_updates` = `rec.outcome.context_updates` |
| `stage.failed` `{node_id, properties.failure.{message, category}}` | petri `step.finished`, `derived.final == true`, `rec.outcome.status.failure` (or `timed_out`) | `message` and `class`. `category` comes from the class table below |
| `edge.selected` `{properties.{from_node, to_node, condition}}` | petri `route.applied` with `rec.kind == "edge"` | `from_node` = `subj.node.name`, `to_node` = `derived.target.name`, `condition` = `subj.node.meta.edges[str(rec.edge)].condition` (absent when unconditional) |
| `run.completed`, `run.failed` | platform `run.lifecycle` with a terminal `status.kind` | `status.kind`, `status.reason` |
| `run.cancel.requested` | petri `invocation.cancel.requested` | `reason` |
| `agent.*` (tool started and completed, message, LLM started, route failover, warning, loop detected, memory loaded, error) | petri `step.progress.recorded` whose payload is a Pebble backend event | **defined by task 01 (U2)** from recorded fixtures |
| `seq` | `stream_seq` | |

**Failure class → category (provisional: task 01 replaces it with the observed classes).**
`acquire` and provider transport errors → `transient_infra`. `exit_status:*`, `bad_output`,
`hook_blocked` → `deterministic`. `timed_out` → `budget_exhausted`. `interrupted` and cancels →
`canceled`. Anything else → `None`, which the requeue rule already treats as "not infra"
(`reconcile.py`, Risk 4). A class that maps to nothing is logged once per run, so a new class
is noticed.

### C2. The run's identity inside a run

One resolver, `fabro-io run-id` (task 04), prints the run's ULID or prints nothing. It accepts
the first source that is a 26-character Crockford ULID:

1. `FABRO_RUN_ID` (correct on 0.362, `petri` on 0.423).
2. The hook context's `run_id` (same).
3. The sources that U1 proves on Docker, in the order task 01 records. Candidates are the hook
   context's `cwd`, `git rev-parse --abbrev-ref HEAD` read as `fabro/run/<ULID>`, and the
   container name.

`box-claim` and `box-guard` use the same resolver internally. A hook that writes the run id to a
file calls `fabro-io run-id`. It does not echo `$FABRO_RUN_ID`. `discord-notify.sh` runs in the
server container without `fabro-io`, so it gets its own copy of the shell rules (task 08). If no
source works for a package, that package enables `[run.run_branch] enabled = true, push = false`
so that the branch carries the id (task 04 decides per package, from U1).

**Deploy order (`AGENTS.md`, D18).** `run-id` is a new `fabro-io` subcommand. Push it and
deploy the profile images (`make deploy-images`) **before** any hook line that calls it.

### C3. Shared phases live inside each importing package

`_shared/review-merge/` and `_shared/triage/` remain the only files a person edits. A generator,
`ops/fabro-shared-sync.py` (task 02), writes byte-identical copies into each importer:

| Source | Copy | Importers |
|---|---|---|
| `.fabro/workflows/_shared/review-merge/**` | `.fabro/workflows/<pkg>/shared/review-merge/**` | `backlog`, `pr-review`, `dependabot` |
| `.fabro/workflows/_shared/triage/**` | `.fabro/workflows/<pkg>/shared/triage/**` | `issue-triage`, `arch-review` |

Each importer's placeholder changes from `import="../_shared/review-merge/review-merge.fabro"`
to `import="shared/review-merge/review-merge.fabro"`. `make check` runs
`ops/fabro-shared-sync.py check` and fails on any drift, as it does for the generated
`FABRO_IO_MANIFEST` blocks. The scheduler's version payload then needs no `workflows/_shared/`
entry. Both shapes are valid on 0.362 (verified), so this ships before cutover.

### C4. A stage the `stage-end` hook may re-run has a self-edge

Each stage listed on a `fabro-io stage-end` hook line gets exactly one extra edge:

```dot
plan -> plan [label="stage-end re-run", condition="context.fabro_io_rerun=hook-only"]
```

Nothing ever writes `fabro_io_rerun`, so routing never selects the edge on its own. The hook's
override names the edge's target, which Petri then accepts (F10). On 0.362 the edge is inert, and
the override already worked without it. An imported stage (`review_merge.refute_fix`) gets the
edge inside the shared phase file. `check-graph-invariants.py` R18 requires the edge for every
listed stage. A new rule fails any node that writes `fabro_io_rerun` (task 03). The extra back
edge puts the node under Petri's 500-firing budget, which `MAX_RERUNS = 2` stays far below.

### C5. Discord notices without `checkpoint_saved`

| Today (0.362) | 0.423 |
|---|---|
| `event = "checkpoint_saved"` on the report nodes, because on 0.362 the report node's context writes were in `/state` by then | `event = "stage_complete"` on the same matchers. On 0.423 it runs after the visit's final record (F12, U8). |
| `discord-notify.sh` greps `/runs/{id}/state` for context keys | it reads the stream's `step.finished` `context_updates` (C1) for the same keys, and falls back to `/state` on 0.362 |
| `FABRO_RUN_ID` names the run | C2's shell rules name it |

The script change is valid on both versions and ships before cutover (`make deploy-notify`). The
hook-event change is valid only on 0.423 and ships in task 11. The `stage_start` notices
(`fallback`, `rescue`, the summaries) and `run_failed` keep their events.

### C6. Validating a package on 0.423

1. Copy `.fabro/` to a scratch directory. In the copy, replace every `{{ vars.NAME }}` with the
   literal `VAR_NAME` (F5).
2. `cd` into each package directory of the copy (F3).
3. Run `fabro validate --json workflow.fabro`. Compare `nodes` and `edges` with the baseline
   table, and compare the set of `diagnostics[].rule` values with the package's expected set.

The expected warnings on 0.423 are `attractor.unbound_input` (the deliberate unbound inputs),
`info.budget.default`, `ignored.workflow_toml.run.run_branch`,
`ignored.workflow_toml.run.integrations` and
`ignored.workflow_toml.environments.default.resources` (standalone-runner notices), and
`fabro.hooks.checkpoint_saved` until task 11 lands. Any `error` severity fails.

### C7. Host paths used by this series

| Path (host `10.10.0.32`) | Written by | Contents |
|---|---|---|
| `~/fabro-archive/0362/fabro.sqlite3` | task 09 | online `.backup` of the live database |
| `~/fabro-archive/0362/settings.toml` | task 09 | the 0.362 overlay |
| `~/fabro-archive/0362/env` | task 09 | `~/fabro/.env`, **mode 600** |
| `~/fabro-archive/0362/docker-compose.yaml` | task 09 | the 0.362 compose file |
| `~/fabro-archive/0362/fabro-storage.tar.gz` | task 10 | full volume tarball, fabro **stopped** |
| `~/fabro-archive/0362/scheduler.sqlite3` | task 10 | the scheduler's store, after its last summary pass |
| `~/fabro-archive/0362/REVERSAL.md` | task 09 | the reversal runbook with real paths |
| `~/fabro-scratch-0423/` | task 01 | the scratch compose project (removed at the end of task 12) |

## Rules every task follows

1. **This repository is public.** No token, key, webhook URL, `SESSION_SECRET` or dev token
   goes into a tracked file, a fixture, a commit message or a doc. Anonymize fixtures: replace
   run ids, URLs and hostnames, as `ops/factory-mcp/tests/fixtures/fabro/` does.
2. **Pushing to `main` deploys** the graphs at the next fire. Before cutover, push only graph and
   `workflow.toml` changes that are valid on 0.362 **and** 0.423. Prove both with C6 on the 0.423
   binary and with `make check-host` on 0.362.
3. **`docker compose up -d` with no service name recreates `fabro`**, and a fabro restart fails
   every in-flight run. Name the service unless the task says to restart fabro.
4. **The scratch server never reaches production repositories.** Its runs target only a
   throwaway repository (task 01). Its overlay has no GitHub token with write access to the four
   factory repositories.
5. **Fixtures come from task 01.** Do not write a 0.423 parser from this file's tables alone.
   Test it against recorded stream pages.
6. **`make check` passes before every push.** A change to `ops/fabro-io/` also passes
   `cargo test` in both crates (`AGENTS.md`).
7. **Commit to `main` directly**, one commit per task (or per part where a task says so), with
   Conventional Commits subjects. Pull first. Pull `~/.fabro-deploy/fabro-workflows` too.
8. **Leave unrelated work alone.** On 2026-11-29 this checkout held uncommitted scheduler UI
   work (`ops/scheduler/…`, memory "Scheduler UI refresh"). Task 05 starts only after that work
   is committed or deployed. Never stash, reset or commit another session's changes.
9. **Record what you did.** Each task ends with a report section in its own file (append under
   `## Report`). Task 12 writes the dated section of `~/.fabro-deploy/docs/FABRO-DEPLOYMENT-LOG.md`.

## Task index

| # | File | Where | Valid on | Blocked by |
|---|---|---|---|---|
| 01 | `01-scratch-server-and-probes.md` | host (scratch) | n/a | none |
| 02 | `02-shared-phases-in-package.md` | repo | both | none |
| 03 | `03-stage-end-self-edges.md` | repo | both | 02 (edits the shared phase) |
| 04 | `04-run-identity.md` | repo, images | both | 01 (U1) |
| 05 | `05-scheduler-stream-adapter.md` | repo, scheduler | both | 01 (fixtures), rule 8 |
| 06 | `06-factory-mcp-stream.md` | repo, MCP | both | 01, 05 (C1 as built) |
| 07 | `07-ops-tooling-and-checkers.md` | repo | both | 01, 05 |
| 08 | `08-notifications.md` | repo, notify script | both (script) | 01 (U1, U8), 04 |
| 09 | `09-backups-and-rehearsal.md` | host | n/a | 02–08 pushed and deployed |
| 10 | `10-cutover.md` | host | n/a | 09 |
| 11 | `11-after-cutover.md` | repo | 0.423 only | 10 |
| 12 | `12-docs-dead-ends-canary.md` | repo, host | n/a | 11 |
| 13 | `13-adoption-backlog.md` | none (proposals) | 0.423 | 12 |

Tasks 02 and 03 need no host access and can start at once. After task 01, tasks 04, 05 and
08 can run in parallel. Tasks 06 and 07 follow task 05. `research-evidence.md` records how each
verified finding was observed.

## Definition of done (the whole series)

- The host runs `0.423.0-nightly.0` (`docker exec fabro-fabro-1 fabro --version`), healthy,
  with `FABRO_VERSION=0.423.0-nightly.0` in `~/fabro/.env`.
- `make check` passes. `make check-host` validates all sixteen packages on the host with C6,
  with node and edge counts equal to F2. `fabro model test` passes for every stylesheet model.
- The scheduler dispatches, summarizes, requeues and measures 0.423 runs. Its scorecard,
  calibration, sharpening and measure pages show 0.423 runs with no `missing` summaries caused
  by event shape.
- The Factory MCP's `get_run` and `get_run_routing` answer for a 0.423 run.
- The first two `backlog` or `ralph` runs on each coder box, one `ralph-v2` run, one `pr-review`
  run and one run of each enabled background kind finish with no failure that this upgrade
  caused. A #93 re-run has fired at least once, or a forced test proved it (task 12).
- Discord sends the PR-opened, merged and blocked notices with their links and enrichment.
- `AGENTS.md`, `docs/agents/*.md`, `ops/README.md`, `skills/factory-ops/SKILL.md` and
  `docs/research_improvements/04-confirmed-dead-ends.md` describe 0.423. The deployment log has
  its entry. `docs/README.md`'s row for this series says **Live**.
