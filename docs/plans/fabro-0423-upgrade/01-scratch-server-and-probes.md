# 01 · A scratch 0.423 server on the host, the probes, and the fixtures

## Outcome

A second fabro, `0.423.0-nightly.0`, runs on the host in its own compose project with a fresh
database. Probe workflows run on it with the **Docker** provider. They answer U1–U9 of the
overview and record the stream pages and hook contexts that tasks 04–08 test against. The
results go into `fixtures/` and `probe-report.md` in this folder, and the provisional rows of
contracts C1 and C2 become verified rows.

## Why

The local probes on the Mac (overview, "How this plan was researched") used the `local`
provider and no LLM. Docker changes the sandbox paths, the container names and the environment.
Agent stages produce Pebble events that no command probe can show. The porting tasks must parse
recorded pages, not tables (rule 5).

## Read first

The overview: F9–F16, U1–U9, C1, C2, rule 4. `docs/agents/invariants-host.md`.
`ops/README.md` *The profile images*. Petri's `crates/core/execution/EVENTS.md` (the record
tables) at `aaa924fbd620`.

## Safety properties (keep all of them)

- Its own compose project `~/fabro-scratch-0423`, container `fabro-scratch-0423`, volume
  `fabro-scratch-0423`, bound to `127.0.0.1:32290` only.
- A **fresh** database. Do not copy the production volume. A copy would carry the production
  automations and their schedules (task 09 is the place for a copy, and it has no Docker socket).
- The Docker socket **is** mounted, because the probes need Docker sandboxes. That is why the
  next two rules are strict.
- **No GitHub token** in the scratch vault or overlay. Probe runs target the public repository
  `andrewthetechie/fabro-workflows` (anonymous clone), with `[run.run_branch] push = false`, so a
  push cannot happen.
- Agent probes use the **`-bg` model rows** (`coders-a-bg` on box `.29`) and run only while
  `GET :32280/api/background` shows the lane idle or off, and box A has a free slot. They use no
  hosted model and no hosted credit. `coders-a-bg`'s provider has `auth = { type = "none" }`.
- No `/storage/scripts` and no `/storage/secrets` in the scratch volume. No Discord hook can fire.
- The scratch project's `.env` has its own `SESSION_SECRET` and a dev token in the
  `fabro_dev_<64 hex>` format (0.423 refuses other formats). Generate both on the host. They
  never leave it.

## Steps

### 1. Image and project

1. `docker pull ghcr.io/fabro-sh/fabro:0.423.0-nightly.0`. If the tag does not exist, stop and
   report (D1).
2. Create `~/fabro-scratch-0423/docker-compose.yaml` with one service. Copy the `fabro` service
   of `~/fabro/docker-compose.yaml`, then change the image tag, the container name, the volume,
   the port binding (`127.0.0.1:32290:32276`) and the `env_file`. Keep the Docker socket mount
   and the user mapping that production uses for sandboxes.
3. Write the scratch overlay into the volume as `/storage/.home/settings.toml`. Start from the
   production overlay **without** any `[run.git.author]` change. Remove nothing from `[llm]`,
   because admission resolves every stylesheet model (U9). Set `[cli.target]` and `[server.api]`
   to the scratch port. Keep `[server.slatedb]`, so step 2 shows its rewrite.
4. `docker compose -p fabro-scratch-0423 up -d`. Record the startup log lines that mention
   migrations, the slatedb rewrite and the catalog.

### 2. Server state

1. `GET /api/v1/system/info` prints `0.423.0-nightly.0`.
2. Create one Docker environment like production's `default`, with the same profile image. Read
   `GET /api/v1/environments` in production for its definition. Record its `network` mode, which
   0.375 now enforces (`Enforce blocked networking`).
3. `fabro model test` for each model a stylesheet names (`grep -ho 'model: *[a-z0-9.-]*'` over
   the graphs, plus the `[run.model.fallbacks]` targets). Hosted models fail without keys. That
   is expected. Record which ones resolve, and the probe report shape (U9).

### 3. The probes

Put the probe packages in a throwaway branch of a scratch clone on the host, never on `main`.
Submit them with the CLI against the scratch server (`fabro run <pkg> --server
http://127.0.0.1:32290 --target andrewthetechie/fabro-workflows --environment <scratch env>`), or
with the scheduler's three POSTs. Each probe dumps what it sees into `/tmp/probe/` inside the
sandbox or `/storage/probe/` inside the server container. A last command node prints the
sandbox dumps, so they reach the stream.

**P1, hooks and identity (command nodes only).** Start from this graph and add the dumps listed
under it:

```dot
digraph Probe {
  graph [goal="probe", stall_timeout="5m"]
  start [shape=Mdiamond]
  exit [shape=Msquare]
  route [shape=parallelogram, output_schema="routing", script="echo '{\"context_updates\":{\"probe_key\":\"v1\"}}'"]
  runid [shape=parallelogram, stdin_source="context.internal.run_id", script="echo stdin=$(cat); echo env_run=${FABRO_RUN_ID:-unset}; echo pwd=$PWD; git rev-parse --abbrev-ref HEAD; hostname; env | sort"]
  rerun [shape=parallelogram, script="echo rerun-visit"]
  noedge [shape=parallelogram, script="echo noedge-visit"]
  fail [shape=parallelogram, script="echo boom; exit 3"]
  start -> route -> runid -> rerun
  rerun -> rerun [condition="context.fabro_io_rerun=hook-only"]
  rerun -> noedge -> fail
  fail -> exit [condition="outcome=failed"]
  fail -> exit
}
```

- A sandbox hook and a host hook on each of `stage_start`, `stage_complete`, `stage_failed`,
  `edge_selected`, `run_complete`, `run_failed` and `checkpoint_saved`. Each writes its stdin, the
  file `$FABRO_HOOK_CONTEXT` (when set), `env | grep -E '^(FABRO|GIT)_'`, `pwd` and `hostname`.
- An `edge_selected` hook (matcher `^(rerun|noedge)$`) that overrides once toward
  `$FABRO_NODE_ID`, as in the Mac probe. Expect `rerun` twice and `noedge` once (F10, C4).
- `[run.run_branch] enabled = true, push = false`. Run P1 again with `enabled = false` to see
  which identity sources remain (U1).

**P2, an agent stage.** One agent node on `coders-a-bg`, with the production `[run.agent.mcps.io]`
block, the `io-stage`, `git-guard` and `io-deadline` hook lines, and a two-entry stage manifest.
Its prompt asks it to call `inputs`, read one file, run `git status` in `shell`, then `submit` a
fixed JSON body. A `pre_tool_use` hook dumps every context. Record:

- the full stream of the stage (U2): every `step.progress.recorded` payload kind, the tool-call
  events with their arguments, the LLM request events, and the stage usage.
- each `tool_name` the hook saw (U3), and whether `fabro-io git-guard` blocked a mutating `git`.
- `GET /runs/{id}/stages` and `/usage` for the stage.

**P3, failure shapes (U4, U6).** Five short runs:

- a command with `timeout="5s"` that sleeps 30 seconds.
- a graph with `stall_timeout="20s"` and a command that sleeps 60 seconds with no output.
- a run cancelled with `POST /runs/{id}/cancel` while a command sleeps.
- a run on an environment whose image does not exist (the `acquire` class).
- a run in progress while the scratch fabro restarts (`docker compose -p fabro-scratch-0423
  restart fabro`), for the `terminated` reason.

For each, record the final `GET /runs/{id}` `lifecycle`, the last 20 stream items and the
platform records (`GET /runs/{id}/petri/platform-records`). Write down where a failure category
appears, if one appears anywhere.

**P4, admission of the real packages.** From a clone of `main`, submit each of the sixteen
packages with `--dry-run` and the inputs it needs (`issue_number`, `coder_pool`, `pr_number`,
`auto_merge`, `repo`, as the fire scripts pass them). Expect F4 on the five importing packages and
a model-resolution answer on the rest. Repeat P4 after task 02 lands. Then all sixteen must
compile.

**P5, sandboxes (U5).** During and after P1, record `docker ps -a --format '{{.Names}}
{{.Labels}}'` for the scratch run's containers. After the run ends, call
`GET /runs/{id}/sandbox/file?path=/etc/hostname` once, then check whether a stopped container
started again.

**P6, notice timing (U8).** A host hook on `stage_complete` for `route` reads the scratch API's
stream for its own run and records whether the `step.finished` of `route` is already there. The
run id comes from whichever U1 source works. Run P6 ten times.

**P7, a slow blocking hook (U7).** A blocking `stage_start` hook that sleeps 40 seconds, in a
graph with `stall_timeout="30s"`.

### 4. Fixtures and report

1. Anonymize (rule 1): replace run ids with fixed ULIDs, and remove hostnames, IPs, paths under
   `/home`, and tokens. Keep every field name and shape.
2. Write the pages under `fixtures/`, one directory per probe: `stream-*.json` (whole pages as
   the API returned them), `hook-*.json`, `env-*.txt`, `lifecycle-*.json`.
3. Write `probe-report.md`: one section per U-question with the answer and the fixture that
   proves it.
4. Edit the overview. Mark each answered U-row with its answer. Replace C1's provisional
   category table and its `agent.*` row with the observed mapping. Fill C2's step 3 with the
   proven sources in order.

### 5. Leave it running

Keep the scratch project until task 12. Tasks 04–08 re-run probes against it. Task 12 removes it.

## Acceptance criteria

- `fixtures/` holds the pages of P1–P7, anonymized, and `grep -rE 'ghp_|fabro_dev_|discord|10\.10\.'
  fixtures/` prints nothing.
- `probe-report.md` answers U1–U9. An answer of "cannot be done" names the blocking fact.
- C1 has no provisional row left. C2 names at least one proven source for host hooks and one for
  sandbox hooks, or says that none exists, which makes task 04 enable run branches.
- P4 reproduced F4 on the host.

## Report
