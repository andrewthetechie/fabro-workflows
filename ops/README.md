# fabro host ops

Everything needed to replicate the fabro server host (`andrew@<HOST>`, a trusted
single-tenant box). This
directory is **ops tooling** — it is deliberately outside `.fabro/workflows/`, which
is the only tree the `andrewthetechie/fabro-workflows` automations read. Adding or
changing files here does **not** affect any live automation.

Deterministic shell / compose / config only. **No secrets live here** — see the
secrets note in `README.md`. Nothing in this directory is allowed to contain a key,
token, or webhook URL; use `${VAR}`/`.env` indirection and reference the secret
locations instead.

## Contents

| File | Purpose |
|---|---|
| `fabro-branch-sweep.sh` | Deletes leaked `fabro/run/*` and `fabro/meta/*` branches from the target repos (daily cron). 0.362 no longer creates `fabro/meta/*`; it still sweeps the ones earlier versions left. Deterministic; see its header comments. |
| `fabro-run-prune.sh` | Archives every `succeeded` `merge-queue` run, then deletes `merge-queue` runs older than 7 days with `fabro system prune --workflow merge-queue` (daily cron; ADR 0024 D8). The merge queue makes 288 runs a day and nothing else deletes them; archiving keeps them out of the run listing the fabro UI pages through. Dry run unless `DRY_RUN=0`. |
| `fabro-sandbox-sweep.sh` | Removes exited `fabro-run-*` sandbox containers, which fabro stops but never deletes (hourly cron): the normal rule is a grace, and disk pressure overrides it, reaping oldest first until the root filesystem drops below a target (issue #50). A RUNNING one is left alone unless it is older than `MAX_RUNNING_HOURS` (48) — past that it is a sandbox fabro restarted for a file read and nobody stopped again, so it is stopped, removed, and `WARN`ed about. Deterministic; see its header comments. |
| `fabro-monitor.sh` | Out-of-band health monitor (every-15-minute cron): dead container/API/scheduler, a *wedged* scheduler (queued work, every coder pool idle), stuck runs, empty work queue, disk pressure, a running sandbox whose run already ended (C9 — fabro starts a stopped sandbox to serve a file read), a background lane that has stood still with work queued (C10), and a box whose own stages are failing over to hosted models (C11, from the scheduler's `/api/box-health`) — the gap the in-run Discord hooks cannot cover. Health-only; run *failures* stay hook-owned (ADR 0004). Contract: `fabro-monitor.sh`'s own header, which carries the condition table, each threshold and the re-alert intervals. |
| `fabro-retro.sh` | The weekly **retro** (Monday 12:00 UTC cron, issue #33 / ADR 0026): runs `python -m fabro_scheduler retro --last-week` in the scheduler container over the previous ISO week of `backlog` runs, files at most 3 issues a week in `andrewthetechie/fabro-workflows` for new **failure classes**, comments on known ones, and posts the scorecard summary plus the class totals to Discord. `DRY_RUN=1` by default: a dry run reads GitHub and posts the message but writes no issue, which is how the operator reviews it before going live. Contract: `../docs/factory-retro/00-overview-and-contracts.md`, `../docs/adr/0026-weekly-retro-files-issues.md`. |
| `fabro-run-status.sh` | LLM-free health check for one in-flight run: is it alive, where in the graph is it, is it making progress, and is there trouble (stale events, a stuck stage, a pending human gate). Also flags a compaction on an implementation stage as an oversized task — see `../docs/perf/04-compaction-and-task-sizing.md`. Exit 0 healthy / 1 warning / 2 failed; `--json` for automation. |
| `fabro-export-runs.sh` | Mac tool (not deployed; `make deploy` does not copy it). Lists the `backlog` runs created in a window (`--since`, `--until`, `--workflow`, `--status`), pages `GET /runs` on the host, and exports each run's `fabro events <id> --json` to `OUTDIR/<id>.jsonl`, with `index.tsv` (run, created, workflow, repo, status, issue, workflow_sha). A failed run leaves `<id>.err` and the rest go on. Reads the token on the host. Refuses an `OUTDIR` inside a git work tree, because event files hold issue text. Tests: `tests/test_fabro_export_runs.py`. |
| `fabro-scorecard.sh` | Mac tool (not deployed). Prints the weekly factory scorecard (issue #22) for a window (`--from`/`--to`, `--week`, `--last-week`; `--json` for the data; `--by-workflow` for both trial arms side by side) by curling the scheduler's `/api/scorecard` and `/api/scorecard/workflows`. Nothing but the table reaches the Mac: the scheduler's collector summarizes each run's events on the host. The same numbers, with charts, are on the scheduler's Metrics tab. See `../docs/scorecard/README.md`. |
| `fabro-trial-review.sh`, `fabro-trial-review.py` | Mac tool (not deployed). The numbers for a `ralph`-vs-`backlog` trial review (`../docs/ralph/13-reviewing-the-arms.md`): the `--by-workflow` scorecard, then tables that the `.py` builds inside the scheduler container from its database, opened read-only (every run of both arms, O3's metric and guardrail, flags, where each `ralph` lease went, failovers, an estimate of hosted spend). `--traces` adds each `ralph` run's routing edges from `fabro events -p`, filtered on the host. Nothing but text reaches the Mac. |
| `fabro-change-compare.py` | Mac-held, run on the host (not deployed). Splits `backlog` runs at a change moment (`--change LABEL=ISO[@POOL]`, repeatable) and compares before/after within repo × pool strata: merges, Refuter first-pass, rework, minutes, first edit and effective coder tok/s, with an exact rank-sum p and a `CONFOUNDED` flag when two changes split the same stratum. It reads the scheduler DB read-only and streams no events. It ships on stdin: `ssh andrew@10.10.0.32 'docker exec -i fabro-scheduler python - --since D --change ...' < ops/fabro-change-compare.py`. See `../docs/change-compare/README.md`. Tests: `tests/test_fabro_change_compare.py`. |
| `test-gates.sh` | Runs the gate tests in `gate_tests/` (pytest, in parallel, ~35s): every package's command nodes and the shared phases' nodes, extracted verbatim from the graphs and run under dash against fixtures and stubs, plus the host scripts the automations lean on. The only gate that executes a node's shell — about 2,400 checks, offline, no host, container or network. In `make check`, not in the pre-push hook. Needs uv. It replaced `test-task-gates.sh` on 2026-10-22; `gate_tests/README.md` says how to write one. |
| `check-agent-profiles.py` | The Agent-profile checker (ADR 0017): reads a settings overlay and resolves the effective pebble Agent profile of every enabled provider and model row exactly as fabro does (model `metadata.agent.profile`, then the provider's, then the provider's first codec, with a `bedrock` adapter implying anthropic), and exits 1 on any row that is not `openai`. Stdlib `tomllib` only (Python 3.11+), and it prints provider ids, model ids, codecs and profiles — never `auth`, a key, or a URL — so it is safe to run against the live overlay. Takes a file or `-` for stdin. Offline on `settings.toml.example`, and in `make verify-host` against the container's copy. Tests: `tests/test_check_agent_profiles.py`. |
| `check-graph-invariants.py` | The mechanical graph invariants (ADR 0019): R1-R19 over every package and shared phase, offline, in `make check`. Reads the `.fabro` files with its own stdlib reader and splices the imports. Covers the breaker floor, stall and timeouts, stylesheet classes, hook matchers, script and backslash rules, report hooks, the routing schema, the needs-human reason sink, `ralph`'s copies of the shared nodes and, in a second table, `ralph-v2`'s copies of `ralph`'s, the Stage I/O hooks, the fallback edge, the background-lane rules R13-R17, the `stage-end` hooks (R18) and `ralph-v2`'s Task review loop (R19). `make check-host` proves the reader agrees with `fabro parse` on the eighteen files (sixteen packages and the two shared phases). `--dump` and `--normalize` are the parity step's helpers. Tests: `tests/test_check_graph_invariants.py`. |
| `check-payload.py` | The dispatch-payload gate (ralph-v2 01): every package's `WorkflowVersion` payload — the package plus `workflows/_shared/`, compact canonical JSON — is under 1,500,000 bytes, and no file is over the server's 512 KiB limit. The server refuses a version over 2 MiB, and the refusal stops **every** workflow's dispatch, not the package that grew. One line of byte counts per package, offline, in `make check`. Standard library only. Tests: `tests/test_check_payload.py`. |
| `iterate-attempts.py` | Mac or host tool (not deployed): per-attempt metrics for `ralph`'s Iterations from exported `fabro events <run> --json` files, keyed by `(stage_id, attempt)` because a timeout's retry overwrites it under a `stage_id` key (a timeout is an attempt with no `stage.completed`). Reports, per repository, the failed share and, for the failed and the passed attempts, the duration, turns, tool minutes against model minutes, tokens, peak context, compactions, turns over a minute, the check cadence and the Task's shape; then the failed share by the longest run of edits with no check in between. `--before ISO` is the window's upper bound. It is `#63`'s measurement: `../docs/ralph/14-iteration-runaways.md`. Tests: `tests/test_iterate_attempts.py`. |
| `fabro-box-claims.py` | Mac tool (not deployed). What the background lane's claim, guard and evictions did since `--since`, read from fabro's run events because fabro 0.362 records nothing a non-blocking sandbox hook prints (more-local-inference task 12). Per coder-loop box-stage visit: the claim's wait (`edge.selected` to `stage.started`), the background runs it cancelled, and any **overlap** (a box stage that began while a background run on the box was mid-request); per background run: its outcome and whether it was cancelled before its first request. Each run is judged by its own compiled Stage manifest. `--lines FILE` instead counts the hook's own `box-claim` lines, `idle=skip` among them. Which pools share a box comes from `--box-health` (default `$FABRO_BOX_HEALTH`, else the two-slot layout), so a claim on `coders-b` answers for a background run dispatched under `coders-a`; pass the old one-pool-per-URL value for a window before 2026-11-11. Exit 1 on an `idle=false` wait or an overlap. Needs `FABRO_API_TOKEN` (its docstring shows the one-liner). Tests: `tests/test_fabro_box_claims.py`. |
| `fabro-io-manifest.py` | The Stage-manifest generator/checker (ADR 0016): reads `.fabro/workflows/_io/manifest.json` and the output schemas, and writes the generated manifest into each workflow's `workflow.toml` `[run.environment.env]` between C2's markers. `check` regenerates in memory and fails on drift or a contract break. Python 3.11+; runs on the Mac and the host, never in a sandbox. |
| `fabro-io/` | The `fabro-io` Rust MCP binary (ADR 0016): the `stage`/`inputs`/`submit`/`guard`/`serve` tools and CLI, plus the six `code_*` MCP tools that run `fabro-code` in the checkout for every agent stage (`src/code.rs`). Built into every profile image by `ops/profile-images/build-images.sh`. |
| `deploy-host.sh` (and the repo-root `Makefile`) | `make deploy`: the host deploy after a push that touches `ops/` or `backlog/scripts/` (see `docs/agents/deploying.md`). The Makefile only names the script's steps. |
| `docker-compose.yaml` | Runs the three containers: the `fabro` server, the `scheduler` (the coder scheduler, built from `./scheduler/`) and `factory-mcp` (the Factory MCP server, built from `./factory-mcp/`). It is also the only place the services' ports and the scheduler's volume are declared; since the fabro-upgrade H6 change it no longer mounts the host docker socket. |
| `.env.example` | Env key names for the compose file. Copy to `.env` beside the compose file and fill in real values. |
| `settings.toml.example` | Server settings overlay (`/storage/.home/settings.toml` in the container): env catalog, model map, sandbox providers. Nothing deploys it — the host keeps its own copy, so a change to one is a change to both. `make verify-host` runs `check-agent-profiles.py` against the **live** file, which is the only thing that reads it. |
| `scheduler/` | The **coder scheduler**: a FastAPI service that owns admission to the two coder boxes — four pools, two slots per box since the two-slot boxes — so four uncoordinated automations stop fighting over the same sessions. Reads `repos.toml`, inventories `agent`-labelled issues from GitHub with ETag caching, ranks them, serves the queue on `/`, and leases a coder slot to the highest-ranked issue whose repo has no run in flight and starts that run by itself. A disk gate pauses new dispatch below `SCHEDULER_DISPATCH_MIN_FREE_GB` free (ADR 0032, issue #51). It also promotes `agent-held` child issues into the queue when their predecessor lands, and closes `agent-split` parents once every child has (ADR 0015). The coder-instances table also shows each leased run's decomposed-task count and current stage — a 30s background probe reads the sandbox's `/tmp/fabro/tasks.json` and the stage from `/runs/{id}/stages`, both through the fabro API (no docker socket; that read moved off the socket in the fabro-upgrade H6 change). `POST /api/dispatch-once` remains as the manual override. The **Metrics** tab (`/metrics`, JSON at `/api/scorecard`) is the factory scorecard: a background collector summarizes each released run from fabro's stages and streamed events, and reads each factory PR from GitHub (`docs/scorecard/README.md`). Deploy and verify under *The coder scheduler* below. |
| `factory-mcp/` | The **Factory MCP** server (ADR 0035, issue #83): a Rust crate serving eleven tools over streamable HTTP on `:32281` behind a bearer token — runs, routing, the queue, the pools, the precheck's calibration, the scorecard and the factory vocabulary, each result capped at 8192 bytes. Its only writes are `cancel_run` and `set_pool_drain` (`FACTORY_MCP_READONLY=1` turns them off). It reads the fabro API and the scheduler's API (never its database), and never GitHub (ADR 0035 D7). `catalogue.json` is generated by `catalogue.py` (drift-gated in `make check`) and embedded in the binary. Deploy and runbook: *The factory MCP server* below; invariants: `../docs/agents/invariants-mcp.md`. |
| `factory-mcp/smoke.py` | The live smoke check, the last step of `make check-host`: `/health` answers `ok`, `/mcp` without a token answers `401`, and an authenticated `initialize`/`tools/list`/`tools/call get_factory_map` session succeeds against the LAN server. `smoke.py <base_url> <token_file>`; it reads the token from `~/.fabro-deploy/factory-mcp.token` and never prints it. |
| `profile-images/` | The four sandbox profile-image Dockerfiles, `build-images.sh` (clone, warm from real lockfiles, build, verify), `fabro-pg-ensure.sh` (in-sandbox PostgreSQL, because fabro cannot start a service beside a sandbox) and `warm-build-backend.sh`. `build-images.sh` also builds the `fabro-io` Rust MCP binary (ADR 0016) from `ops/fabro-io/` and copies it into every image as `/usr/local/bin/fabro-io`; the binary ships only in the images, so a host copy is never needed. Start at its `README.md`. |
| `provision-server-state.sh` | Recreates the forty-two **automations** (seven per repo: `backlog`, `pr-review`, `issue-triage`, `arch-review`, `dependabot`, `merge-queue`, `scout`; the `merge-queue` and `scout` schedules are created disabled) — server state that lives in fabro's store, not in `settings.toml`. Without this a restored host has settings but nothing to run. It does **not** create environments; see step 6. |
| `provision-litellm-models.sh` | Creates the `high-reasoning` model group and its `kimi-k3` fallback in LiteLLM. Scoped to that one group; the other model rows predate this workflow and are reported, never corrected. The `coders` pool's concurrency tuning is recorded under *Server-side state*, not managed here. |
| `provision-coder-groups.sh` | Creates the per-box `coders-a` and `coders-b` model groups that the coder scheduler pins a run to, and adds both names to the fabro key's model allowlist. Leaves the load-balanced `coders` rows alone. Idempotent, `DRY_RUN=1` by default. |
| `fabro-fire-backlog.sh` | The manual escape hatch for the coder scheduler: fire exactly one issue through the `backlog` workflow by hand (three-POST sequence, `args.inputs = {issue_number, coder_pool: "coders-a"}`, environment looked up from the repo's `backlog-<repo>` automation row). Since draft 10 a `backlog` run works only the issued `issue_number`, so this is the only way to move an issue when the scheduler is down. It pins a single box because the both-boxes `coders` group was retired with the LiteLLM provider (task 04). `DRY_RUN=1` by default; see `docs/scheduler/10-collapse-acquire-claim.md`. |
| `fabro-fire-ralph.sh` | The same escape hatch for the `ralph` workflow (ADR 0029 O23): fire exactly one issue through `workflows/ralph/workflow.fabro`, with the run labelled `workflow: ralph`. `WORKFLOW=ralph-v2` fires the trial package instead, with the entrypoint and the `workflow` label swapped (ADR 0034) — the same script, no second copy. It is `fabro-fire-backlog.sh` with the entrypoint, the labels and the usage text changed, and it prefers a `ralph-<repo>` automation row for the environment while falling back to `backlog-<repo>`'s, because both target repositories need the same image. `DRY_RUN=1` by default. A hand fire has no lease, so it is absent from the scorecard by construction: use it for the four-run shakedown and when the scheduler is down, not for trial volume. |

| `fabro-automation-schedule.sh` | Turns one automation's `schedule` triggers on or off — the switch behind draft 13's cutover, which left the four `backlog-<repo>` schedules off so the coder scheduler is the only producer of `backlog` runs. `GET` + full-body `PUT` with `If-Match`, because fabro has no `PATCH` on an automation; only `schedule` triggers are written, so `api:manual` keeps working. Idempotent, `DRY_RUN=1` by default. |
| `fabro-environment-jobs.sh` | Writes each environment's `CARGO_BUILD_JOBS` and `NEXTEST_TEST_THREADS` from its `resources.cpu`, so `cargo` and `cargo nextest` stop sizing their parallelism from `nproc` — which reports the **host's** cores inside a quota-capped sandbox (16 inside 2, #117). `GET` + full-body `PUT` with `If-Match`, because fabro has no `PATCH` on an environment; only `env` is written. Idempotent, `DRY_RUN=1` by default. Re-run after any `resources.cpu` change. |
| `README.md` | This file — bring-up, install, and replication steps. |

**Not here, deliberately:** `fire-pr-review.sh` is tracked at
`.fabro/workflows/backlog/scripts/fire-pr-review.sh` and *deployed* to
`~/bin/fabro-fire-pr-review.sh` on the host. It was written as the reference
implementation for `backlog`'s `trigger_review` node, which ran it from a fresh clone of
`main`; `54c21be` deleted that node on 2026-09-17, so today its only caller is the
operator's wrapper, which reads the script out of `origin/main` rather than keeping a
second copy. That also removes the original reason it could not live in `ops/` — nothing
runs it automatically any more — and it has not moved only because the deployed wrapper
reads that exact path. Neither `make deploy` nor `docs/agents/deploying.md` copies it or
checks it for drift; how to fire with it is in `docs/agents/server.md`.

`fabro-fire-backlog.sh`, by contrast, **is** here in `ops/`: it is an operator-only
tool (no automation node runs it) and it ships the manual escape hatch for the coder
scheduler, so the same "no automation reads `ops/`" rule makes `ops/` the safe home for
it. It is a hand tool; deployed to `~/bin/fabro-fire-backlog.sh` on the host so an
incident that starts with an ssh session does not need a git clone. See
`docs/scheduler/10-collapse-acquire-claim.md`.

## Secrets — where they live, never in this repo

Checked on 2026-09-18, because the list below had drifted from the host:

- `~/.fabro-deploy/env` on the Mac (chmod 600) holds `KIMI_API_KEY`, `ZAI_API_KEY` and
  `FABRO_LITELLM_KEY` — **not** `GITHUB_TOKEN`, `SESSION_SECRET` or `FABRO_DEV_TOKEN`.
- The fabro vault holds `FABRO_API_TOKEN`, `GITHUB_TOKEN` and `LITELLM_API_KEY`, and since
  2026-10-11 `ORFALLBACK_API_KEY` (the OpenRouter key for qwen3.8-27b; its source copy is the
  untracked `.scratch/openrouter-api-token.txt` in the working checkout) and `FREELLM_API_KEY`
  (coders-d when that was the freellm router's `auto` route; source
  `.scratch/freellm-api-keys.txt`, line 1). Since the two-slot boxes no provider reads that
  second key — `coders-d` is a strix slot with `auth = { type = "none" }` — so it is dead
  weight the operator can drop when convenient. It is
  write-only in practice: `fabro secret` is `list`/`set`/`rm`, so a value that goes in
  cannot be read back out. Copy from wherever it came from instead.
- `GITHUB_TOKEN` also lives in `~/fabro/scheduler.env` on the host, for the coder
  scheduler, captured from `gh auth token` there (see *The coder scheduler* below).
- `FABRO_API_TOKEN` → the fabro vault, and **only** the vault. `backlog`'s
  `workflow.toml` injects it into the sandbox with `[run.environment.env]` so a command
  node can reach this server's own API: `pr_handoff` reads the per-repo auto-merge switch
  off the `pr-review-<repo>` row, and the imported review-merge phase reads the
  host-wide one. The vault entry fails **closed**: if it is missing, every `backlog` run
  aborts at startup before its sandbox exists, on all four repos at once. That is also
  the bluntest kill switch there is — it stops `backlog` entirely.
- It is the server's own dev token, because fabro supports exactly **one**
  (`dev_token: Option<String>`, compared against a single expected value). It therefore
  **cannot be rotated independently**: revoking a run's API access means rotating the
  server token, which also breaks the CLI and `discord-notify.sh`. Accepted, not
  overlooked.
- The fabro vault holds `FLAKERADAR_API_TOKEN`, FlakeRadar's only token, used by the scout run
  only (ADR 0028 F13, task 05). Its source copies are FlakeRadar's `.env` and the `flakeradar`
  MCP header in the operator's `~/.claude.json` on the Mac (`docs/flakeradar` 00, *Issue links*).
  Set it with `fabro secret set FLAKERADAR_API_TOKEN <token>`; the entry fails **closed**, so a
  missing one aborts every scout run at startup once the token line reaches `main`.
- Server env: `/storage/server.env` and `/storage/.home/server.json` in the container.
- Discord webhook URL: `/storage/secrets/discord_webhook_url` in the container volume.
  `discord-notify.sh`'s `fallback` kind reuses it for the model-escalation alert.
- Compose env: `~/fabro/.env` on the host (ready from `.env.example`).
- Coder scheduler env: `~/fabro/scheduler.env` on the host (chmod 600), holding
  `GITHUB_TOKEN` and `FABRO_API_TOKEN`. It is a separate file because
  the alternative — `env_file: .env` for both services — hands the scheduler fabro's
  `SESSION_SECRET`, which it has no use for. The GitHub token is **not** in
  `~/.fabro-deploy/env`; it was captured from `gh auth token` on the host, and the vault
  it was also stored in has no read-back path (`fabro secret` is `list`/`set`/`rm` only).
  Create it with:
  ```sh
  ssh andrew@<HOST> 'cd ~/fabro && umask 077 && { \
    printf "GITHUB_TOKEN=%s\n" "$(gh auth token)"; \
    printf "FABRO_API_TOKEN=%s\n" "$(docker exec fabro-fabro-1 cat /storage/server.dev-token)"; \
  } > scheduler.env && chmod 600 scheduler.env'
  ```
  `$(...)` strips the trailing newline off each token, so each line is exactly one
  variable. Re-run the whole command, not an append: compose reads the file once per
  container start, and a duplicate key is a value nobody can reason about. Confirm the
  names with `grep -c . ~/fabro/scheduler.env` — two, and never the values.
- Factory MCP env: `~/fabro/factory-mcp.env` on the host (chmod 600), holding
  `FACTORY_MCP_TOKEN` and `FABRO_API_TOKEN` — the server's own bearer token and the same
  fabro dev token `scheduler.env` holds. No GitHub token: the server never reads GitHub
  (ADR 0035 D7). A separate file for
  the same reason `scheduler.env` is one: `env_file: .env` would hand this container
  fabro's `SESSION_SECRET`. Created with `umask 077` by one whole command, never an
  append — the command is in *The factory MCP server* below. Keep the file quote-free
  `KEY=value`: the `factory-ops` skill's Setup reads `FACTORY_MCP_TOKEN` out of it with
  `sed`, and a quoted value would reach the client with its quotes on.
- The Mac copy of the bearer token: `~/.fabro-deploy/factory-mcp.token` (chmod 600), one
  line, the same value as `FACTORY_MCP_TOKEN` above. `make check-host`'s smoke step and
  the `factory-ops` skill's client registrations read it. It is **not** in
  `~/.fabro-deploy/env`, which gains nothing from this server. No `FABRO_API_TOKEN` copy lands on the Mac either — both host env files
  are written from the dev-token volume, per the rules above.

## Install (from a fresh host)

1. **Server compose** — copy `docker-compose.yaml` and `.env` to `~/fabro/`, then
   `cd ~/fabro && docker compose up -d`. It mounts `fabro-storage:/storage`,
   `/var/run/docker.sock` (host-root-equivalent — trusted single-tenant), and a
   `tmpfs` `/workspace` (required for `sandbox=false` hooks, whose cwd is
   `/workspace`).
2. **Settings overlay** — place `settings.toml.example` at
   `/storage/.home/settings.toml` inside the container (or
   `/var/lib/docker/volumes/fabro_fabro-storage/_data/.home/settings.toml` on the
   host), `docker compose restart fabro`. Adjust `base_url` / model list to the real
   provider.
3. **Notify script** — deploy `discord-notify.sh` (tracked under
   `.fabro/workflows/backlog/scripts/`) to `/storage/scripts/discord-notify.sh` and
   write the webhook URL to `/storage/secrets/discord_webhook_url`. It lives under
   `backlog/scripts/` but is called by hooks in **both** workflows by absolute path
   inside the container — do not tidy it into `pr-review/scripts/`; hooks reference
   the `/storage/scripts/` path.
4. **Sweepers** — `cp fabro-branch-sweep.sh fabro-sandbox-sweep.sh ~/bin/ && chmod +x ~/bin/fabro-branch-sweep.sh ~/bin/fabro-sandbox-sweep.sh`, then install both crons (below).
5. **Profile images** — `cd profile-images && ./build-images.sh`. It clones each
   target repository, warms that repository's caches from its own lockfiles, and
   gates each image on an offline cache check plus a live run of the repository's
   `.fabro/setup.sh`. Two of the four carry a PostgreSQL server; see
   `profile-images/README.md`. Install the nightly rebuild cron at the same time.
6. **Environments** — create the six (`default`, `python`, `python-node`, `ts`,
   `rust-node`, `rust-game`) with `POST /api/v1/environments`, matching the table below. Nothing
   in this repo provisions them: `provision-server-state.sh` only reads
   `environment_id` to detect drift, and an automation pointing at an environment
   that does not exist fails at run admission. **Do this after step 5**, because
   each environment names a profile image tag. Verify with
   `GET /api/v1/environments`, then run `./ops/fabro-environment-jobs.sh` (`DRY_RUN=1`
   prints the PUTs; `DRY_RUN=0` writes them), which sets each environment's
   `CARGO_BUILD_JOBS` and `NEXTEST_TEST_THREADS` from its `resources.cpu`.
7. **Automations** — `FABRO_API_URL=http://<HOST>:32276/api/v1 \
   FABRO_DEV_TOKEN=<dev token> ./provision-server-state.sh`. This creates the forty-two
   automations, seven per repository. `FABRO_API_URL` includes the `/api/v1` prefix;
   the script appends `/automations` to it.
8. **Vault secrets** — `fabro secret set GITHUB_TOKEN <...>` and
   `fabro secret set LITELLM_API_KEY <...>` on the host. `settings.toml` references
   these by name; the values are never in config.
9. **Run API token** — `fabro secret set FABRO_API_TOKEN "$(cat
   /storage/server.dev-token)"`, read from the volume rather than retyped, so a run
   reuses the server's single dev token exactly. Confirm **by name only** with
   `fabro secret list | grep FABRO_API_TOKEN`. This is a hard startup dependency of
   every `backlog` run — see the Secrets section — so do it before step 10, and before
   any `backlog` automation fires.
10. **Contract scripts** (`.fabro/setup.sh`, `.fabro/ci.sh`) live in each target repo,
   not this repo. Every target repo must have both or every run fails at `prep`. A third,
   `.fabro/fix.sh`, is optional: `backlog`'s `autofix` node runs it after every coder or
   rework stage, and it may hold only formatters and machine-applicable lint fixes
   (ADR 0011 D5). Its exit status is ignored.
11. **Coder scheduler** — `rsync -a --delete ops/scheduler/ andrew@<HOST>:~/fabro/scheduler/`
   then `cd ~/fabro && docker compose up -d --build scheduler`. It builds
   `fabro-scheduler:local` from `./scheduler`, resolved relative to the compose file, which
   is why the tree has to sit beside it. It reads its credentials from
   `~/fabro/scheduler.env` (see *The coder scheduler* below), which is **not** `~/fabro/.env`
   — fabro's session secret has no business in this container. `GITHUB_TOKEN` is draft 06's
   and `FABRO_API_TOKEN` is draft 07's; the first is needed for the queue, the second for
   `POST /api/dispatch-once`. The image now installs `git`, because draft 07 fetches
   `.fabro/` from `main` with a shallow clone at dispatch time.

## Server-side state (not in `settings.toml`)

`settings.toml` holds the server's *configuration*. Two things a working host needs are
**state in fabro's own store** and are invisible to a settings backup:

**Environments** — what a sandbox actually is. `[run.environment] id = "default"` in
settings.toml only *selects* one; it does not define any.

| id | image | cpu | memory | `repo` label |
|---|---|---|---|---|
| `default` | `buildpack-deps:noble` | 2 | 4GB | — |
| `python` | `fabro-python:local` | 2 | 4GB | jelly-swipe |
| `python-node` | `fabro-python-node:local` | 4 | 8GB | lawncare-saas |
| `ts` | `fabro-ts:local` | 2 | 4GB | womens-fantasy-sports |
| `rust-node` | `fabro-rust-node:local` | 4 | 8GB | writers-app, flakeradar |
| `rust-game` | `fabro-rust-game:local` | 8 | 12GB | space-game |

The environments that carry a Rust workspace — `python-node` (lawncare-saas),
`rust-node` (writers-app, flakeradar) and `rust-game` (space-game) — run at 4 CPU /
8GB or more, because a cold cargo build has to finish inside validate's 20-minute
timeout. A repository that gains a Rust crate needs its environment's budget
raised to match before the next run, not after the first throttled build.

`resources.cpu` is a CFS **quota**, and Docker's quota does not mask the affinity mask,
so `nproc` inside a sandbox prints the host's cores whatever the cap is. Every toolchain
that sizes itself from `nproc` therefore asks for several times the CPUs it can be
granted. `fabro-environment-jobs.sh` puts the answer beside the number it has to equal:
it writes `CARGO_BUILD_JOBS` and `NEXTEST_TEST_THREADS` into the environment's `env` from
that environment's `resources.cpu`. Two values, one rule — nothing enforces the pair, so
re-run the script after changing `resources.cpu` (as #116 did for `python-node`) and
after creating an environment. A sandbox passes its `env` to every process in it, so the
agent's shell and the `run_tests`/`task_check` commands inherit it.

The images are rebuilt nightly rather than being static artefacts, because their
value is a dependency cache warmed from each repository's current lockfiles. Add
to the host crontab, clear of the schedules:

```
23 3 * * *  /home/andrew/profile-images-build/build-images.sh >> ~/.local/state/profile-images.log 2>&1
```

**LiteLLM coder deployments** — four rows, all
`openai/deepseek-v4-flash-0731-iq3-xxs`: the load-balanced `coders` group, and
one pinned group per box.

| model_name | deployment | api_base | timeout | max_parallel_requests |
|---|---|---|---|---|
| `coders` | `ee9cf2cb…` | `http://10.10.0.29:8000/v1` | **600.0** | 1 |
| `coders` | `c4504835…` | `http://10.10.0.56:8000/v1` | **600.0** | 1 |
| `coders-a` | `8be38bd3…` | `http://10.10.0.29:8000/v1` | **600.0** | 1 |
| `coders-b` | `ba5c2fc4…` | `http://10.10.0.56:8000/v1` | **600.0** | 1 |

`coders-a` and `coders-b` were created 2026-09-18 by
`./provision-coder-groups.sh`, one per box when each box had one slot; `coders-c` and
`coders-d` joined them as the second slot of each box (two-slot boxes D6). They exist so
the coder scheduler can pin a run to one **slot** by name — a run input selects a
stylesheet model, and a model is the only per-run routing lever fabro has (`docs/scheduler/00-overview-and-contracts.md`,
finding 3). The two `coders` rows are untouched and remain the fallback for every
unpinned and hand-fired run.

`timeout` was `120.0` on both `coders` rows until 2026-09-18. fabro's coder turns
averaged **95 seconds**, so the gateway was cutting the long ones — that is where the
`502 Bad Gateway` responses on `coders` came from, and the agent then retried the
whole turn. 600s is generous against the measured turn distribution while still
releasing llama.cpp's single slot on a genuinely hung upstream.

`max_parallel_requests = 1` mirrors llama.cpp's one slot per box: whoever holds
it blocks everything else for a full turn. `coders` itself still has no
affinity, so with two concurrent runs a request routinely lands on the slot the
other run is holding and waits out its whole turn. Sandcastle avoided this by
locking one repo to one instance; the two new groups are the same fix, applied
per run by the scheduler rather than per repo.

Two things about these rows are invisible to every read API, and a third gates
whether a run can reach them at all. All three break a row silently rather than
loudly:

- **`litellm_params.api_key` is mandatory and `GET /v1/model/info` never shows
  it.** The boxes are plain-http llama.cpp with no auth, so the value is a
  placeholder — but a row built from the `/v1/model/info` view alone has no
  `api_key` field at all, and then *every* call to it fails with
  `500 litellm.AuthenticationError: The api_key client option must be set`.
  That happened on the first pass of `provision-coder-groups.sh`, which copied
  the nine visible fields and watched both new groups answer 500. `/model/new`
  with a dummy `api_key` fixes it; confirm with a real completion, not a listing.
- **A virtual key's `models` allowlist gates model names independently of the
  rows.** `LITELLM_FABRO_KEY` listed seven models and neither new one, so a run
  pinned to a box would have failed with `403 key not allowed to access model`
  — verified 2026-09-18 by calling `deepseek`, a model that exists, with that
  key. Both names are now on the list. `provision-litellm-models.sh` documents
  the same trap for `high-reasoning`, which cost a live `issue-triage` fire on
  2026-09-16.
- **fabro will not route to a model its own catalog does not list**, and these
  rows are *not enough on their own* to pin a run. LiteLLM serves `coders-a`, but
  a run that asks for it fails before any call is made: `fabro model test -p
  litellm -m coders-a` answers `× Unknown model: coders-a` while only the LiteLLM
  rows exist (verified 2026-09-18). Both names need an
  `[llm.providers.litellm.models."…"]` block in `settings.toml.example` *and* in
  the live `/storage/.home/settings.toml`; both are there now, with `api_model`
  equal to the LiteLLM `model_name` and `limits`/`capabilities` copied from
  `coders`. `fabro validate` does not check the catalog — a stylesheet naming an
  unlisted model passes it — so validation cannot stand in for these blocks.
  Full recipe: `docs/issue-triage/02-fabro-model-catalog.md`.

  **These two entries need no restart.** `max_concurrent_runs` is the exception,
  not the rule: `replace_runtime_settings` (the 5s settings poll) rebuilds the LLM
  `catalog` along with the other run defaults, and only `max_concurrent_runs` is
  copied out once at startup. Verified 2026-09-18 by adding both blocks to the live
  overlay with `docker inspect -f '{{.State.StartedAt}}'` unchanged at
  `2026-09-17T15:31:24Z`, then watching a run pinned to `coders-b` reach its coder
  stage and call the box. The restart paragraph above is about the cap.

**How a run asks for a box.** Both root stylesheets carry the same rules:

```
.coder   { model: {{ inputs.coder_pool | default('coders-a') }}; reasoning_effort: medium; }
.rebase  { model: {{ inputs.coder_pool | default('coders-a') }}; reasoning_effort: medium; }
```

`backlog` has both; `pr-review` only `.rebase` (its merge-phase classes stay hosted).
`backlog`'s `.refute-fix` and `.merge-resolve` name the box the same way, and so does the
planner in `backlog` and `ralph` since the box-plan trial closed (ralph-v2 task 03, ADR 0034 D5).
It had replaced the box's `.improve` on 2026-10-21 (ADR 0030) as a hosted glm-5.3 stage that
named no box and so could not queue behind another run's lease. Every class that
does name a box must name the **same** one: the scheduler leases exactly one per run, so a
rule pointing at the other one would queue behind whoever holds it. The scheduler will pass `args.inputs.coder_pool = "coders-a"` on the intent;
a hand-fired run passes nothing and gets the pinned `coders-a` box (the both-boxes
`coders` group was retired with the LiteLLM provider, task 04). The `default()` is not
cosmetic — the stylesheet renders strict at run time, so without it a fire carrying no
`coder_pool` fails at `POST /runs` with `422 run_compile_invalid`. Verified 2026-09-18
by registering the identical package with the filter removed: `201` on the version, then
`422 run_compile_invalid` ("run intent could not be compiled: Validation failed") on a
no-input fire, against `201` for the real package.

Changing any of this needs the **master key**, not `FABRO_LITELLM_KEY`: that one is an
`internal_user` and `POST /model/update` answers 403. The master key is the
sealed secret `litellm-secrets.masterkey`, readable from the running pod:

```sh
kubectl -n litellm exec deploy/litellm -- printenv PROXY_MASTER_KEY
```

Send the **full** current `litellm_params` with only the field you mean to
change. `POST /model/update` replaces the map, so a partial body drops `api_base`,
`api_key` and `max_parallel_requests`.

Do not rebuild that map from `/v1/model/info`: it omits `api_key`, and a row
without one lists fine and 500s on every call. `GET /credentials/by_model/{id}`
is not a substitute either — it is empty for all four coder rows even though
their `litellm_params.api_key` is set. The field's *presence* (not its value,
which is encrypted at rest) is visible only in the database:

```sh
kubectl -n litellm exec litellm-db-0 -- psql -U litellm -d litellm -A -F'|' -c \
  "select model_name, k from \"LiteLLM_ProxyModelTable\", jsonb_object_keys(litellm_params) k \
   where model_name like 'coders%' order by 1, 2;"
```

A z.ai row additionally has a real credential behind it, and rebuilding it from
`/model/info` output silently creates a model with no key.

Apply it while the target box's slot is idle (`GET http://<box>:8000/slots`,
`is_processing == 0`) — that gap between turns is the safe window when a run is
live.

**Automations** — two per target repo, one for each workflow, all resolving
`workflow_source` to `andrewthetechie/fabro-workflows@main` at fire time. Read back
from the live server 2026-09-16:

| id | target | environment | auto_merge | triggers |
|---|---|---|---|---|
| `backlog-jelly-swipe` | `andrewthetechie/jelly-swipe` | `python` | — | `api:manual` enabled, `schedule:every-15m` disabled (`2-59/15 * * * *`) |
| `backlog-lawncare-saas` | `andrewthetechie/lawncare-saas` | `python-node` | — | `api:manual` enabled, `schedule:every-15m` disabled (`5-59/15 * * * *`) |
| `backlog-womens-fantasy-sports` | `andrewthetechie/womens-fantasy-sports` | `ts` | — | `api:manual` enabled, `schedule:every-15m` disabled (`8-59/15 * * * *`) |
| `backlog-writers-app` | `andrewthetechie/writers-app` | `rust-node` | — | `api:manual` enabled, `schedule:every-15m` disabled (`11-59/15 * * * *`) |
| `pr-review-jelly-swipe` | `andrewthetechie/jelly-swipe` | `python` | `true` | `api:manual` enabled — **configuration only, never fired** |
| `pr-review-lawncare-saas` | `andrewthetechie/lawncare-saas` | `python-node` | `true` | `api:manual` enabled — **configuration only, never fired** |
| `pr-review-womens-fantasy-sports` | `andrewthetechie/womens-fantasy-sports` | `ts` | `true` | `api:manual` enabled — **configuration only, never fired** |
| `pr-review-writers-app` | `andrewthetechie/writers-app` | `rust-node` | `true` | `api:manual` enabled — **configuration only, never fired** |
| `arch-review-jelly-swipe` | `andrewthetechie/jelly-swipe` | `python` | `true` | `api:manual` enabled, `schedule:twice-weekly` enabled (`0 4 * * 1,4`) |
| `arch-review-lawncare-saas` | `andrewthetechie/lawncare-saas` | `python-node` | `true` | `api:manual` enabled, `schedule:twice-weekly` enabled (`0 4 * * 2,5`) |
| `arch-review-womens-fantasy-sports` | `andrewthetechie/womens-fantasy-sports` | `ts` | `true` | `api:manual` enabled, `schedule:twice-weekly` enabled (`0 4 * * 3,6`) |
| `arch-review-writers-app` | `andrewthetechie/writers-app` | `rust-node` | `true` | `api:manual` enabled, `schedule:twice-weekly` enabled (`0 5 * * 0,3`) |

The `pr-review-*` rows are **not dead**, but nothing fires them: they are read, never
fired. Two readers remain, and both find the row by `target.repo` rather than a hardcoded
map, so a fifth repository needs no change to any graph. `pr_handoff` reads the row's
`description` for the per-repo auto-merge kill switch (the `auto_merge` token; "an absent
token is on", decision 10), and the operator's `~/bin/fabro-fire-pr-review.sh` reads
`environment_id` from it to build the run intent. Deleting a row silently breaks both.
**What used to read it was `backlog`'s `trigger_review` node**, deleted by `54c21be`
(2026-09-17) when review-and-merge moved into the backlog run itself. The rows are
genuinely fireable through the same `api:manual` trigger, but nothing fires them on a
cron.

### LiteLLM coder pool — concurrency and retry tuning

Lives in LiteLLM's Postgres (`STORE_MODEL_IN_DB=True`), not in the Helm `values.yaml`
and not in this repo. `ops/provision-litellm-models.sh` deliberately does **not** manage
these — it owns `high-reasoning` only, and it reports drift rather than correcting it.
Recorded here so a rebuild can restore them by hand.

Set 2026-09-17 after a `backlog` run lost 45 minutes to a silent inference stall
(run `01M2PKP5YJ4YSZKR5YBTQT8SE6`). Root cause: **LiteLLM was configured to send four
concurrent requests to each coder box, and each box is llama.cpp with `total_slots: 1`**.
llama.cpp does not reject the excess — it queues the task internally, with no error and
no data, so the client sees a stream that emits a few tokens and then goes silent. The
router's 600s timeout and two retries then queued *more* work onto the same saturated
slot. Sandcastle never hit this because opencode talks to one box directly; LiteLLM is
the only fan-in point in the chain.

Per-deployment, on both `coders` rows (`POST /model/update`):

| field | was | now | why |
|---|---|---|---|
| `max_parallel_requests` | 4 | **1** | matches `total_slots: 1`, read live from each box's `/props`. With 1, the router knows a box is busy and routes to the other instead of stacking. |
| `timeout` | 600.0 | **120.0** | ten minutes of silence from a single-slot box means queued, and waiting does not help. |

`/model/update` **replaces** `litellm_params` rather than merging it — setting `timeout`
alone silently dropped `max_parallel_requests`. Always send `model`, `api_base`,
`timeout` and `max_parallel_requests` together, then read `/v1/model/info` back.

Router-wide (`POST /config/update`, and these affect **every** model group):

| field | was | now | why |
|---|---|---|---|
| `routing_strategy` | `simple-shuffle` | **`least-busy`** | shuffle picks randomly, so a retry can land back on the stuck box. `least-busy` is the awareness a 2×1-slot topology needs. In-memory tracking is sufficient at `replicas: 1`; a second replica would need Redis. |
| `cooldown_time` | 5 | **60** | five seconds is too short for a wedged box to leave rotation. |
| `model_group_retry_policy` | `{}` | **`{"coders": {all 0}}`** | retrying a queued streaming request adds load to the saturated thing, and once LiteLLM has committed HTTP 200 downstream a retry cannot reach the client anyway. Scoped to `coders`; global `num_retries` stays 2. |

`model_group_retry_policy` resolves per model group and falls back to `DefaultRetries`
(`litellm/router_utils/get_retry_from_policy.py`), so `DefaultRetries: 0` alone would
suffice; the specific error types are set to 0 as well for legibility.

Preserved through both writes, and worth checking after any future change:
`fallbacks: [{"high-reasoning": ["kimi-k3"]}]` (ADR 0003's overflow), `num_retries: 2`,
`allowed_fails: 3`, router `timeout: 6000`.

Verified after the change: all six model groups (`coders`, `glm-5.3`, `glm-4.7`,
`kimi-k3`, `high-reasoning`, `long-context`, `kimi-for-coding`) return `ok` from
`fabro model test -p litellm -m <name>`, and the settings read back from
`LiteLLM_Config.router_settings` in Postgres, so they survive a pod restart.

Read the live state back with:

```sh
kubectl -n litellm exec deploy/litellm -- python3 -c '
import os,json,urllib.request
k=os.environ["PROXY_MASTER_KEY"]
r=urllib.request.Request("http://127.0.0.1:4000/v1/model/info", headers={"Authorization":"Bearer "+k})
for m in json.load(urllib.request.urlopen(r)).get("data",[]):
    if m.get("model_name")=="coders":
        li=m["litellm_params"]
        print(li.get("api_base"), "timeout=",li.get("timeout"), "mpr=",li.get("max_parallel_requests"))'
```

### Auto-merge kill switches

Both must read enabled for any merge. Both fail closed on a value that is **present and
not exactly the enabled one** — empty, `false`, `0`, `TRUE`, malformed.

**Absence is not that case.** An absent per-repo `auto_merge` token means **on**
(decision 10 — the default is on and these switches turn it off), so an untouched
`pr-review-<repo>` row is **armed**, not disarmed. An absent `FABRO_AUTO_MERGE` variable
means no `pr-review` run is created at all — no merge, but no review either — which is
why `off` writes `0` rather than deleting it.

Mid-incident this is the distinction that matters: to disarm a repo you must write
`auto_merge=false`; finding no token there does not mean somebody already disarmed it.

```sh
# one repo (flip `auto_merge` in the pr-review-<repo> row's description)
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 ./ops/fabro-auto-merge-switch.sh andrewthetechie/<repo> off

# all four (the FABRO_AUTO_MERGE server variable)
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 ./ops/fabro-auto-merge-switch.sh host off
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T fabro fabro variable get FABRO_AUTO_MERGE'
```

The same script is deployed to the host at `~/bin/fabro-auto-merge-switch.sh`, so an
incident that starts in an ssh session does not also need a checkout:

```sh
ssh andrew@10.10.0.32
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 ~/bin/fabro-auto-merge-switch.sh host off
```

`DRY_RUN` defaults to 1 and prints the current value first, including `<absent>` —
which for the host switch means every `pr-review` run will fail to compile, not that
auto-merge is off.

Neither needs a deploy or a restart; both take effect on the next run. Neither undoes
a merge that already happened. Do **not** hand-build `PATCH /api/v1/automations/{id}`
(405) or add a `labels` object on `POST` (422) — the switch lives where fabro permits
it. Do not verify the host switch with `docker exec … echo $FABRO_AUTO_MERGE` — that
reads the server container, not the run sandbox; the hop that matters is
`/tmp/fabro/auto_merge` on a real run.

`provision-server-state.sh` reports drift rather than rewriting a row, so a hand-flipped
`auto_merge=false` survives a re-provision — the property an operator relies on
mid-incident.

`backlog-writers-app` carried **no `api:manual` trigger** until 2026-09-16, so it could
not be fired through the API at all — only its disabled schedule would have started it,
and the `trigger_review` bridge that existed at the time was therefore live on three
repos rather than four. Corrected in place
with `PUT /api/v1/automations/backlog-writers-app` (`If-Match` the row's ETag; the PUT
is a full replace, so the existing row is read, the trigger added to it, and the whole
thing sent back). All four rows now match.

Nothing reported that for however long it was true, because
`provision-server-state.sh` compared only `environment_id` on a row that already
existed. It now compares the trigger set as well, on the same report-do-not-correct
discipline as the rest of the script. A schedule's `enabled` flag is deliberately
excluded — it is the operator's to set — while `api:manual` being disabled is reported,
since a disabled trigger is exactly as dead as a missing one.

Every `backlog` schedule is **disabled** — an operator decision (2026-09-14) while
development and testing continue, and re-asserted 2026-09-19 as draft 13's cutover. All
four rows already read `false`, so the cutover PUT nothing; what it added is the switch
below, which makes the state deliberate rather than a leftover. The four schedules are
**staggered** three minutes apart (ADR 0001, implemented 2026-09-16) so a re-enabled
fleet never fires four runs
in the same minute. The `pr-review` automations carry no schedule at
all by design: they are fired against a named PR, so there is nothing to poll.
The `arch-review` schedules (ADR 0012) were the first enabled schedules in this
deployment; the `dependabot` dailies (ADR 0022 D10) and, one repository at a time, the
`scout` and `merge-queue` schedules have joined them since (checked against the live
automations on 2026-11-29). Each repository runs twice a week on two fixed weekdays, 3 or 4 days
apart, and no two repositories fire in the same hour of the same day: jelly-swipe
`0 4 * * 1,4`, lawncare-saas `0 4 * * 2,5`, womens-fantasy-sports `0 4 * * 3,6`,
writers-app `0 5 * * 0,3`. `arch-review` uses only hosted models, so the coder
scheduler does not admit it. `fabro-monitor.sh` excludes these schedules from C3 and
gives an `arch-review` run 9 hours under C4 (`ARCH_STUCK_HOURS`). The four
`issue-triage` schedules stay disabled: `arch-review` triages each repository's
waiting issues, and `issue-triage` is the one-issue manual fire. Turn a review off
with `ops/fabro-automation-schedule.sh arch-review-<repo> off`.

A run that reaches the merge phase keeps its coder lease and its fabro slot until CI
settles, bounded by the 60-minute merge budget. Because admission queues rather than
rejects — fabro's own queue (ADR 0001) and the scheduler's lease table above it — work
behind two merging runs waits, it is not dropped.

The cap is **4**, raised from 2 on 2026-09-18 alongside the coder scheduler that now
owns admission (ADR 0005). It is a backstop, not an allocator: it stops a runaway, it
does not choose what runs. `issue-triage` no longer consults it at all — its
`check_capacity` stage was deleted in the same change, because every triage stage
resolves to `high-reasoning` and never to a coder instance, so the old check stood down
whenever *any* two runs existed. The value is server state, not a graph change: it lives
in the settings overlay, so changing it means editing `/storage/.home/settings.toml` in
the container and `docker compose restart fabro` — and that restart fails every in-flight
run (`docs/scheduler/00-overview-and-contracts.md`, finding 5), which is why it belongs
in a quiet window.

**Editing the overlay without restarting is worse than not editing it, because the API
will say it worked.** fabro polls `settings.toml` every 5 seconds and calls
`replace_runtime_settings`, which re-reads the file and republishes the *reported*
settings — so `GET /api/v1/settings` starts answering 4 within seconds of the edit. But
that function rewrites only five things (`manifest_run_defaults`, `manifest_run_settings`,
`server_settings`, `effective_web_url`, `catalog`). `max_concurrent_runs` is not one of
them: it is copied out of the resolved settings **once, at startup**
(`serve.rs:723` → `build_app_state`), stored as a plain `usize` on `AppState`, and read
only by the admission loop (`server.rs:4524` at `v0.354.0-nightly.0`). So after an
in-place edit the reported cap and the enforced cap disagree, and `GET /settings` — the
obvious way to check — is the one endpoint that cannot tell you.

Two consequences. First, the change that raised this cap was staged on 2026-09-18 and the
restart was taken the same evening (23:13:39Z, in a quiet window after the last in-flight
run finished), so **4 is in force** — check the start time rather than assuming, because
before that restart the overlay said 4 while the server enforced 2 for about two hours.
Second, do not verify the cap from `/settings`. Verify that the process is newer than
the file it read:

```sh
ssh andrew@<HOST> 'docker inspect -f "{{.State.StartedAt}}" fabro-fabro-1; \
  docker exec fabro-fabro-1 stat -c "%y" /storage/.home/settings.toml'
```

The container's start time must be **later** than the overlay's mtime; if it is earlier,
the file has been edited and the change is not in force. (Note the reloader *does*
rebuild the LLM `catalog`, so `[llm.providers.litellm.models.*]` entries — unlike the
cap — do take effect without a restart. Verified 2026-09-18: `coders-a`/`coders-b`
were added to the live overlay with `StartedAt` unchanged at `2026-09-17T15:31:24Z`,
and seconds later `fabro model test -p litellm -m coders-a` answered `ok` where it had
answered `Unknown model: coders-a` before.)

Confirmation that the enforced cap is still 2, and what it looks like when it is
reached — observed 2026-09-18, the day the overlay was edited to 4:

```
GET /api/v1/system/info   ->  {"active": 3, "scheduler_slots_used": 2, "total": 12}
```

A third run stays `runnable` with `queue_position: null` while two are `running`, and
nothing reports an error. `scheduler_slots_used` is the count that is capped; `active`
also counts the queued ones.

~~Two drifts~~ The drift previously recorded here (`backlog-writers-app` missing its
`api:manual` trigger) was corrected by hand on 2026-09-16; the script now compares the
full trigger set and the schedule expressions, and reports zero drift.

`provision-server-state.sh` recreates the automations. The environments above are
created by hand (step 6).

### Automation schedules

`ops/fabro-automation-schedule.sh <automation-id> <on|off>` flips the `enabled` flag on
the `schedule` triggers of one automation row and nothing else. It takes the full row id
(`backlog-jelly-swipe`), not an `owner/repo` — a repo carries three rows, with three
different schedules. `DRY_RUN=1` by default and prints the PUT it would send:

```sh
# turn the four backlog schedules off (2026-09-19, draft 13). Rows survive; this is
# what makes the coder scheduler the only thing that starts a backlog run.
for id in backlog-jelly-swipe backlog-lawncare-saas \
          backlog-womens-fantasy-sports backlog-writers-app; do
  FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 ./ops/fabro-automation-schedule.sh "$id" off
done

# the same script with `on` is the whole undo
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 ./ops/fabro-automation-schedule.sh backlog-writers-app on
```

The same script is deployed to the host at `~/bin/fabro-automation-schedule.sh`, so an
incident that starts in an ssh session does not also need a checkout:

```sh
ssh andrew@10.10.0.32
FABRO_DEV_TOKEN=<dev token> DRY_RUN=0 ~/bin/fabro-automation-schedule.sh backlog-jelly-swipe off
```

It is a GET plus a **full-body PUT** with `If-Match` on the row's `revision` because
fabro has no `PATCH /automations/{id}` (405). Three properties of that shape are worth
knowing before editing the script:

- The body must carry `workflow_source` when the row has one. A PUT that omits it does
  not preserve the old value, it unpins the source — every later fire would resolve
  against the default instead of `andrewthetechie/fabro-workflows@main`. The `jq`
  projection adds the key only when the row has one.
- Only `schedule` triggers are rewritten. `api:manual` is sent back exactly as read:
  `POST /automations/{id}/runs` answers `409 automation_api_trigger_disabled` when no
  **enabled** API trigger remains, so disabling the API trigger by accident would take
  the manual fire path down with the schedule.
- A `412` is fatal and loud. The row changed between the read and the write; the script
  exits non-zero rather than re-reading and retrying, which would silently overwrite
  whoever else edited it.

Idempotent: a row whose schedule triggers already read the wanted value is reported and
not PUT at all, so re-running the cutover is safe. Re-enabling a schedule puts a second
admission controller back on the same two boxes, which is exactly what decision 9 and
ADR 0005 exist to prevent — do it only while the scheduler is stopped.

## The coder scheduler

`ops/scheduler/` — a FastAPI service that owns admission to the two strix coder boxes (four
pools, two slots each), because fabro's own queue is FIFO-on-creation. It inventories
`agent`-labelled issues from GitHub, orders them, and creates
one `backlog` run at a time, so four automations on independent schedules stop fighting
over the coder slots — **the four schedules are off as of draft 13**, so the
scheduler is now the only producer of a `backlog` run and `ops/fabro-fire-backlog.sh` is
the manual escape hatch when it is down. Decisions and the contracts each later draft
consumes: `../docs/scheduler/00-overview-and-contracts.md`.

Today it is **draft 13 of 14**, and the host runs it: it reads `repos.toml`, inventories the
`agent`-labelled issues of every enabled repo from GitHub every 60s with conditional
requests, ranks them, serves the result on `/` (HTML), `/api/queue`, `/api/repos` and
`/api/pools` (JSON) — and **dispatches**. Every 5 seconds it takes the top-ranked item
whose repo has no run in flight, labels it `agent-in-progress`, removes `agent`, creates
and starts a real `backlog` run on a free coder instance, and records the **lease** that
makes that instance exclusive. Before choosing work it samples free space on
`/fabro-storage` (the fabro volume, mounted read-only) and `/tmp`; below
`SCHEDULER_DISPATCH_MIN_FREE_GB` (50 GB) it dispatches nothing, and it resumes at 60 GB
(ADR 0032, issue #51). Draft 09 releases that lease when the run reaches a
terminal state, requeues infra-shaped failures, and reconciles at startup. Draft 11 adds
pause and cancel controls; the queue itself is reorderable — drag a row, or its
up/down/to-top buttons — so the operator sets the exact order, and the running-instances
table shows a time-left **ETA** (subtask rate, else the repo's own average). Draft 15 adds
the per-run local-vs-hosted token and cost split on the history page. `POST
/api/dispatch-once` stays as the operator's manual
override. Every `Status, 2026-09-19` block below this one describes an earlier deploy and
is kept only as the chronology; the current state is the block immediately below.

**Status, 2026-09-19 (draft 14, session 2 — current):** drafts 01–13 are deployed and the
24-hour shakedown window is **running**, from the scheduler container's `StartedAt` of
`2026-09-19T15:29:13Z`. It was first armed at `14:55:27Z`; deploying the follow-ups below
restarted the container, which moved the unattended clock but not the work — recovery
adopted both live leases with their original `dispatched_at` and neither run paused.

Session 1 deployed at `04:18:21Z`, armed the loop for 5m8s and stopped it at `04:23:29Z`,
because both runs it dispatched died at `claim`: the node writes
`gh issue view … > /tmp/fabro/issue.json`, draft 10 deleted `acquire`, and `acquire` was the
only node that ran `mkdir -p /tmp/fabro`. `fabro-fire-backlog.sh` was broken by the same
line, so the factory had no working producer of work at all. `5fa974d` restored the `mkdir`
and two runs have cleared `claim` and `prep` since.

Three follow-ups from that failure are in the tree, not just in the log: `claim` and
`mark_stuck` are now covered by `ops/test-task-gates.sh` (137 checks, up from 82; since 2026-10-22 the gate tests in `ops/gate_tests/`); `claim`
writes `/tmp/fabro/issue_number` before any network call so `mark_stuck` can always take
the receipt off; and the receipt scan runs every 10 minutes rather than only at startup.
Evidence, the measurement recipe and the pending criteria:

What the five minutes did prove, in order: the startup recovery pass released both stale
draft-08 leases (`#350` released and not requeued, `#1195` requeued on `reason: cancelled`,
`#1197` requeued as a receipt with no lease); the first tick dispatched one run per box, one
per repo, three seconds apart; the second dispatch reused the registered workflow version;
and the 60s inventory poll answered `200` once per repo then `304` with a flat rate-limit
count. Two leases are held now (`coders-a/jelly-swipe/353`, `coders-b/lawncare-saas/2277`)
and both issues still carry `agent-in-progress`; the next start's recovery pass releases and
requeues both.

**Status, 2026-09-19 (draft 08's deploy — historical, superseded by the block above):** deployed,
acceptance run done (the dated logs are in the deployment log), and the `scheduler`
container was **stopped** — parked until draft 09. The two leases its acceptance run took
were held then, so starting that image again dispatched nothing until those rows were
cleared (*Breaking a stuck lease* below), which the draft-14 image now does by itself.

Three consequences of the draft-08 image, kept because the acceptance run is what found
them. All three are fixed in the deployed code above:

- **Nothing releases a lease.** A lease is held from dispatch until its row is deleted
  by hand (see *Breaking a stuck lease* below), so with two coder instances the loop can take
  at most two boxes and then stops dispatching on its own. It parks; it does not spin.
  Draft 09 adds release, requeue and recovery.
- **A failure after the run exists leaves an orphan.** If `POST /runs/{id}/start`
  fails, the run sits in `submitted` and never executes: the labels are rolled back and
  no lease is recorded, and the loop retries the issue on the next tick. The log line
  names the run id — cancel it with `POST /api/v1/runs/{id}/cancel`. Draft 09
  reconciles these automatically.
- **The run works a different issue than the one dispatched, until draft 10.** `acquire`
  still selects the issue itself, and the scheduler removed `agent` from its own pick
  before the run started, so the run claims the *next* `agent` issue in that repo. The
  acceptance run dispatched `jelly-swipe#350` and the run implemented `jelly-swipe#351`;
  likewise `womens-fantasy-sports#1195` / `#1197`. One dispatch therefore leaves **two**
  issues marked `agent-in-progress`, and the scheduler's pick — the one holding the lease
  — is worked by nobody. Repair it exactly as the loop repairs a failed dispatch, by hand:
  remove `agent-in-progress` and restore `agent`. That is what was done to #350 and #1195
  after the acceptance run. Draft 10 makes the two picks agree; **do not deploy draft 09
  before 10**, because 09's recovery keys on the lease's issue number and would invert —
  it would un-label the run's claim and leave the orphan.

Because of both, this draft **must not be left running unattended after its acceptance
run**. Nothing an automation reads changes when this tree changes: it is `ops/`, not
`.fabro/`.

**Status, 2026-09-19 (later the same day — historical):** drafts 10 and then 09 landed in
this tree, in that order, so the *code* no longer had the three consequences above —
`reconcile.py` releases, requeues and recovers, and the graph works only the issue it is
given. At that moment the container had not been redeployed, so the block above described
what was on the host: a stopped draft-08 image holding two leases. Superseded by the
draft-14 status block: the redeploy has happened, and the two draft-08 lease rows are gone.

**Status, 2026-09-19 (draft 11 in the tree — historical):** the tree reached 11 of 14 and
the page gained its controls. Still nothing on the host had been redeployed then. Superseded
by the draft-14 status block. Redeploying arms automatic dispatch *and* puts live mutation
buttons on an unauthenticated LAN page — see *The three controls* below.

It is a second service in the **same compose project**, so `docker compose ps` shows the
whole factory in one place and a host rebuild brings it back with everything else.

| File | What it is |
|---|---|
| `scheduler/repos.toml` | The work list: one `[[repo]]` table per target repository. `priority` is a signed integer and **smallest wins**; `environment_id` names a fabro environment; `enabled = false` keeps the row out of scheduling; `aliases` (optional) lists the repo's short names in agent prose (`wfs`), which the weekly retro's guard also withholds (ADR 0026 D9). |
| `scheduler/src/fabro_scheduler/config.py` | The parser. Fails loudly: a duplicate repo name (compared **case-insensitively** — GitHub resolves `o/Repo` and `o/repo` to one repository, and two rows for it would each be allowed an in-flight run), an unknown key, a missing `priority`, a `true` where an integer belongs — each is an error naming the key, never a silently-applied default. Two accessors, deliberately not one: `ordered_repos()` is everything loaded, for reporting; `schedulable_repos()` drops `enabled = false` and is what anything choosing the next run must read. Holds **no credential**, by rule: a config object that cannot carry a secret is one fewer thing to audit. |
| `scheduler/src/fabro_scheduler/github.py` | The two halves of the GitHub surface. The inventory is one conditional `GET /repos/{owner}/{repo}/issues?labels=agent&state=open&per_page=100` per repo: pull requests are filtered out (they come back from `/issues` too, told apart only by the presence of a `pull_request` key), as are `agent-in-progress`, `agent-stuck`, `agent-held` and `agent-split`. It returns an explicit `changed` flag, because a `304` carries no issue list and costs **zero** rate-limit quota — so it must never be read as "no work". The dispatch writes are exactly two: `add_label` and `remove_label`, which are the dispatch receipt and the queue label; ADR 0015's split jobs add `comment` and `close_issue`, used only to close a finished Split parent. `DELETE .../labels/{name}` returning `404` is **success** — the label was not there, which is what was wanted — because the rollback path is a retry. Both log the `200`/`304`/`4xx` and `x-ratelimit-remaining`, and never the token. `fetch_label_all_states` and `create_issue` (added for the weekly retro, ADR 0026) list and file issues in **this** repository whatever their state, for the retro only; they are the only calls that read a closed issue's `state_reason` and the only ones that create an issue. |
| `scheduler/src/fabro_scheduler/workflow_version.py` | `build_version_payload` and `clone_fabro_tree`. The version is rooted at **`.fabro/`** with the **graph** as its entrypoint, and both are forced: rooted at the package the `../_shared/review-merge/review-merge.fabro` import cannot resolve, and naming `workflow.toml` is a 422 (`docs/scheduler/02-fix-fire-pr-review-rooting.md` carries the exact errors). Of that root a version carries only the entrypoint's package and `workflows/_shared/` (`package_paths`, ralph-v2 01): the whole tree sat within about 100 KB of the server's 2 MiB version cap, and one oversized version stops **every** workflow's dispatch. Enumerates the directory rather than a file list, so a prompt added later cannot fail the run at admission; a non-UTF-8 file among the files that travel is refused outright (one in another package no longer stops this dispatch), and so is a symlink anywhere under `.fabro/`. The clone is one `git clone --depth 1` of `andrewthetechie/fabro-workflows@main` — public, anonymous, no credential — into a temp directory that is removed on the way out. |
| `scheduler/src/fabro_scheduler/fabro.py` | The three calls: `POST /workflow-versions`, `POST /runs` (creates, does **not** start), `POST /runs/{id}/start`. `args.inputs` is scalars only, and `issue_number` is sent as a JSON **number** because the graph guards it with a POSIX `case`. Every non-2xx raises with fabro's own `errors[0].detail`. The version id is cached by commit sha, so `main` being unchanged means one registration for many runs. `FABRO_API_TOKEN` lives here and nowhere else, and every message passes through a redactor so a `user:password@` in `FABRO_API_URL` cannot leak. |
| `scheduler/src/fabro_scheduler/split.py` | ADR 0015's two bookkeeping jobs, each once a minute from the inventory poll. `promote_held` reads each `agent-held` child's `<!-- fabro:split-child parent=… after=… -->` marker and promotes the child into the queue (`priority`, then `agent`, then remove `agent-held`) when its predecessor closed `completed`, or parks it `agent-stuck` when the predecessor closed another way; it leaves an open predecessor, `after=0` or a marker-less child alone. `close_parents` reads each `agent-split` parent's sub-issues: all children closed/completed → comment `All child issues landed.` and close completed; any child closed another way → `agent-stuck` once. Both are fail-closed and logged. |
| `scheduler/src/fabro_scheduler/store.py` | SQLite at `/data/scheduler.db`: `issue_cache` (one row per queue item), `repo_etag` (per-repo ETag, attempt/success times, last error), `label_counts` (each repo's open `agent-held`, `agent-stuck` and `needs-info` counts), `leases` (one row per leased coder pool — a slot, and a box has two of them — with `coder_pool` as the primary key), `repo_affinity` (the box each repo last ran on), draft 11's `overrides` (now the explicit queue order: a row per item the operator placed, `set_queue_order` writes ranks 0..N-1 in one transaction) `pool_state` (the **Drain** flag per pool), `scheduler_flags` (`peak_override`, the peak-hours **Override**) and `background_jobs` (the background lane's queue, one row per box-only job), plus a `box_stages` column on `leases` recording the loop's box stages from the manifest its version was registered against. `run_history` carries the local/hosted usage split columns, added to an existing DB by `_apply_migrations` (several `ALTER TABLE ... ADD COLUMN`). `first_seen` is written once and **never** rewritten — an issue could otherwise be refreshed forever and never reach the starvation ceiling. **Only a successful fetch writes a cache row**: a failed one keeps the cached items and the ETag, so an unreachable GitHub does not look like an empty queue. The lease, override and pool-state tables are the deliberate exception — they are not inventory. The `leases` primary key is what makes double-dispatch to one pool impossible: the database enforces it, not the loop. `run_summary` (the scorecard's per-run summary, issue #22) keeps the refuter's verdicts as one JSON array in the TEXT column `refute`; #92 added `hygiene_cleared`, `hygiene_unsure` and `hygiene_tampering` to every entry, NULL on a pass whose gate published none, and an older entry simply has none of the three keys, so there is no migration. |
| `scheduler/src/fabro_scheduler/queue.py` | `rank()` — the one definition of "next", shared by the page and the dispatch loop. Order: operator **Override** (ascending, so the newest bump is first), then the starvation ceiling (anything waiting longer than `T`, oldest first), then repo priority ascending, then issue number. `build_queue` joins the `overrides` table onto the cached issues, so an override is read by the same sort the loop dispatches from. |
| `scheduler/src/fabro_scheduler/inventory.py` | The 60s poll loop. One thread, four repos staggered 3s apart so they never fire in the same second — 3s and not `interval/4`, so a cold start fills the page in ~10s instead of 45. After each poll it counts the repo's open `agent-held`, `agent-stuck` and `needs-info` issues (conditional requests, so an unchanged list costs no rate budget) into `label_counts`; a failed count keeps the last one and never marks the inventory stale. |
| `scheduler/src/fabro_scheduler/lease.py` | The **Coder lease**: `Lease`, `LeaseStore` and `LeaseConflict`. `active()` reads the rows, `free_pools()` answers "leased or drained?" (the drained set now comes from `pool_state`), `acquire()` takes a box and records the repo's affinity, `release()` frees it and returns the row, `last_pool_for_repo()` is the soft-affinity tiebreak (decision 11). The exclusion itself is the table's primary key, not this class — two scheduler processes could share the file and one pool would still not be handed out twice (two pools of one box may be leased at once, which is the whole point of the two-slot boxes). Nothing here requeues an issue; that is `reconcile.py`. |
| `scheduler/src/fabro_scheduler/dispatch.py` | The **5-second dispatch loop**. `choose_next` is pure — it takes the already-ranked queue and skips any repo with a run in flight rather than idling the box — and `DispatchLoop.tick` performs the side effects for every free box it can fill. Before the receipt it samples the disk gate; when gated, it starts no coder or background run and returns an empty pass. Order: labels, create, start, lease; a failure before the run exists rolls the labels back (any `Exception`, not only fabro's, since the 2026-10-19 `OSError` escaped and orphaned six issues), and a failed repo is backed off for the rest of that tick. It owns the two `agent-in-progress` writes and the `issue_number`/`coder_pool` inputs, excludes a drained box via `pool_state`, and clears an operator override once the lease is recorded. Every dispatch also sends `lane=coder` and `box=<pool>` — the run's own pool, which the claim hook and the lane's eviction expand to the box's sibling pools (two-slot boxes D2). `tick` runs the background lane last — evict, then fill — so no coder dispatch ever waits on it. |
| `scheduler/src/fabro_scheduler/disk.py` | The **dispatch disk gate** (issue #51, ADR 0032): `DiskGate.sample()` reads `os.statvfs` on `/fabro-storage` and `/tmp`, takes the least free, and pauses new dispatch below `SCHEDULER_DISPATCH_MIN_FREE_GB` (50), resuming only above that plus `SCHEDULER_DISPATCH_DISK_HYSTERESIS_GB` (10). A transition logs once. `state()` is the document on `/health` and the page; it never samples. |
| `scheduler/src/fabro_scheduler/peak.py` | z.ai's peak hours: parses `SCHEDULER_PEAK_HOURS` and answers whether an instant is inside a dispatch block (the window minus the lead) and when it ends. Pure; `DispatchLoop.tick` and `/api/peak` call it. |
| `scheduler/src/fabro_scheduler/background.py` | The **background lane** (more-local-inference C7, ADR 0031): `BackgroundLane` evicts, fills and finishes box-only jobs, and `BoxHealth` reads strix-infer's `/health`. Every decision is pure over state the caller hands in, so a test drives a tick by hand. `evict` cancels a background run whose box's coder loop has reached a box stage, on either of the box's slots; `fill` starts one job per box only when all six conditions hold (switch on, not **every** slot of the box drained and no background job running on any of them, a loop outside a box stage read **fresh** from fabro on either slot, the box's `/health` idle for `SCHEDULER_BG_GAP_S`, `SCHEDULER_BG_SLOT_RESERVE` run slots free, and a job that fits the shortest predicted gap of the two loops); `sync` finishes, requeues or fails a running job from its fabro status; `make_room` cancels the youngest background run when a coder-loop dispatch needs the last slot. `box_views`/`state` are what the page's **Background** strip and `/api/background` render; `state`'s `queue` (running, then queued in the order `fill` tries them, then the last ten that ended) is the page's **Background jobs** table. Every `JOB_WORKFLOWS` value must also be in `workflow_version.ENTRYPOINTS`, or `dispatch_job` raises and the lane's tick fails (a test checks it). The gap table is `config.BACKGROUND_GAP_MINUTES`, **measured** on 2026-10-28 (task 12 Phase 0 step 2) from every non-box visit of the 170 `backlog`/`ralph` runs released since 10-21: the median minutes from a visit's end to the next box-stage start (or the run's end), per node; any node not in it, and any other workflow, predicts 0. Re-measure when the graphs change: the method is in the table's comment. |
| `scheduler/src/fabro_scheduler/measure.py` | Task 12's Phase 3 and Phase 4 exit numbers as one pure document (`GET /api/background/measure`): box use, endings against the baseline window, tokens and credits per planner visit, the holds, the pre-review by arm, the orientation and the flaky diagnoses. `Store.measure_rows` is the one snapshot it reads. `box_health` is the smaller document behind `GET /api/box-health`, which the monitor's C11 reads: box-stage visits, the failovers out of the box, their rate, arrivals at `openai/gpt-6.1-terra`, and (from ralph-v2 11) the Task-review miss rate. |
| `scheduler/src/fabro_scheduler/precheck.py` | The **issue precheck**'s scheduler half (more-local-inference 07, shadow mode): `PrecheckProducer` queues one `issue-precheck` job per issue for the next `SCHEDULER_PRECHECK_PER_REPO` issues of each repository in dispatch order (`next_per_repo`) and skips one whose issue left the queue; `read_marker`/`outcome_for` turn a finished run's marker into the job's `verdict=<v>` outcome. It holds and labels nothing. |
| `scheduler/src/fabro_scheduler/precheck.py` | The issue precheck's scheduler half: `PrecheckProducer`, the C6 marker reader and its outcome, and D20's holds — `hold_label`/`holding_labels`, and `release_blocked`, the inventory pass that drops `precheck-blocked` when the marker's blocker closes. |
| `scheduler/src/fabro_scheduler/flaky.py` | The **flaky investigation**'s producer (task 10): one `flaky-investigation` job per queued issue labelled `flaky-test`, and the marker reader that turns a finished run into `flaky cause=<c> run=<id>`. |
| `scheduler/src/fabro_scheduler/orientation.py` | The **repository orientation**'s producer (task 10): one `repo-orientation` job per repository per day, and the reader that turns a finished run into `orientation main=<sha12> chars=<n>` or `orientation unchanged`. |
| `scheduler/src/fabro_scheduler/calibration.py` | The **precheck calibration**'s scheduler half (pre-review-and-calibration, Part A): `CalibrationProducer` queues one `precheck-calibration` job per issue for the issue's first finished run since `SCHEDULER_CALIBRATION_SINCE`, newest first, capped at `SCHEDULER_CALIBRATION_QUEUED`; `read_record`/`outcome_for` read a finished run's verdict from its own `record` node (the package posts nothing), and `report` turns `Store.calibration_rows` into the verdict-against-outcome document behind `GET /api/background/calibration`. |
| `scheduler/src/fabro_scheduler/sharpen.py` | The **sharpen queue** (issue-sharpening 04-05, ADR 0033): `reconcile_repo` is the inventory's per-poll pass that holds an issue the precheck rated `unverifiable` (label first, then a `sharpen` row), supersedes a queued row whose text changed, releases a hold whose row is over and runs the start-up back-fill; `read_record`/`settle` turn a finished `issue-sharpen` run's `record` stage into its row's terminal state, a retry 30 minutes on (three attempts), or a requeue that is not counted (a fabro restart, an operator's cancel); `queued_in_order` is the one definition of the dispatch order the loop and the page share. |
| `scheduler/src/fabro_scheduler/pack.py` | The **context pack**'s scheduler half (more-local-inference 08): `PackProducer` queues one `context-pack` job per issue the precheck passed (`verdict=ready`), in the same window; `read_marker`/`outcome_for` record a finished run as `pack run=<id>`, which `Store.archive_and_release_lease` reads into `run_history.had_pack`. |
| `scheduler/src/fabro_scheduler/summary.py` | The run summarizer (issue #22): `summarize` reduces one released run's stage list and streamed events to a `RunSummary`. Pure, so it is tested over fixture event lines. It reads what exists only in the events: each attempt's wall time, timeouts and failure categories, provider failovers, the edge path into the run's end and `refute_gate`'s verdicts with `refute_not_met`, `refute_unverifiable_only` and `refute_ci_credited`. The node ids are per workflow (`NODES`: `backlog` reads `review_merge.refute_gate`, `ralph` its own `refute_gate`). Since #92 a verdict also carries `hygiene_cleared`, `hygiene_unsure` and `hygiene_tampering`, the diff-hygiene hits whose refuter ruling ended `legitimate`, `unsure` or `tampering`: an int or a digit string is read, and an absent key stays `None`, never 0, which is every verdict of a run whose gate published none. |
| `scheduler/src/fabro_scheduler/scorecard.py` | The scorecard computation (issue #22), pure: rows in (`Store.scorecard_rows`), a `Scorecard` out, rendered by `to_markdown` (the weekly table `fabro-scorecard.sh` prints), `to_json` (`GET /api/scorecard`) and the Metrics tab, so the three cannot disagree. A window is the runs dispatched in it, and each PR belongs to the run that opened it. For the refuter's hygiene rulings (#92) it sums the three counts over **every** verdict of a run, because in `ralph` a later round rules again, and says over how many runs: only a run whose gate published the counts carries them. It also counts **ruled merges**: PRs the workflow merged (the merge rate's own `merged_by_workflow`) that one of their runs cleared a hit for. Each ruling run is listed with its repository, PR link, run id and cleared count, so every merge that relied on a ruling can be opened and read; one confirmed bad clear reverts the rulings. A PR two runs ruled on is one ruled merge and two lines. |
| `scheduler/src/fabro_scheduler/static/app.css` | The three pages' stylesheet, hand-written and served as it is: colour tokens for the dark theme the pages ship in and the light one the masthead's toggle switches to (including the chart series slots `charts.py` uses), tables, the run's phase track and Task blocks. There is no build step. |
| `scheduler/src/fabro_scheduler/progress.py` | Pure functions behind the page's run progress: which phase and which words a stage means, each Task's state (a `ralph` list carries `status`; `backlog`'s comes from `task_index`), and the time left. For `ralph` and `ralph-v2` the estimate is what remains of plan, Tasks and review-and-merge, each a median of finished runs (`Store.ralph_stage_rows`; the same repo and workflow when there are three, else the repo, else every repo), with the per-Task cost blended toward the live run's own pace. Median error 29 minutes in the 2026-11-29 backtest of 120 runs, against 80 for elapsed-per-Task. Other workflows use `estimate_remaining`. A new graph node needs a row in its phase table, or its time is left out of the estimate. |
| `scheduler/src/fabro_scheduler/templates/queue.html` | The page: counts of what is queued, held (`agent-held`), stuck (`agent-stuck`), waiting on answers (`needs-info`) and held by the precheck; the **coder instances** (state, lease, the run's phase, one block per Task, the current stage in words, time left, and the Drain/Undrain and Cancel-run controls); the queue with per-row top/up/down controls and drag-and-drop reordering; per-repo held, stuck, needs-info and freshness; then the precheck holds, sharpening and the background lane. Banners show only when something is not normal. Each control is a real `<form method="post">`, so the buttons work with scripting off (the response is raw JSON). With scripting on, a submit is sent in the background and the content is swapped in place on the poll beat, so a drag or an opened section survives; with it off, a `<noscript>` meta refresh does the job. |
| `scheduler/src/fabro_scheduler/templates/metrics.html` | The Metrics tab, the scorecard as a page: stat tiles, week-by-week trend charts, then one window in detail. No meta-refresh, because the collector moves the numbers minutes apart and a reload would discard the operator's window. *The refuter* table carries the hygiene-ruling counts (#92): hits cleared, unsure and tampering, the runs that carry them, and the ruled-merge count. A *Ruled merges* table under it lists each ruling run with its repository, a link to the PR, the run id and the hits it cleared, and says so when no merge in the window relied on a ruling. `/metrics` is given the same `Scorecard` as `GET /api/scorecard`. |
| `scheduler/src/fabro_scheduler/app.py` | `/`, `/api/queue`, `/api/repos`, `/api/pools`, `/api/box-health`, `/api/background`, `POST /api/background/box-noop`, `/health`, `POST /api/dispatch-once`, the reorder routes `POST /api/queue/{repo}/{issue}/top|up|down` and `POST /api/queue/reorder` (the old `/bump` is kept), `POST /api/pools/{pool}/drain`, `/undrain` and `/cancel`, and `POST /theme`, which stores the operator's light-or-dark choice in a cookie the pages read at render time (dark is the default). Builds the queue page's per-instance view (the time left comes from `progress.py`) and the history token columns; `/api/repos` carries each repo's `held`, `stuck` and `needs_info` counts (`null` until read). `main` starts the inventory poller, the dispatch loop **and** the 15s release poll; every one is off in any other construction, so a test drives a tick by hand. Besides serving, `main` dispatches two offline subcommands: `resummarize` and `retro` (the weekly retro, `docs/factory-retro/`). `dispatch-once` takes `repo`, `issue_number` and `coder_pool`, refuses a pool already leased with a `409`, records the lease on the way out, and answers `503` with no `FABRO_API_TOKEN`. Every mutating route is `POST` and every one logs what it changed, because there is no auth to attribute it to. |
| `scheduler/src/fabro_scheduler/reconcile.py` | Draft 09's release/requeue/recovery, plus draft 11's one change to it: a cancel requeues. `should_requeue` keys on the failure **reason** for the two failures whose category cannot decide — `terminated` (a fabro restart, category `deterministic`) and `cancelled` (the operator's cancel, category `canceled`, one L). Both are in the run projection, so neither costs the extra events call. The `transient_infra` category path had never fired once: `last_failure_category` filtered on `event["type"] == "run.failed"` and the deployed server sends `event`, `stage.failed` and `failure.category` — three mismatches, fixed 2026-09-19, live-verified returning `deterministic`/`transient_infra` on real runs. Repairing it armed a loop, so `MAX_REQUEUES = 3` now bounds it: a requeue restores the issue at the FRONT of the queue (original `first_seen`), and fabro classifies a flaky unit test as `transient_infra`, so a recurring failure would otherwise hold a coder box forever. Past the budget the issue is released without a requeue and waits for a human. Two cadences share one thread: the fabro pass every **15s** (one cheap `GET /runs/{id}` per held lease) and the GitHub receipt scan every **10 minutes** (four uncached requests, 24/hour against 5,000). The receipt scan used to run only at startup, on the premise that only a restart could orphan a receipt; 2026-09-19 disproved that, so it repeats — and because `_dispatch` writes the receipt seconds before the run exists, a receipt must look orphaned in **two consecutive scans** before anything is written. |
| `scheduler/tests/` | `uv run pytest` from `ops/scheduler/`. GitHub and fabro faked with `respx`, SQLite in `tmp_path`, the `.fabro` tree a fixture — no network, no container, no host. The clone path is exercised against a local git repository. `test_dispatch.py` asserts the *order* of the label and run calls, not just their effect, and covers the failures that must leave nothing behind. `test_overrides.py` covers bump/drain/cancel, including that a bump beats both the ceiling and repo priority, that drain leaves a held lease alone, and that cancel never releases one itself. |
| `scheduler/Dockerfile` | Two stages. Runs as uid 1000, bakes `repos.toml` in, creates `/data` for the SQLite file, and installs `git` (draft 07 fetches `.fabro/` with a shallow clone). |

### The ralph-v2 trial (ADR 0034, ralph-v2 12)

`ralph-v2` runs beside `ralph` by issue parity (E2): at the trial's split an even issue number runs
`ralph-v2` and an odd one `ralph`, a `fast-path` issue stays on `backlog`, and a `backlog` answer
never changes. The variable and its three legal values are the `SCHEDULER_RALPH_V2_SHARE` row in
*Configuring it*; what to do with it is here.

```sh
# In ~/fabro/.env: 0 is the default and the kill switch, 50 the trial's parity, 100 all of
# `ralph`'s arm. Then recreate ONLY the scheduler; running runs finish.
SCHEDULER_RALPH_V2_SHARE=50
docker compose up -d --no-deps scheduler
```

It reaches the container only through `ops/docker-compose.yaml`'s `environment:` line: the
scheduler never reads `~/fabro/.env` as an env file, so a value that line does not name never
arrives. Turning the trial off is the same edit back to `0`: no revert and no deploy, because the
package is inert while nothing dispatches it. A requeued issue keeps its arm, because its number
does not change.

A hand fire is `WORKFLOW=ralph-v2 ~/bin/fabro-fire-ralph.sh <owner/repo> <issue>`; it takes no
lease, so the scorecard and the experiment leave it out, and E1's one run on a flakeradar issue is
the only one wanted before the switch.

The numbers are `GET /api/scorecard/workflows?format=md`, which carries two sections after the
strata table and the `## ralph` line: `## ralph-v2 trial`, the experiment's own measures, and
`## Task reviews`, the loop only v2 has. Every line's definition is
`../docs/scorecard/README.md`, one table per section; the first-round rule in that file is the one
to hold on to, because the quality measure reads what the three hosted reviewers submitted first,
never a later round or a gate's decision. The experiment, its two co-primary measures and its
result rule are *The experiment* in `../docs/plans/ralph-v2/00-overview-and-contracts.md`.

The weekly read is the same two sections plus the review tables of both arms:

```sh
./ops/fabro-trial-review.sh --arms ralph,ralph-v2 --from 2026-12-08
```

`--from` is the switch date, and nothing earlier is the trial (A7: the switch is not before
2026-12-08, because #92's two-week read of `ralph` ends that day). The three stop rules are in the
scorecard document as `stop rules`, each computed from the window and each staying `no` until its
own count is reached:

- `lease`: v2's lease-hours per zero-touch merge above 2x v1's, after 40 v2 runs.
- `merge`: v2's zero-touch merge rate 15 points below v1's, after 60 v2 runs.
- `misses`: more than 10% of the window's Task reviews missed (a reviewer with no valid result).
  The measurement is then invalid rather than negative: fix the box and restart the window.

The box's own health is the monitor's C11 `box-degraded` (*Cron — the health monitor* below): over
5% of 20 or more box-stage visits failed over, over 2% of 20 or more Task reviews were missed, or a
stage reached `openai/gpt-6.1-terra`, the chain's last rung. It reads the Task reviews v2 records,
so a box that cannot serve its reviews shows there before it shows in the trial's numbers.

### Issue sharpening (ADR 0033)

The precheck rates some issues `unverifiable`: a criterion names a command `.fabro/ci.sh` does not
run, asks for PR-description text, says "must not drop", or asks for a check only a human can make.
Their PRs merge 11-14% of the time against 41% for `ready`. The scheduler now sharpens them itself,
with no human approval. **It is always on from the deploy**; the off path is a revert and
`make deploy-scheduler`.

- **The hold.** When an issue's newest `done` precheck says `unverifiable` for its *current* body
  hash, and no `sharpen` row of the issue names that hash as `body_hash` or `applied_hash`, the
  inventory pass (`sharpen.reconcile_repo`, once a minute per repository) adds
  `precheck-unverifiable` and then inserts a `sharpen` row `queued`. The label goes first, so a pass
  that stops halfway leaves the issue held, never queued with a stale verdict. It reads neither
  `SCHEDULER_PRECHECK_HOLDS` nor `SCHEDULER_PRECHECK_HOLD_VERDICTS`, and `unverifiable` is a
  `ConfigError` in the second. The queue page lists the issue under *Held by the precheck* as
  "being sharpened (queued|running)".
- **The back-fill.** At the first pass after each scheduler start, every queued issue whose newest
  `done` precheck said `unverifiable` (any hash, or none) and that has no `sharpen` row at all is
  held. The run's `claim` decides whether the verdict still applies to the issue's text now. A second
  start finds the rows and does nothing.
- **The `sharpen` table.** One row per attempt: `state` (`queued`, `running`, then `applied`,
  `capped`, `churn`, `stale`, `cannot_sharpen`, `not_needed`, `failed` or `superseded`), `attempts`,
  `next_eligible_at`, `run_id`, `applied_hash`, `recheck`, `round`, `rule`, `transformations`,
  `box_minutes`. At most one `queued`/`running` row per issue (a partial unique index).
- **The lease.** Before any issue run in a tick, `DispatchLoop._dispatch_sharpen` takes the first
  `queued` row (the coder queue's order: repo priority, then issue number) whose `next_eligible_at`
  has passed, and starts one `issue-sharpen` run on a free undrained pool, with a `target_kind =
  'sharpen'` lease. At most one is active across the fleet. It runs through the peak-hours block, and
  not under the disk gate. It writes no `agent`, `agent-in-progress` or receipt label. The model is
  the box's `-bg` row (`coders-b` runs on `coders-a-bg`), with no hosted fallback.
- **The release.** The 15-second release poll reads the run's `record` stage. A succeeded run ends
  its row in the recorded state and removes the label. A failed, timed-out or lost run is
  retried 30 minutes later, up to three attempts, then the row ends `failed` and the label comes off.
  A fabro restart (`terminated`) or an operator's cancel requeues the row without counting an
  attempt. Nothing requeues the issue: it never left the queue's cache.
- **Cancelling one.** The pool's **Cancel run** button on the queue page (or `POST
  /api/pools/{pool}/cancel`) cancels the run; the row goes back to `queued`.
- **Releasing a stuck hold by hand.** Remove `precheck-unverifiable` from the issue on GitHub and
  set the row `superseded`:
  `docker compose exec -T scheduler python -c "import sqlite3; c = sqlite3.connect('/data/scheduler.db'); c.execute(\"UPDATE sharpen SET state='superseded' WHERE id=?\", (ID,)); c.commit()"`.
  Then the next pass holds the issue again only if its newest precheck still says `unverifiable` for a
  text no row names.
- **Reading it.** `GET :32280/api/background/measure` (`&format=md`) has a `sharpening` section:
  rows by state, rounds, transformations, `recheck` verdicts, box minutes, hold-to-release times,
  each stage's duration, and the merge rate of applied issues beside the calibration report's
  `unverifiable` and `ready` rates and the unapplied rows' rate. The queue page's *Sharpening* strip
  lists the running row, the queued rows in dispatch order and the last ten finished; the scorecard's
  *Sharpened* row and the retro's `sharpen:<state>` classes read the same rows.

### Deploying it

```sh
# a local `uv run pytest` leaves a `.venv` holding Mac binaries. It never reaches the
# image (.dockerignore), but there is no reason to send it to the host on every deploy.
rsync -a --delete --exclude '.venv' --exclude '__pycache__' --exclude '.pytest_cache' \
  ops/scheduler/ andrew@10.10.0.32:~/fabro/scheduler/
scp ops/docker-compose.yaml   andrew@10.10.0.32:~/fabro/docker-compose.yaml
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose up -d --build scheduler'
```

`up -d scheduler` names **one** service, so it never recreates `fabro` — which matters,
because a fabro restart fails every in-flight run. `--build` is what picks up a code or
`repos.toml` change; without it compose reuses the `fabro-scheduler:local` image that is
already there. `rsync --delete` is safe because nothing in `~/fabro/scheduler/` is
generated on the host — but note it *does* delete `~/fabro/scheduler.env` if that file is
inside the scheduler tree, so keep it one level up, beside `docker-compose.yaml`.

Since 2026-11-03 the scheduler service mounts `fabro-storage:/fabro-storage:ro` for the
dispatch disk gate (ADR 0032, issue #51). A deploy that changes the mount must copy the
compose file too: `make deploy-compose deploy-scheduler` (the scheduler step recreates the
container from the new compose; `make deploy-scheduler` alone uses the host's old one).

**From draft 08 on, deploying this arms automatic dispatch; from draft 09 it also
self-releases.** The container starts the 5-second dispatch loop, the 60s inventory poller
and the 15s release poll as soon as it is up, so a deploy labels issues, starts real runs,
and keeps starting them as boxes free up — the acceptance run *is* the deploy. The only
things bounding it are one in-flight run per repo, one lease per coder instance, and
fabro's own `max_concurrent_runs` backstop (8 since 2026-10-11). Draft 11 adds the mutation controls to
the page, which is the point of the draft and also the sharpest edge in the service: they
are unauthenticated on a LAN page and one of them cancels a running job. Deploy only with
the operator watching, and prefer draining a misbehaving box to cancel-cycling it.

Starting an older image with lease rows still present dispatches nothing until they are
cleared (*Breaking a stuck lease* below) or the run behind each is reconciled; the current
image does that itself on startup, which is what the draft-14 re-arm demonstrated — it
released two stale leases and requeued the two receipts behind them before dispatching
anything. Treat a deploy of this service as arming the loop: within seconds of coming up it
takes both boxes, writes `agent-in-progress` to GitHub and creates real runs.

#### The three controls

`docs/scheduler/OPERATING.md` is the short operator-facing version of this section
and the ones around it; this one carries the reasoning.

Every control on the page is a `POST`, and none of them is authenticated (decision 16).
Each one is the same call as the `curl` below; each one logs what it changed, because there
is no identity to attribute it to.

```sh
B=http://10.10.0.32:32280
R=andrewthetechie%2Fjelly-swipe      # the repo, urlencoded; an unencoded / also works

# Reorder the queue. Each one persists an explicit order (the operator's order is a
# ranked prefix; a new item lands at the back in auto order until moved). Ordering only:
# never pre-empts a running lease. Cleared when the item is dispatched.
curl -fsS -X POST "$B/api/queue/$R/123/top"      # move to the very front (was "Next")
curl -fsS -X POST "$B/api/queue/$R/123/up"       # one position earlier
curl -fsS -X POST "$B/api/queue/$R/123/down"     # one position later
# Drag-and-drop: POST the whole queue in the dragged order.
curl -fsS -X POST "$B/api/queue/reorder" \
  -H 'Content-Type: application/json' \
  -d '{"items": [{"repo": "andrewthetechie/jelly-swipe", "issue_number": 123}, ...]}'
# The original single-item bump still works (same as top for one item).
# curl -fsS -X POST "$B/api/queue/$R/123/bump"   # {"override_rank":-n}

# Drain stops NEW dispatch to one coder instance; the run already on it keeps running.
curl -fsS -X POST "$B/api/pools/coders-a/drain"              # {"drained":true}
curl -fsS -X POST "$B/api/pools/coders-a/undrain"            # {"drained":false}

# Cancel is separate from drain and ends the run now.
curl -fsS -X POST "$B/api/pools/coders-a/cancel"             # {"cancelled_run_id":"01M..."}

# The background lane: the switch, each box's state, and the jobs.
curl -fsS "$B/api/background"
# Queue one box-noop job. It exists so the lane can be measured: how fast a coder loop's
# claim takes its box back, and how often the guard fires.
curl -fsS -X POST "$B/api/background/box-noop" \
  -H 'Content-Type: application/json' -d '{"repo": "andrewthetechie/jelly-swipe"}'

# Every pool, its drain flag and its lease (draft 12's C8 condition reads this):
curl -fsS "$B/api/pools" | jq -c '.[] | {coder_pool, drained, run: .lease.run_id}'

# z.ai's peak hours pause dispatch (SCHEDULER_PEAK_HOURS). The override is one global
# switch, the page's button: it stays on, across windows and restarts, until restored.
curl -fsS "$B/api/peak"                  # {"blocking":true,"until":"...","override":false,...}
curl -fsS -X POST "$B/api/peak/override" # dispatch through peak hours
curl -fsS -X POST "$B/api/peak/restore"  # put the block back
```

Four things about **Cancel** that are not obvious:

* It calls fabro's `POST /runs/{id}/cancel` and then **stops**. It does not release the
  lease. A cancel is asynchronous for a live run (fabro answers `202`), so the box frees
  itself through draft 09's 15-second release poll, which is the one path that drops a
  lease — a natural ending and a cancel take the same route.
* The issue is **requeued**: the release path removes `agent-in-progress` and restores
  `agent`, so the next inventory poll picks it up again with its original wait. That is
  decision 15's "cancel kills the run on it and requeues the issue", and it is why
  `should_requeue` treats a `cancelled` reason as requeuable — a cancel exits before the
  graph's terminal label work, so without it the issue would keep the receipt and be
  invisible to `acquire` and to the queue.
* A `409` means either the pool has no lease (nothing to cancel) or fabro says the run was
  already over. Both are "there is nothing left to stop"; in the second case the release
  poll frees the box within 15s anyway.
* It does **not** un-drain the box. A drained instance stays drained after its run is
  cancelled, which is the point of draining it.

All of them are on `http://10.10.0.32:32280/`. The page is plain HTML with a few
lines of inline JavaScript: each button is a real `POST` form, so it works with scripting
disabled (the response is raw JSON), and with scripting on the page reloads on success and
shows the error inline otherwise.

#### The background lane: turning it off, and reading why a box is idle

The lane is **off** until an operator turns it on. To stop it, either way takes effect on
the next tick with no rebuild, and **running background runs finish** — nothing is
cancelled by turning the switch off:

```sh
# The one switch. Off is the default in code and in the compose file.
printf 'SCHEDULER_BACKGROUND=off\n' >> ~/fabro/.env     # or edit the line in place
cd ~/fabro && docker compose up -d --no-deps scheduler   # recreate only the scheduler
curl -fsS "$B/api/background" | jq -r .switch            # "off" when the container has it
```

`docker compose up` without `--no-deps` would rebuild and restart fabro too, which fails
every in-flight run; `--no-deps scheduler` is the only safe one. The variable must be in
`~/fabro/.env` or `~/fabro/scheduler.env`: the service reads its environment from the
compose `environment:` lines and `scheduler.env`, never from `.env` as an env file, so a
variable exported in the shell of whoever ran compose is not what the container sees.

The queue page's **Background** strip and `GET /api/background` are the same document. Per
**box** — one row for the two pools that share a `/health`, named `coders-a+coders-b` — it shows
the running job (kind, repo, run id) or the first reason nothing may start there, which is one
of:

| `blocked_by` | What to do about it |
|---|---|
| `switch off` | `SCHEDULER_BACKGROUND=on`, as above. |
| `every slot drained` | Every pool of the box is drained on purpose (`POST /api/pools/<pool>/undrain` when it is not), so the operator has taken the whole box outside fabro. **One** drained slot does not stop the lane: `pool_state` is the coder-dispatch switch, and a background run resolves to the box's `-bg` row, which no drain touches. |
| `loop in a box stage` | Working as intended: a coder loop is on the box — on either of its two slots. |
| `loop stages unreadable` | The lane could not read the loop's stages from fabro this tick, and an unknown state may be a box stage, so it fails closed (issue #78 split this from between-stages, which now reads as `no job fits`). Usually momentary; a box stuck here for minutes is a fabro or scheduler problem — check the scheduler log (`background: cannot read <run>'s stages`) and `fabro events <run> -p`. |
| `loop stages unknown` | The lease has no `box_stages`, so the lane fails closed. Usually a lease adopted from an older scheduler; the next dispatch replaces it. |
| `box health unknown` | `/health` did not answer. `curl http://10.10.0.29:5300/health` from the host; a box that is down reads as busy, never as idle. |
| `box busy` / `box not idle long enough` | The box is still working, or has not been quiet for `SCHEDULER_BG_GAP_S`. |
| `slots` | fabro has fewer than `SCHEDULER_BG_SLOT_RESERVE` free run slots. Normal when the factory is busy. |
| `no job queued` | The lane has nothing to run. `POST /api/background/box-noop` to measure it. |
| `no job fits` | A job is queued whose expected whole-run time is longer than the predicted gap — also the answer while a sibling loop is between stages, whose gap predicts 0 (#78). That is the gap table in `config.py`, not a fault. |
| `no gap` | A drift backstop, not an operator action: `_blocked_by` and `_gap_minutes` have disagreed, which is a scheduler bug — nothing here causes it. Capture `GET /api/background` and the scheduler log and file it. |
| `ready` | Everything holds; the next tick starts a job. |

One scheduler log line is worth knowing
(`docker logs --since 1h fabro-scheduler | grep background:`):

* `background: cancelled <run>: the coder loop is in a box stage` — an **eviction**
  (D17 layer 2). The job goes back on the queue and its `cancels` count rises; at 3 it
  needs a gap twice its own length before it is picked again. A run of evictions on one
  box means the gap table over-predicts for that stage.

The claim and the guard each print one summary line (`box-claim: … waited=<s>s
idle=<true|false|skip> … siblings=<n>`, `box-guard: … clear=<…> action=<…>`, C3 and C10), but
**fabro 0.362 records nothing a sandbox hook prints unless the hook blocks**: not in
`fabro events`, `fabro logs`, `fabro dump` or the server log (verified 2026-10-28,
more-local-inference task 12). Read the same facts from the run events instead, with
`fabro-box-claims.py` (or `--lines FILE` to count the hook's own lines, the only place
`siblings=` appears):

```sh
FABRO_API_TOKEN=$(ssh andrew@10.10.0.32 'docker exec fabro-fabro-1 cat /storage/server.dev-token') \
    ops/fabro-box-claims.py --since 2026-10-28T22:20:00Z     # --json for the raw rows
```

* A claim's wait is the gap between the `edge.selected` into a coder loop's box stage and
  that stage's `stage.started`, because `stage_start` hooks run between the two. About 2 s
  is an idle box (two idle reads, 2 s apart); 44 s or more is the 45 s deadline, the line's
  `idle=false`; under a second is `idle=skip` — the claim cancelled nothing, or a sibling
  pool's coder loop already had the box busy, so waiting could not help (two-slot boxes D4).
  The report lists every box-stage visit, which background run each claim cancelled, and
  exits 1 on an `idle=false` or an overlap. A skip is never a failure.
* An **overlap** — a box stage that began while a background run on that box had sent a
  request and not yet ended — is the one outcome the three layers exist to prevent.
* A background run cancelled before its first `agent.llm.started` was stopped by its
  guard (or by an eviction before it reached the box). A guard that could not cancel
  itself blocks its stage instead, and that *is* visible: `fabro events <run> -p` shows
  `✗ Failed hook exited with code 2`, and the job is recorded `failed`.

#### The issue precheck (more-local-inference 07, shadow mode)

A local model reads a queued issue and the code at `main`, before the factory spends hosted
credits on it, and says whether it is worth running: `ready`, `already_done`, `blocked` (on
another open issue in the repository), `contradiction` (a criterion a non-goal excludes),
`unclear`, or `unverifiable` (a criterion the pipeline cannot check or meet: a command
`.fabro/ci.sh` does not run, or PR-description text, a screenshot, a manual check; added
2026-10-31 after the night's held PRs all cited one). An `unverifiable` issue still gets a
context pack. The `issue-precheck` package posts the verdict as the issue's one precheck comment,
edited in place on a re-check:

```
<!-- fabro:precheck verdict=<v> body=<12 hex of sha256(title + "\n" + body)> main=<sha> at=<iso> run=<id> -->
```

**Shadow mode (operator decision, 2026-10-30): a verdict changes nothing.** No label, no hold,
no reordering. Each verdict is recorded as its job's outcome (`verdict=<v>`) so it can be
compared with how the issue's run ended before any verdict may keep an issue out of the queue
(task 07's holds, D20). The producer (`precheck.py`) queues one job per issue, ever, for the
next `SCHEDULER_PRECHECK_PER_REPO` issues of each repository, in dispatch order, that no coder
loop holds, and skips a queued job whose issue left the queue first (`outcome` says so). The
window is per repository because the diversity pass gives each box a different repository's
head: a window over the whole ranked queue (10, until 2026-10-31) covered only the top
repository, and lawncare-saas got no job all night while it took 7 of the 11 dispatches. A job is budgeted at 3 minutes
(`typical_box_minutes`): the first nine took 0.9-1.8 (2026-10-30).

```sh
# The prechecks and their verdicts.
curl -fsS "$B/api/background" | jq -c '.jobs[] | select(.kind == "issue-precheck") | {target, repo, state, outcome}'
# Stop queueing new ones (the lane and box-noop stay): in ~/fabro/.env, then recreate the scheduler.
SCHEDULER_BG_KINDS=box-noop
```

#### The context pack (more-local-inference 08)

A local model maps the code a queued issue will touch: files with line ranges, symbols and
their callers, tests, the commands that run them, and a draft task map for a big issue. The
`context-pack` package posts it as the issue's one context-pack comment, edited in place:

```
<!-- fabro:context-pack body=<12 hex, as the precheck's> main=<sha> at=<iso> run=<id> -->
```

Its `gate` drops every file and test path that is not in the checkout and fails a map over
8,000 characters, so a failed job posts nothing. `backlog`'s, `ralph`'s and `ralph-v2`'s `claim`
copy the newest precheck and pack comments into `/tmp/fabro/background.md` (C9), an optional
input of `decompose` and the three `plan` stages; no comment, no file, and a failed read costs
the run nothing. The producer (`pack.py`) queues one job per issue, ever, priority 3 after the
precheck, only for an issue whose precheck recorded `verdict=ready`, in the same
`SCHEDULER_PRECHECK_PER_REPO` window. A job is budgeted at 5 minutes; the first took 3.7.

**Measurement (D21).** Each issue run's `run_history` row records `had_pack` (0 or 1),
`pack_run`, and `precheck_verdict`: the newest `done` pack and precheck jobs that finished
before the run was dispatched. Join it with `run_stage_stats` for credits per `decompose` and
`plan` visit with a pack and without.

```sh
# The packs.
curl -fsS "$B/api/background" | jq -c '.jobs[] | select(.kind == "context-pack") | {target, repo, state, outcome}'
# Stop queueing new ones (the precheck stays): in ~/fabro/.env, then recreate the scheduler.
SCHEDULER_BG_KINDS=box-noop,issue-precheck
```

#### The precheck calibration (pre-review-and-calibration, Part A)

**Why.** The precheck's holds (D20) may start only once its verdicts are shown to be right, and
live prechecks answer that slowly: about 17 issue runs a day, and the first 13 verdicts were all
`ready`. The scheduler's DB already labels the finished runs since 2026-09-25 with how they
ended, so `precheck-calibration` runs the **live package's own** `prep`, `check` and `gate`
(R10 fails if either drifts) on those issues, against `main` as it stood when each run was
dispatched — `git rev-list -1 --before=<dispatched_at> origin/main`, after
`git fetch --shallow-since` deepens the sandbox clone. It posts nothing, has no `post` node, and
its GitHub permissions are `read` (a gate test fails if any script grows a writing command).

**The phrase "as it stood".** The issue text is rebuilt as of `at`: the body from GitHub's
GraphQL `userContentEdits` (the last entry created at or before `at`; its `diff` is the whole
body), the comments created before `at`. The **title** is the current one — `userContentEdits`
carries the body only. `body_changed=1` means a later edit exists. The open-issue list is
today's issues plus those closed after `at`: over-inclusion, so a legitimately cited blocker is
never dropped.

**The verdict** is read from the calibrated run, never from GitHub: the `record` node's
`context_updates` in the run's events, recorded as the job's outcome —

```
verdict=<v> raw=<v> main=<sha12> changed=<0|1|?>
```

`succeeded (no verdict)` is a run whose `gate` failed; it is listed and left out of the counts.
`changed=?` means the body was edited after `at` but no edit entry reaches back to `at`, so the
check read the current text; the row's `body_changed` is `null`.

**The producer** (`calibration.py`) keeps `SCHEDULER_CALIBRATION_QUEUED` jobs queued, priority
5 since task 10 (after the precheck, the pack, the flaky investigation and the orientation;
ahead of `box-noop`). One job per issue, for its **first**
finished run — a later run of the same issue saw a changed issue. It skips a run whose summary
is missing or not `ok`, and the endings `launch_failed`, `cancelled` and `lost`. Its `target` is
the calibrated run id, so the job row says which run it is about, and its inputs are
`{"issue_number", "at"}`. Runs that already have a job are left out by the query itself, so the
producer works back through the window one batch at a time.

**The comparison.** `GET /api/background/calibration` is the whole document; it reads the store
only.

```sh
curl -fsS "$B/api/background/calibration" | jq .
# One row per calibrated run, its verdict next to how the run ended.
curl -fsS "$B/api/background/calibration" | jq -c '.rows[] | {issue_number, verdict, outcome_class, terminal_node, pr_reason}'
# The confusion matrix: verdict x outcome class.
curl -fsS "$B/api/background/calibration" | jq .matrix
# Runs the precheck passed that ended noop, returned or stuck: the number D20 waits on.
curl -fsS "$B/api/background/calibration" | jq '.ready_unproductive'
```

Outcome classes: `merged` (`run_history.merged = 1`), `noop` (`close_noop`), `returned`
(`return_to_triage`), `stuck` (`mark_stuck`, `mark_needs_human`, `human_rescue`), `demoted`
(`demote_lane`), `held` (a PR was opened and not merged; `pr_reason` is the report's reason),
`held_architecture` (held because it implements an Architecture issue, ADR 0012: held by design,
so not an issue signal), `held_unread` (a PR with no `pr_facts` row, so no reason), `failed` (no PR,
and `terminal_node` is a mid-graph node: the run died there), and `other` (a run the store has
no row for). Per verdict, `by_class` is the whole mix
and `agrees`/`comparable` is how often it ended as the verdict implies — `already_done` →
`noop`, and `contradiction`, `unclear`, `unverifiable` → `returned`. **`blocked` has no expected
class**: the issue should not have been dispatched at all. For `unverifiable`, the row also
carries `refuter_unverifiable`: how many of those runs had a Refuter pass whose only unmet
criteria were unverifiable (`run_summary.refute`).

**Turn it on** after deploying: add `precheck-calibration` to `SCHEDULER_BG_KINDS`, then
recreate only the scheduler.

```sh
# 1. In ~/fabro/.env, add the kind to the list the compositor already passes:
SCHEDULER_BG_KINDS=box-noop,issue-precheck,context-pack,precheck-calibration
# 2. Recreate only the scheduler; running background jobs finish first.
cd ~/fabro && docker compose up -d --no-deps scheduler
```

#### The flaky investigation (more-local-inference 10)

**What it does.** For a queued issue the scout filed with `flaky-test`, a box reads what
FlakeRadar holds about the failing test or job, reads the code at `main`, and posts the likely
cause, the evidence and a proposed fix as the issue's **one marker comment**. The `backlog` or
`ralph` run that later takes the issue copies that comment into `background.md` (C9), so its
planners and its coder start from a diagnosis.

**It does not run the test, and that is the design.** Reproducing needs the repository's
`.fabro/setup.sh` and its test environment, which take longer than any gap the lane can predict
— a 30-minute job fits 5 of the 58 predicted gaps, which is why the PR doctor was retired.
FlakeRadar already holds what a reproduction would show, so the whole run is budgeted at
**8 minutes**.

**What the marker looks like** — the comment's first line, edited in place on a rerun:

```
<!-- fabro:flaky-investigation test=<id> cause=<cause> at=<iso> run=<run_id> -->
```

`test=` is FlakeRadar's id of the test **or of the job** (`unknown` when nothing resolved:
FlakeRadar does not cover the repository, or the read failed — the diagnosis then rests on the
issue and the code, and the comment says so). `cause=` is one of `timing`, `ordering`,
`shared-state`, `resource`, `network`, `environment`, `test-data`, `other`.

**How it finds its subject.** The scout names it in the issue body's first line, the C3
fingerprint: `flaky:test-<project>:<fingerprint>` for a test, `flaky:<workflow>:<job slug>` for a
job. Neither id is in the body, so `claim` looks a test up by `fingerprint` in `/api/tests`, and a
job by the issue number FlakeRadar has it linked to (`/api/jobs`' `github_issue_number`, which the
scout's write-back sets). Both are plain GETs against `FLAKERADAR_URL`, which need no token.

**The outcome string** on the job row is `flaky cause=<cause> run=<run_id>`; a run that stopped
on a current diagnosis, or posted nothing, records `succeeded (no new diagnosis)`.

**One diagnosis per issue unless the issue was edited after it**, compared with the newest
`userContentEdits.editedAt` and never `updated_at` (this package's own comment bumps that).

**Turn it on / off.** It is a kind, so add or remove `flaky-investigation` in
`SCHEDULER_BG_KINDS` and recreate the scheduler. Removing it stops new jobs; a queued job still
runs, and `GET :32280/api/background` shows them.

#### The repository orientation (more-local-inference 10, D22)

**What it does.** Once a day per repository, and sooner when `main` has moved ten commits or the
map is a day old, a box writes a map of that repository at `main` — its modules, the conventions
a change follows, where the tests live, the commands that run them, the traps — into the body of
**one pinned issue**. `backlog`'s, `ralph`'s and `ralph-v2`'s `prep` fetch that body to
`/tmp/fabro/orientation.md`, and `decompose` and `plan` read it as an optional input.

**The issue.** Titled `fabro: repository orientation`, labelled **`fabro-orientation` and
nothing else**, pinned on the run that creates it. No automation selects that label: the
scheduler's inventory is `agent`/`agent-in-progress`, `issue-triage` and `arch-review` select
`needs-triage`/`needs-info`/`architecture`, the scout and ralph's `learn` select
`scout`/`learning`, `dependabot` selects `security`, and the precheck, pack and flaky producers
read the scheduler's queue. A gate test (`ops/gate_tests/test_repo_orientation.py`) reads every
selector in the repository and fails if one names it. Do not add `agent` to it: that is the one
label that would put it in the queue.

**The marker**, the body's first line, rewritten in place:

```
<!-- fabro:orientation main=<sha> at=<iso> run=<run_id> -->
```

**How far `main` has moved** is read from `repos/O/R/compare/<old>...<new>` — never from local
history, because the sandbox clone is shallow. A compare that cannot be read re-maps rather than
stopping.

**The outcome string** is `orientation main=<sha12> chars=<n>`, or `orientation unchanged` for a
run whose `stop` found the map current.

**Turn it on / off.** A kind: add or remove `repo-orientation` in `SCHEDULER_BG_KINDS` and
recreate the scheduler. Turning it off leaves the existing map in place, and `prep` keeps
reading it: to stop that, delete the issue or its label.

**If the pin fails**, the run says so on stderr and the issue is still found by label; pin it by
hand with `gh issue pin <n>`.

#### The precheck's holds (D20), off until the calibration supports them

**What a hold is.** A precheck verdict of `already_done`, `contradiction`, `unclear` or
`blocked` can keep an issue **out of dispatch** until someone releases it. When the lane records
such a verdict (reading the issue's marker after its run succeeds) and the switch is on, the
scheduler adds one label to the issue:

| verdict | label | released by |
|---|---|---|
| `already_done` | `precheck-already-done` | a human, who removes the label |
| `contradiction` | `precheck-contradiction` | a human |
| `unclear` | `precheck-unclear` | a human |
| `blocked` | `precheck-blocked` | **the inventory**, when the marker's `blocker=<n>` issue closes |
| `unverifiable` | `precheck-unverifiable` | a human (accepted, **not** in the default set) |

**It never closes an issue, edits its body, or reorders the queue.** The label is the whole
mechanism, it is visible on GitHub, and removing it is the release. The scheduler removes exactly
one of them by itself: `precheck-blocked`, and only when the issue its marker names has closed.
A `blocked` marker written before 2026-10-31 has no `blocker=`, so nothing releases it but a
human — that is what the field was added for.

**A label holds whatever the switch says.** `SCHEDULER_PRECHECK_HOLDS=off` stops *new* holds
being applied; an issue that already carries a `precheck-*` label stays out of the queue, which
is what makes a hold an operator's decision rather than a transient. The queue page's **Held by
the precheck** table lists them with the reason.

**It ships off.** The precheck has run in shadow mode since 2026-10-30: it posts a verdict and
holds nothing. Turn it on **per verdict**, from the calibration's numbers, never all at once:

```sh
B=http://10.10.0.32:32280
# 1. For the verdict you are considering: at least 20 calibrated runs, and agrees/comparable
#    at least two thirds. `blocked` has no `agrees` (nothing says what ending a held issue
#    should have had), so read its rows by hand.
curl -fsS "$B/api/background/calibration" | jq '.verdicts[] | select(.verdict=="already_done")'
curl -fsS "$B/api/background/calibration" | jq -c '.rows[] | select(.verdict=="blocked") | {issue_number, outcome_class, terminal_node, pr_reason}'
# 2. In ~/fabro/.env, name only the verdicts you trust, then recreate the scheduler.
SCHEDULER_PRECHECK_HOLDS=on
SCHEDULER_PRECHECK_HOLD_VERDICTS=already_done
cd ~/fabro && docker compose up -d --no-deps scheduler
```

**The turn-off rule** (task 12, Phase 3): a verdict whose false-hold rate is over a third is
turned off the same way — drop it from `SCHEDULER_PRECHECK_HOLD_VERDICTS` and recreate the
scheduler. Labels already on issues stay until a human removes them: the switch was never a
release. `ready` is refused in the list, because naming it would hold every issue the precheck
approved and empty the queue.

#### Task 12's Phase 3 and Phase 4 numbers: `GET /api/background/measure`

`GET :32280/api/background/measure?days=14` computes the phase exit checks task 12 asks the
operator to read, from the scheduler's store, and `&format=md` renders the same document as one
markdown page to paste into the deployment log. Every number states its window, its `n` and what
it is compared with. Phase 3's is what ADR 0031 is accepted or rejected on.

```sh
B=http://10.10.0.32:32280
curl -fsS "$B/api/background/measure" | jq .window
curl -fsS "$B/api/background/measure" | jq '.phase_3.box_use.boxes'      # busy share vs Phase 0
curl -fsS "$B/api/background/measure" | jq '.phase_3.endings_per_100'    # window vs the 14 days before
curl -fsS "$B/api/background/measure" | jq '.phase_3.planner_visits.groups'
curl -fsS "$B/api/background/measure?format=md"
```

| Section | What it is | Read it against |
|---|---|---|
| `phase_3.box_use` | per pool per day: that pool's coder box-stage minutes, plus the lane's minutes on the box's first pool, as a share of 24 h | Phase 0's 32-39% (coders-a) and 44-48% (coders-b), quoted in the same row — and since the two-slot boxes those are one-slot-box numbers, so read a box as its pair of rows |
| `phase_3.endings_per_100` | `close_noop`, `return_to_triage`, `mark_stuck` per 100 issue runs, from `run_summary.terminal_node` | `baseline`: the 14 days before the precheck went live (2026-10-30T21:21Z) |
| `phase_3.planner_visits` | tokens and z.ai credits per `decompose` and `plan` visit | grouped by workflow, `had_pack` and the box-plan trial's arm, so a pack's effect is not confounded with the trial's |
| `phase_3.precheck_holds` | the issues carrying a `precheck-*` label, and how many were holdable | `released_at_most` is null while the switch is off: the store keeps no label history |
| `phase_4.pre_review` | hosted review visits per Task, and the `pre_review_verdict` mix, by arm | only runs dispatched at or after `SCHEDULER_PRE_REVIEW_ARM_SINCE` |
| `phase_4.orientation` | tokens per `decompose` visit, with and without a map | `had_orientation` |
| `phase_4.flaky` | diagnoses and their causes, and how the runs after one ended | the store keeps no issue labels or closed state, so "flaky-test issues closed" stays a GitHub read |

**Credits.** tokens x the glm-5.3 rates / 10,000 (input 6.9, cached input 1.7, output 24), at
50% off-peak, computed per run from its dispatch time. Only `decompose` and `plan` are priced:
the store keeps tokens per node and no node -> model map, so any other node reports tokens only
and `credits_per_visit` is null. `plan` in the box arm is not priced either, because it ran on a
box and costs no credits. The other bit is still priced at glm-5.3's rates, although `plan` has
run on the box on both bits since the box-plan trial closed (ralph-v2 task 03), so its credits
are right only for runs dispatched before that reached `main`.

**`SCHEDULER_PRE_REVIEW_ARM_SINCE`** is the first `dispatched_at` whose pre-review arm is a
measurement. Before it the arm was the ralph trial's bit, so those runs are left out. Its
default is the fix's date; **set it to the deploy's timestamp** when the fix is pushed.

#### The PR doctor (removed 2026-10-31)

Task 06's PR doctor was retired on 2026-10-30, before its first run: a run held a box for about
40 minutes, a coder run's gaps reach that length unpredictably, and its one canary job waited 23
hours without starting. Its package, `doctor.py`, the follow-up `pr-review` dispatch and its
`SCHEDULER_PR_DOCTOR_REVIEWS_PER_DAY` cap were removed on 2026-10-31. The store keeps the
columns it added (`background_jobs.review_*`, `pr_facts.doctor_marker`, the `pr` value of
`target_kind`), unused, so no database needs a migration. `docs/plans/more-local-inference/06-pr-doctor.md`
is the record of what it was.

#### Breaking a stuck lease

The normal paths out of a lease are draft 09's release poll and the page's **Cancel run**
button; deleting the row is the escape hatch for a lease whose run fabro can no longer
answer for, or for clearing draft 08's two stale rows on the host. A lease is a row:

```sh
# one pool
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T scheduler python -c "
import sqlite3; c = sqlite3.connect(\"/data/scheduler.db\")
c.execute(\"DELETE FROM leases WHERE coder_pool = ?\", (\"coders-a\",)); c.commit()"'
# every box
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T scheduler python -c "
import sqlite3; c = sqlite3.connect(\"/data/scheduler.db\")
c.execute(\"DELETE FROM leases\"); c.commit()"'
```

`repo_affinity` is deliberately left alone: it is the "which box last ran this repo"
tiebreak, not a claim. Deleting a lease row while its run is still live does **not**
stop the run and does not cancel anything — it only lets the loop put another run on
that **pool**, which is two runs on one slot: a box's two pools may both be leased, but one
pool holds one run. Delete a lease only after its run
is over, or to break a stuck state on purpose. **Cancel first, then delete** if the run is
still live and you want the box back: cancel asks fabro to stop it, the poll frees the row,
and the issue is relabelled on the way out — a delete alone skips all three.

The scheduler's two credentials live in `~/fabro/scheduler.env`, created once per host and
never re-deployed:

```sh
ssh andrew@10.10.0.32 'cd ~/fabro && umask 077 && { \
  printf "GITHUB_TOKEN=%s\n" "$(gh auth token)"; \
  printf "FABRO_API_TOKEN=%s\n" "$(docker exec fabro-fabro-1 cat /storage/server.dev-token)"; \
} > scheduler.env && chmod 600 scheduler.env'
```

The fabro token is the server's own dev token, read out of the volume rather than
retyped — fabro supports exactly one, so there is nothing to rotate independently.
`scheduler.env` is read on container start, so a change to it needs
`docker compose up -d scheduler` (not just a restart of the code).

### Verifying it

```sh
ssh andrew@10.10.0.32 'cat ~/fabro/docker-compose.yaml'   | diff - ops/docker-compose.yaml
ssh andrew@10.10.0.32 'cat ~/fabro/scheduler/repos.toml'  | diff - ops/scheduler/repos.toml
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose ps scheduler'
curl -fsS http://10.10.0.32:32280/health | jq -r '.repos[] | "\(.priority)  \(.name)"'
curl -fsS http://10.10.0.32:32280/health | jq .github
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose logs --tail 20 scheduler' \
  | grep 'github:' | tail
curl -fsS http://10.10.0.32:32280/api/repos | jq -r '.[] | "\(.items)\t\(.stale)\t\(.repo)"'
curl -fsS http://10.10.0.32:32280/api/queue \
  | jq -r '.[] | "\(.repo_priority)\t#\(.number)\t\(.repo)\t\(.waited_seconds)s"'
# draft 11: every pool, its drain flag, and the lease it holds (or null)
curl -fsS http://10.10.0.32:32280/api/pools \
  | jq -c '.[] | {coder_pool, drained, run: .lease.run_id}'
curl -fsS http://10.10.0.32:32280/health | jq .fabro

# draft 08: what it dispatched, and which boxes it holds
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose logs --tail 60 scheduler' \
  | grep -E 'dispatch:|reconcile:|override:|drain:|cancel:'
curl -fsS http://10.10.0.32:32280/ | sed -n '/Coder instances/,/<h2>Queue/p'
# the box each run is actually on — two slots per box now, so ask whether either is busy
curl -fsS http://10.10.0.29:8000/slots | jq '[.[].is_processing] | any'
curl -fsS http://10.10.0.56:8000/slots | jq '[.[].is_processing] | any'
```

`/health` prints the four rows in scheduling order and reports `github.configured` — a
**boolean**, never the token. `/api/repos` is the freshness view: `items`, `stale`, and the
ETag per repo. `/api/queue` is the ranked queue, in the order the dispatch loop reads it,
including each item's `override_rank` (null unless the operator bumped it). `/api/pools` is
the per-pool view: `drained`, the lease or `null`, and `box_host`, the local inference host
the pool runs on (from `SCHEDULER_BOX_HEALTH`, `null` outside it). Open
`http://10.10.0.32:32280/` for the page itself: the coder instances with their *Box* host
column and Drain/Undrain and Cancel-run buttons, the
queue with a **Next** button on every row, and a per-repo freshness strip.

The last check is the one that proves the conditional-request path is live: with the page
idle, the log shows each repo's first fetch as `200` and every 60s refresh after it as
`304 not modified`, with an **unchanged** `ratelimit-remaining`. A `200` on every tick means
the ETag is being dropped or corrupted; a single `304` is the whole point of the design.

The port is **32280**, beside fabro's 32276; both are LAN-only and unauthenticated
(decision 16), consistent with fabro's own API. Nothing on this surface renders either
token: `/health` reports only whether each is configured, and a missing one is a banner
on the page naming the variable rather than a crash loop.

### Dispatching by hand

`POST /api/dispatch-once` is the manual override and the oldest of the five write routes
(the other four are the page's controls, above). It creates and starts **one real run** —
a `backlog` run that will open a pull request — so it is the operator's tool, and draft
08's loop calls the same client automatically:

```sh
curl -fsS -X POST http://10.10.0.32:32280/api/dispatch-once \
  -H 'Content-Type: application/json' \
  -d '{"repo":"andrewthetechie/jelly-swipe","issue_number":123,"coder_pool":"coders-a"}' \
  | jq .
```

`coders-a`, `coders-b`, `coders-c` and `coders-d` are the only accepted pools: two slots on each
strix box, all four serving `qwen3.8-flash-next` (two-slot boxes D6; `coders-c` was the spark box
and `coders-d` the freellm router until that series). `coders` — the load-balanced group
over both boxes — is refused with a 422, because dispatching through it would put the run
back on whichever box LiteLLM picked. `environment_id` is not a parameter: it comes from
the repo's row in `repos.toml`. Other refusals: `404` for a repo that is not in
`repos.toml`, `409` for a row with `enabled = false`, `422` for anything wrong with the
body (including an extra key — a misspelling must not dispatch the wrong thing), `503`
when `FABRO_API_TOKEN` is not set, and `502` with fabro's own sentence when fabro refuses
the run.

The response is the run id plus what was sent:

```json
{"run_id":"01M...","workflow_version_id":"<64 hex>","commit_sha":"<40 hex>",
 "version_reused":false,"status":"runnable"}
```

`version_reused: false` means this call registered the version; `true` means `main` had not
moved since the last one and the cached id was reused. Registration is content-addressed,
so both are correct and neither accumulates anything. Watch the run with
`ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T fabro fabro events <run id> -p'`;
the first stage it must reach is `prep`.

**Since draft 10 the `issue_number` you send is the issue the run works.** `acquire`
still selects nothing: a `backlog` run works exactly the `issue_number` it is given and
fails closed rather than choosing (or skipping) work, so the input decides. Before draft
10 a run started this way worked whatever `acquire` picked, which is why draft 09 had to
wait for 10.

**This endpoint now takes the lease, and refuses a box that is already leased** — `409`,
with the holding repo, issue and run id in the body. Before draft 08 it could put a
second run on a single-slot instance, which is the contention the scheduler exists to
remove; it now cannot, because it reads the same `leases` table the loop writes. It
does **not** write labels: the issue a human names by hand need not be in the `agent`
queue at all, so there is nothing to restore if the dispatch fails. A hand-fire's lease is
released like any other — draft 09's poll drops it when the run reaches a terminal state —
so a `409` on the next attempt for the same pool means that run is genuinely still in
flight.

One failure leaves something behind: if `/runs/{id}/start` fails, the run is in
`submitted` and will never execute. The `502` body names it. Cancel it with
`POST /api/v1/runs/{id}/cancel`, or with the page's **Cancel run** button on the pool it
holds; draft 09's recovery reconciles a run fabro no longer knows about. The dispatch loop
leaves the same kind of orphan when its own start call fails, and says so in the log with
the run id; it also rolls the issue's labels back, so the issue is still queued and will be
tried again on the next tick.

A duplicate repo name is a hard failure, not last-wins, and it is worth seeing once:

```sh
ssh andrew@10.10.0.32 'printf "[[repo]]\nname=\"o/a\"\npriority=0\nenvironment_id=\"python\"\n[[repo]]\nname=\"o/a\"\npriority=1\nenvironment_id=\"ts\"\n" > /tmp/bad.toml \
  && docker run --rm -v /tmp/bad.toml:/tmp/bad.toml:ro fabro-scheduler:local \
     python -m fabro_scheduler --config /tmp/bad.toml; echo "exit=$?"'
```

That prints `repo[1].name: duplicate repo 'o/a', already declared at repo[0]` and
`exit=1`.

### Configuring it

Everything that is not the repo list comes from the environment, because `env_file:` is
how this project already passes per-host values:

| Variable | Default | What it does |
|---|---|---|
| `SCHEDULER_PORT` | `32280` | Both the host port compose publishes and the port the container binds. **One** variable on both sides, resolved in `environment:` as well as in `ports:`, so a value set in the shell cannot leave the mapping pointing at a closed port. |
| `FABRO_API_URL` | `http://10.10.0.32:32276/api/v1` | The base URL the fabro client (draft 07) calls. Same name and shape `fire-pr-review.sh` uses. |
| `SCHEDULER_DB` | `/data/scheduler.db` | Where SQLite lives, on the compose `scheduler-data` volume. |
| `SCHEDULER_CEILING_SECONDS` | `14400` (4h) | The starvation ceiling `T`. Anything waiting **longer** than this jumps the front of the queue regardless of repo priority. |
| `SCHEDULER_GITHUB_POLL_SECONDS` | `60` | How often each repo is polled, conditionally. |
| `SCHEDULER_RALPH_SHARE` | `0` (compose: `100`) | `ralph`'s share of the queue (ADR 0029 O2, O21, O24). **Only `0`, `50` and `100`**: `0` is the kill switch and the default (every issue to `backlog`); `50` is the trial's split (an even issue number that is not `fast-path` to `ralph`, the rest to `backlog`); `100` sends every issue that is not `fast-path` to `ralph`. A `fast-path` issue runs `backlog`'s fast lane at every share. The compose file sets it explicitly: `50` from the trial's switch on 2026-10-22, `100` since its result on 2026-11-02. Its comment has both ways back to `0`. Anything else is a `ConfigError` naming the key, because no run's history records which share produced its arm. |
| `SCHEDULER_RALPH_V2_SHARE` | `0` (compose: `0`) | `ralph-v2`'s share of the arm `SCHEDULER_RALPH_SHARE` sends to `ralph` (ralph-v2 E2, C8). **Only `0`, `50` and `100`**, for the same reason and with the same three meanings as the row above, but a narrower question: it splits only an issue that would already have run `ralph`, so `backlog`'s answer — a `fast-path` issue's included — never changes. `0` is the default here and the kill switch; `50` is the trial's parity (an even issue number runs `ralph-v2`, an odd one `ralph`); `100` sends every issue `ralph` would have worked to `ralph-v2`. The compose file ships it at `0`. Anything else is a `ConfigError` naming the key. |
| `SCHEDULER_PEAK_HOURS` | off (compose: `mon-fri 14:00-18:00 +08:00`) | z.ai's peak hours (`peak.py`): no new dispatch from `SCHEDULER_PEAK_LEAD_MINUTES` before a window opens until it closes; runs already on a box continue. Off-peak usage costs 50% of the peak credit rate (docs.z.ai/devpack/overview). Format `<days> <HH:MM>-<HH:MM> <+HH:MM>` with a fixed UTC offset (the image has no tz database), several joined by `;`, `off` to disable. An unparsable value fails startup rather than silently dispatching. The page's **Override** button (`POST /api/peak/override`, `/api/peak/restore`) lifts it until restored; `/api/dispatch-once` ignores it. The monitor's C3 and C8 read `/api/peak` and treat a paused scheduler as normal. |
| `SCHEDULER_PEAK_LEAD_MINUTES` | `15` | How long before a peak window dispatch stops, so a run does not start its hosted stages inside it. |
| `SCHEDULER_BACKGROUND` | `off` (compose: `off`) | The background lane's one switch (more-local-inference C7, D12). `on` lets a box-only run fill a coder loop's gap; `off` starts no new background run and lets running ones finish. Off by default **here and in `config.py`**: the operator turns it on in `~/fabro/.env`. Anything but `on`/`off` is a `ConfigError` naming the key, because a typo must not read as "the operator turned it off". |
| `SCHEDULER_BG_GAP_S` | `30` | How long strix-infer must report a box idle before a background run may start on it. Below this a run would land on the tail of the previous one. |
| `SCHEDULER_BG_SLOT_RESERVE` | `3` | Run slots fabro must have free — `SCHEDULER_MAX_CONCURRENT_RUNS` minus every active run, `pending` included — before a background run starts (D8). Keeps fabro's first-come run cap from being spent on background work. |
| `SCHEDULER_BOX_HEALTH` | the four pools' two `/health` URLs (compose) | The boxes in the lane, as `pool=url` pairs in the same format `fabro-io box-claim` reads. **Pools that share a URL are one box** (two-slot boxes D1), so the value says both which boxes exist and which pools are their slots; a pool no other pool shares is a one-slot box. The lane reads each URL once per tick and fills each box with at most one background run (D3). **Empty means no box is in the lane and the lane does nothing at all** — no `/health` read, no fabro call, no row. |
| `SCHEDULER_MAX_CONCURRENT_RUNS` | `8` | fabro's own `server.scheduler.max_concurrent_runs`, copied here because the scheduler can read the cap only from itself. Keep the two equal: a larger value would hand background runs slots that do not exist. |
| `SCHEDULER_DISPATCH_MIN_FREE_GB` | `50` | The dispatch disk gate (issue #51, ADR 0032): no new coder or background run starts while the least free of `SCHEDULER_DISPATCH_DISK_PATHS` is below this many GB. Absolute free space, not a percentage: a writers-app run can write 25-60 GB. The gate's state is `/health`'s `disk` field and the page; leases, release, receipt recovery and the lane's finish/evict passes keep running. |
| `SCHEDULER_DISPATCH_DISK_HYSTERESIS_GB` | `10` | The band above the minimum before dispatch resumes, so a disk parked at the line does not flap the loop. `50` + `10` means entry below 50 GB, resume at 60 GB. |
| `SCHEDULER_DISPATCH_DISK_PATHS` | `/fabro-storage,/tmp` | Comma-separated paths the gate samples; the least free wins. `/fabro-storage` is the `fabro-storage` volume mounted read-only by compose (the scheduler cannot see the host's `/`); `/tmp` is the scheduler's own temporary filesystem. Both are on the host Docker data-root filesystem, and the second catches a split mount. An empty value is the default pair; a present-but-empty list is a `ConfigError`. |
| `SCHEDULER_BG_KINDS` | every live kind (compose: `box-noop,issue-precheck,context-pack`) | Which job kinds' **producers** run, comma-separated. An unknown kind is a `ConfigError` (the removed `pr-doctor` among them). `precheck-calibration` (Part A), `flaky-investigation` and `repo-orientation` (task 10) are live kinds but **deliberately absent from the compose default**: the operator adds each after the deploy that ships its package. **No new kind turns itself on.** Turning one kind off leaves the rest of the lane alone, and a job queued by hand (`POST /api/background/box-noop`) still runs, because this gates producers and not the lane's pick (C7). |
| `SCHEDULER_CALIBRATION_QUEUED` | `4` | How many `precheck-calibration` jobs the producer keeps queued (Part A). The lane runs one background job at a time per box, so this is only how far ahead the next job is ready; `0` turns the producer off without touching the kind switch. |
| `SCHEDULER_CALIBRATION_SINCE` | `2026-09-25` | The oldest `run_history.dispatched_at` the calibration producer reaches back to, as an ISO date compared as a string prefix (both UTC). 2026-09-25 is where the scheduler's labelled run history starts. |
| `SCHEDULER_PRECHECK_HOLDS` | `off` | D20's holds, `on` or `off` (compose passes `off` too). Off means no **new** hold is applied; an issue already carrying a `precheck-*` label stays out of the queue, so turning it off never releases one. Anything but `on`/`off` is a `ConfigError`. |
| `SCHEDULER_PRE_REVIEW_ARM_SINCE` | `2026-11-01T00:00:00+00:00` | The first `dispatched_at` whose pre-review arm is a measurement (`/api/background/measure`, Phase 4). Before it the arm was the ralph trial's bit. Set it to the deploy's timestamp when Part 0's fix is pushed. |
| `SCHEDULER_PRECHECK_HOLD_VERDICTS` | `already_done,contradiction,unclear,blocked` | Which verdicts hold an issue. `unverifiable` is accepted and not in the default (a criterion the pipeline cannot check is the merge phase's question, not a reason to keep the work from starting). **`ready` is refused**: it is the absence of a hold, and naming it would take the whole queue out. An unknown name is a `ConfigError`. |
| `SCHEDULER_PRECHECK_PER_REPO` | `3` | How many of the next issues of each repository, in dispatch order, the precheck producer keeps checked (more-local-inference 07), and the context-pack producer keeps mapped once their precheck said `ready` (08). Issues a coder loop holds do not count. `0` queues none. |
| `FABRO_API_TOKEN` | — | The dispatch credential, from `~/fabro/scheduler.env`. It is fabro's **dev token**, read from `/storage/server.dev-token` in the container — fabro supports exactly one, so this cannot be rotated independently of the CLI and `discord-notify.sh`. Needed by `POST /api/dispatch-once` and by the dispatch loop: without it the endpoint answers `503`, the loop does not start, and everything else, `/health` included, works unchanged. Never logged, never rendered, never stored in SQLite. |
| `GITHUB_TOKEN` | — | The inventory's credential **and, from draft 08, the label writer's**, from `~/fabro/scheduler.env` on the host. **Not** in `~/fabro/.env`: the scheduler gets its own env file so it never receives fabro's `SESSION_SECRET`, and this repository is public, so neither belongs in `repos.toml`. It needs `issues: read` **and `issues: write`** on the four repos — the read is the inventory, the write is `agent-in-progress` and removing `agent`. A classic token's `repo` scope covers both; a fine-grained PAT must be given both. Without it the inventory is not refreshed *and* the dispatch loop does not start. Never logged, never rendered and never stored in SQLite. |

The two interval variables reject `0` and anything unparsable rather than clamping: a
zero-second poll would spend the rate limit in minutes, and a zero-second ceiling would put
every item in the starved tier and make repo priority dead configuration.

The background lane's six variables reach the container **only** through
`ops/docker-compose.yaml`'s `environment:` lines and `~/fabro/scheduler.env`: the service
does not read `.env` as an env file. A `SCHEDULER_BACKGROUND` set in the shell of whoever
ran `docker compose up` is therefore not what the container sees — set it in
`~/fabro/.env` and recreate the scheduler, which is the runbook below.

The scheduler does **not** exit when `GITHUB_TOKEN` is missing. It logs one error,
reports `github.configured: false` on `/health` (which draft 12's monitor reads), and
serves the page with a banner naming the variable. Exiting would fail the container's
healthcheck in a restart loop that says nothing about *which* variable is missing. The
same rule covers `FABRO_API_TOKEN`, reported as `fabro.configured` on `/health`: a
scheduler that can inventory work but cannot start any is a state worth being able to
see, and it is the state a fresh host is in until `scheduler.env` is written.

Either one missing also keeps the **dispatch loop** from starting, and logs which one —
half-armed is worse than unarmed, because a dispatch whose label write fails would retry
a doomed run every 5 seconds. The page says `Automatic dispatch is off in this process`
in that state, which is the at-a-glance difference between a scheduler that is merely
not dispatching and one that cannot.

`coders-a` and `coders-b` — the two per-box LiteLLM groups — are deliberately not
configurable: they are decision 12's shape for this service, and `/health` reports them so
there is no doubt which pair a run will be pinned to. The load-balanced `coders` group is
absent on purpose; dispatching through it would reintroduce the contention the scheduler
exists to remove.

`fabro-monitor.sh` watches this container through C7 (its `/health` does not answer
200) and C8 (queued work with every undrained coder pool idle for `WEDGE_MINUTES`) — both read
`SCHEDULER_URL`, default `http://127.0.0.1:32280`. C8 does not fire while `/health` reports
the disk gate paused (ADR 0032): it prints the gate's free-space numbers instead, because
a gated scheduler is not a wedged one. C7 and C8 are independent of C1:
the scheduler is a separate container, so a fabro outage neither hides nor invents a
scheduler problem, and they are evaluated even while C1 fires.

**C7/C8 are the dead-scheduler alarm now that the schedules are off.** C3 only
alarms while some automation has an enabled schedule; it reports
`inert, no enabled schedules` — confirmed live on 2026-09-19 with all four `backlog`
schedules off and all four `issue-triage` ones off too. A scheduler that is stopped raises
C7, and one that is up but has stopped dispatching raises C8 — the two conditions C3
cannot cover once nothing is scheduled. **Corrected 2026-09-19:** C7/C8 were resolved by
the draft-14 bring-up (`ok C7 scheduler: …/health 200`, `ok C8 scheduler-wedged: 27 queued,
0 of 2 pools idle`), and fired again as soon as the container was stopped on purpose, which
is what they are for. They had never actually been evaluated by cron before that day's
04:22 tick — the script that carries them was deployed at 04:08, one minute after the 04:07
tick - so the first live reading of either condition is that one.

## The factory MCP server

`ops/factory-mcp/` — a Rust MCP server (ADR 0035, issue #83) in the `~/fabro` compose
project as the `factory-mcp` service, on `:32281`. Eleven tools answer the operator's
review, troubleshooting and planning questions in one result each, capped at 8192 bytes;
the only writes are `cancel_run` and `set_pool_drain`. It reads the fabro API, the
scheduler's API (never its database), and never GitHub (ADR 0035 D7), so it needs two
credentials, both in `~/fabro/factory-mcp.env`. The contracts are `../docs/plans/factory-mcp/00-overview-and-contracts.md`,
the invariants `../docs/agents/invariants-mcp.md`, and the client side (registration,
the per-question tool map, the raw recipes) is the `factory-ops` skill.

**Creating `factory-mcp.env`.** Once per host, one whole command, never an append —
compose reads the file once per container start and a duplicate key is a value nobody
can reason about (the `scheduler.env` rule):

```sh
ssh andrew@<HOST> 'cd ~/fabro && umask 077 && { \
  printf "FACTORY_MCP_TOKEN=%s\n" "$(openssl rand -hex 32)"; \
  printf "FABRO_API_TOKEN=%s\n" "$(docker exec fabro-fabro-1 cat /storage/server.dev-token)"; \
} > factory-mcp.env && chmod 600 factory-mcp.env'
```

- `FACTORY_MCP_TOKEN` is the server's own bearer token, fresh from `openssl rand -hex 32`.
- `FABRO_API_TOKEN` is the same command `scheduler.env` uses: the server's one dev token,
  read out of the volume rather than retyped.

Keep the file quote-free `KEY=value` — no quotes around the values. The `factory-ops`
skill's Setup extracts `FACTORY_MCP_TOKEN` with `sed`, and a quoted value would reach
the client with its quotes on. Confirm the names with `grep -c . ~/fabro/factory-mcp.env`
— two, and never the values. Then the Mac's copy (the smoke step and the client
registrations read it):

```sh
ssh andrew@<HOST> 'sed -n s/^FACTORY_MCP_TOKEN=//p ~/fabro/factory-mcp.env' \
  > ~/.fabro-deploy/factory-mcp.token && chmod 600 ~/.fabro-deploy/factory-mcp.token
```

**Deploying and verifying.** `make deploy-mcp` (part of `make deploy`, run after the
scheduler step) rsyncs `ops/factory-mcp/` to `~/fabro/factory-mcp/`, rebuilds and
recreates only this container with `docker compose up -d --build --no-deps factory-mcp`,
and waits up to 60 s for `/health`. It dies when `~/fabro/factory-mcp.env` is missing.
`make verify-host` reports the tree (an rsync dry run), the build stamp and `/health`.
`make check-host` ends with `factory-mcp/smoke.py` against the live server: `/health`,
the 401 without a token, and one authenticated session — the auth path proven end to
end, with the token read from `~/.fabro-deploy/factory-mcp.token` and never printed.

**Turning the writes off.** Set `FACTORY_MCP_READONLY=1` in `~/fabro/.env`, then
`docker compose up -d --no-deps factory-mcp`. Both write tools then answer `read_only`
before any upstream call; the ten read tools are untouched. This is a guard against a
client's mistake, not a boundary: the scheduler's API on `:32280` takes the same POSTs
from any LAN host with no token (ADR 0035 D4).

**Rotating `FACTORY_MCP_TOKEN`.** Re-run the creation command above (a fresh
`openssl rand -hex 32`, the fabro token re-read the same way — never an append or
an in-place edit of one line), recreate the container with
`docker compose up -d --no-deps factory-mcp` so it re-reads the env file, then re-create
`~/.fabro-deploy/factory-mcp.token` and re-register the clients: Claude Code stored the
expanded header, so a registration made with the old token keeps sending it. The first
symptom of a missed client is every tool call failing at once with 401s.

## Upgrading the server

`FABRO_VERSION` in `~/fabro/.env` pins the image tag. Keep it pinned: `nightly` is a
moving tag, so an unpinned host upgrades itself on the next pull with no decision
behind it.

A fabro upgrade applies SQLite migrations to `/storage/db/fabro.sqlite3`, and the
previous binary **refuses to start** against a migrated database
(`migration <id> was previously applied but is missing in the resolved migrations`).
So rolling back is a database restore, not a tag change. Upgrade deliberately:

```sh
ssh andrew@<HOST>
cd ~/fabro
docker compose exec -T fabro fabro --version          # record the rollback point
docker compose ps                                     # confirm healthy before starting
sed -i 's/^FABRO_VERSION=.*/FABRO_VERSION=<new tag>/' .env
docker compose pull && docker compose up -d
sleep 10 && docker compose ps                         # must read "healthy", not "restarting"
docker compose logs --tail 40 fabro
```

Then re-validate both workflows against the new binary before trusting it — a version
bump can change parsing or validation:

```sh
docker compose exec -T fabro fabro validate /tmp/check/workflows/backlog/workflow.toml
docker compose exec -T fabro fabro validate /tmp/check/workflows/pr-review/workflow.toml
```

**Rollback**, when the new version crash-loops:

```sh
cd ~/fabro && docker compose stop
docker run --rm -v fabro_fabro-storage:/s alpine sh -c '
  cd /s/db
  cp -p fabro.sqlite3 fabro.sqlite3.migrated-<migration id>.bak   # keep the migrated db
  cp -p fabro.sqlite3.pre-migration.bak fabro.sqlite3
  chown 1000:1000 fabro.sqlite3 && chmod 600 fabro.sqlite3
  rm -f fabro.sqlite3-shm fabro.sqlite3-wal'
sed -i 's/^FABRO_VERSION=.*/FABRO_VERSION=<old tag>/' .env
docker compose up -d
```

fabro writes `fabro.sqlite3.pre-migration.bak` itself, immediately before migrating.
Removing the stale `-shm`/`-wal` files matters: they belong to the newer schema and
leave the restored database inconsistent. Pin to a **versioned** tag on the way back,
never a locally retagged `nightly` — a retag is invisible and the next pull silently
undoes it.

Known bad: nightly **0.357.x** applied migration `2026091101`, then crash-looped on
run-history activation with `stored run summary <id> has inconsistent field
summary_json`. Attempted and rolled back 2026-09-15.

The host reached **0.362.0-nightly.0** on 2026-09-25 by dropping fabro's run history
(0.362's run-history activation rejects every stored 0.354 run) and rewriting the
four direct providers to `codecs = [...]` — `docs/fabro-upgrade/` holds the series.

**Before any upgrade**, do these in order:
1. **Rehearse on a copy.** Start a throwaway container+volume on today's database and
   overlay (`docs/fabro-upgrade/02-rehearsal.md` is the template). This is the gate:
   it is where a migration or catalog rejection surfaces without stopping production.
2. **Take a stopped-state volume tarball** (`docker compose stop fabro`, then tar the
   `fabro_fabro-storage` volume) — the reversal point, `docs/fabro-upgrade/04-step 4`.
3. **Diff the catalog schema** (`codec` vs `codecs`, the protocol adapter ids) and fix
   the overlay before the new binary boots.
4. **Confirm the new version's startup run-history activation passes on the copy** with
   `source_runs=0`, so the production boot is a repeat of something that already worked.

The rollback block above is still correct; `~/fabro-archive/0354/REVERSAL.md` on the
host is the worked example from the 0.362 upgrade.

## Cron — sweepers

```sh
( crontab -l 2>/dev/null; \
  echo '17 4 * * * DRY_RUN=0 /home/andrew/bin/fabro-branch-sweep.sh >> /home/andrew/.local/state/fabro-branch-sweep.log 2>&1' \
) | crontab -
crontab -l
```

04:17 daily. `DRY_RUN=0` (the script defaults to dry-run). Log rotates by hand when it
grows: `: > ~/.local/state/fabro-branch-sweep.log`.

```sh
( crontab -l 2>/dev/null; \
  echo '43 * * * * DRY_RUN=0 /home/andrew/bin/fabro-sandbox-sweep.sh >> /home/andrew/.local/state/fabro-sandbox-sweep.log 2>&1' \
) | crontab -
```

Hourly at :43, so the 04:43 pass follows the 04:17 branch sweep. It replaced the daily
04:43 pass on 2026-11-03 (issue #50): a fixed grace held 500 GB+ of writers-app `backlog`
sandboxes on 2026-10-19 and the disk filled. The script is idempotent and cheap when
nothing is past grace (one `keep` line per container, no removal), and a pressure pass now
checks `df` every hour instead of once a day. Cron redirects the output, so a nonzero
exit shows up as a `FAIL  disk pressure` line in
`~/.local/state/fabro-sandbox-sweep.log`; that is the line to read.

```sh
( crontab -l 2>/dev/null; \
  echo '07 5 * * * DRY_RUN=0 /home/andrew/bin/fabro-run-prune.sh >> /home/andrew/.local/state/fabro-run-prune.log 2>&1' \
) | crontab -
```

05:07 daily (installed by task 09's runbook, not by `make deploy`). It prunes only `merge-queue`
runs older than 7 days, so the run store does not grow by 288 runs a day. First it archives every
`succeeded` `merge-queue` run (2026-10-15), so the fabro UI's run list stays short. Preview with
`~/bin/fabro-run-prune.sh` (dry run).

## Cron — the health monitor

```sh
( crontab -l 2>/dev/null; \
  echo '7-59/15 * * * * DRY_RUN=0 /home/andrew/bin/fabro-monitor.sh >> /home/andrew/.local/state/fabro-monitor.log 2>&1' \
) | crontab -
```

Every 15 minutes at offset 7 — it never shares a minute with a backlog fire
(`2/5/8/11-59/15`) and lands between the triage fires (`:30/:35/:40/:45`).
`fabro-monitor.sh` is the third member of the sweeper pattern and the only
thing on the host that watches the *gaps between runs*: a dead container, a
dead API, a dead scheduler, a scheduler that answers but never dispatches, a run
wedged non-terminal, an empty `agent` queue across the four repos, a full disk, a
background lane that has not started anything while jobs wait. It
never alerts on a failed run — that stays with the hooks (`discord-notify.sh`),
which see the run context it cannot (ADR 0004,
`../docs/adr/0004-monitoring-is-out-of-band.md`).

- **Log:** `~/.local/state/fabro-monitor.log` — one `ok`/`skip` line per
  condition per run; a silent log means a dead monitor, not a healthy host.
  Rotate by hand when it grows.
- **State:** `~/.local/state/fabro-monitor.state` — one `C<n>=<epoch>` line
  per firing condition (dedup: re-alert 4h, starvation 7d, disk,
  background-starved and box-degraded 24h). C8 also
  keeps a `C8_since=<epoch>` line: the first qualifying sample of the current
  wedge window, cleared the moment a sample stops qualifying. Absent or empty
  when nothing is firing; a clean tick writes no file at all.
- **Knobs** (force a condition without breaking anything real):
  `DISK_PCT=1` fires C6, `FABRO_PORT=1` fires C2, `IDLE_HOURS=0` fires C3
  once a schedule is enabled and some undrained coder pool is idle, `SCHEDULER_URL=http://127.0.0.1:1` fires C7, and
  `WEDGE_MINUTES=0` fires C8 on the first qualifying sample, and
  `BG_STARVE_HOURS=0` fires C10. `DRY_RUN=1` (the
  default) prints the alerts it would send and writes nothing.
- **Drained coder pools are normal** (2026-10-20): the operator drains pools to use
  those boxes outside fabro. C3 stays quiet while every undrained pool's lease names
  a run fabro lists as active: no new run can start, so a 2h gap means "full", not
  "dead". It prints `ok C3 … the scheduler is full (…)` instead. A lease on a run
  that has ended does not count as busy. C8 counts only undrained pools, so two idle
  pools with two drained is a wedge. Every pool drained fires neither. C3 and C8 read
  one `/api/pools` sample; when it is unreadable, C3 judges by run age alone and C8 skips.
- **C7 suppresses C8, C10 and C11**, exactly as C1 suppresses C2's connection failures: an
  unreachable scheduler cannot answer "queued work, idle boxes", "what has the lane
  started" or "how often did a box stage fail over", so C7 reports the cause and the
  three are skipped, not evaluated. C7, C8, C10 and C11 are evaluated even when C1 is
  firing or the fabro API is unreachable.
- **C10 background-starved** (2026-11-12): the lane is on, nothing is running on any box,
  and the oldest queued job is older than `BG_STARVE_HOURS` (6). Every *other* alarm is
  blind to this state — a queued background job has no run for C4, C8 is quiet because the
  coder pools are busy, and the producers keep queueing — which is how the lane sat still
  for two hours with 18 jobs queued after the two-slot cutover, when a drained second slot
  of each box read as "the box is gone" (`blocked_by: drained`). The message carries each
  box's `blocked_by`, which is the diagnosis. 🟠, not 🔴: a genuinely slammed factory
  starves the lane for a while and recovers by itself. The window is the job's own age, so
  a fresh burst of queued work cannot fire it.
- **C11 box-degraded** (2026-11-24, E17): the box should rarely or never fall back, but a
  fallback is not an error — the session continues on the next model in
  `[run.model.fallbacks]`, so no in-run hook can report one. Every box failover of the month
  before 2026-11-24 happened on 11-13..11-16, minutes apart, and nothing said a word. The
  scheduler's `GET /api/box-health?hours=24` counts them (`measure.box_health`): `visits` is
  the box-stage visits that ran on the box, `failovers` the chain hops out of it, `terra`
  the arrivals at `openai/gpt-6.1-terra`, the last rung. C11 fires when `failovers/visits`
  is over 5% of 20 or more visits, when more than 2% of 20 or more Task reviews were
  missed, or when `terra` is above zero; the message names each condition that held, with
  its numbers. The review counts come from `run_task_reviews` (ralph-v2 11), two reviewers a
  round, so a window with no `ralph-v2` run reads 0 reviews and no rate, and the `>= 20`
  guard is what keeps a quiet window from reading as a healthy miss rate. 🟠 and 24h,
  because a fallback costs money rather than breaking a run, and a null count is not a
  held condition.
- The condition table, thresholds, and message contract: `fabro-monitor.sh`'s header
  comment. An optional dead-man's
  heartbeat (`FABRO_HEARTBEAT_URL`) is supported by the script but **not
  configured — declined by the operator** (turn-it-on task 03 skipped): host
  death therefore looks like silence, and the runbook carries the manual
  two-minute disambiguation.

## Cron — the weekly retro

```sh
( crontab -l 2>/dev/null; \
  echo '0 12 * * 1 /home/andrew/bin/fabro-retro.sh >> /home/andrew/.local/state/fabro-retro.log 2>&1' \
) | crontab -
```

12:00 UTC every Monday, over the previous ISO week. Installed by task 07's runbook,
never by `make deploy`. This line is **the dry run** (`fabro-retro.sh` defaults to
`DRY_RUN=1`): it reads GitHub, prints the message and posts it to Discord, and files
nothing. Go live with the second line once that first message reads correctly:

```sh
( crontab -l 2>/dev/null; \
  echo '0 12 * * 1 DRY_RUN=0 /home/andrew/bin/fabro-retro.sh >> /home/andrew/.local/state/fabro-retro.log 2>&1' \
) | crontab -
```

By hand, without posting (the message still lands in the terminal):

```sh
NO_POST=1 ~/bin/fabro-retro.sh
NO_POST=1 WEEK_OF=2026-10-05 ~/bin/fabro-retro.sh   # an earlier ISO week
```

See `../docs/factory-retro/00-overview-and-contracts.md` (C8) and
`../docs/adr/0026-weekly-retro-files-issues.md`. The subcommand's stderr and the
wrapper's warnings go to the log; stdout is the Discord message only.

**Your decisions are the issues' states** (ADR 0026 D4). Leave a retro issue open and each
week adds a comment. Close it as completed when fixed; a recurrence in a later week files a
regression. Close it as **not planned** to silence the class for good: the Discord line then
says `silenced: #N`, no slot is used, and reopening the issue brings it back.

To silence a known class **before** the retro files it (a known cause you will not act on),
create the issue yourself with the label and the class's marker, then close it. The key is
the one the Discord line or the cron log names (`retro: N. <kind> <key>`):

```sh
key='failover:kimi/kimi-k3:access_denied'
url=$(gh issue create -R andrewthetechie/fabro-workflows --label retro \
  --title "retro: $key (known, not planned)" \
  --body "<!-- fabro:retro-class $key -->
Known and accepted; closed as not planned so the weekly retro silences it.")
gh issue close "$url" --reason "not planned"
```

#41 is the first: the Kimi weekly quota.

## Sandbox containers — fabro stops them, nothing removes them

Fabro creates one `fabro-run-<run_id>` container per run and stops it on terminal. It
never removes it. Measured 2026-09-16: **165 containers**, `docker system df` reporting
**16.17 GB reclaimable (94% of container storage)**, oldest three days old, one per run
forever. First sweep removed 148 and freed **8 GB** of disk — less than the 16.8 GB that
`docker ps --size` reports for writable layers, because that figure counts shared layers
once per container.

`stop_on_terminal` is **not** broken, which was the earlier reading of this. 164 of the
165 were `Exited (137)` with `FinishedAt` matching their run's `completed_at` to the
millisecond. The one still `Up` had stopped correctly at 15:19:11 on 2026-09-15 and was
started again **by hand** at 16:51:35 the same day, during the debugging session on the
run that exposed the pr-review reporting bug — `RestartPolicy=no`, `RestartCount=0`, so
Docker did not do it. There was no leak in fabro's stop path; there was a janitor missing
from this tree. That reading was right about fabro and wrong about the containers: a
running sandbox of a finished run turned out to be real after all, and this tree was the
one starting them. See *Resurrected sandboxes* below.

`fabro-sandbox-sweep.sh` is that janitor. A **running** container it leaves alone unless
it is older than `MAX_RUNNING_HOURS`: it is either an in-flight run or a sandbox someone
deliberately restarted to look inside, and killing the second one silently is worse than
leaving it. Under the limit it reports and moves on; past it, it is the resurrection
below, and the sweep stops the container, removes it, and says so with a `WARN`.

A fixed grace alone could not protect this disk. On 2026-10-19 `/` filled: 383 stopped
sandboxes held 724 GB reclaimable, 778 GB of it in writers-app `backlog` sandboxes at
22–62 GB each, and the 04:43Z sweep removed 0 and kept 152 within grace. The grace is
still the normal rule, and **disk pressure overrides it**: at `PRESSURE_PCT` (70) the
sweep removes stopped sandboxes oldest `FinishedAt` first, ignoring the grace, re-reading
`df` after each removal, until use is below `TARGET_PCT` (60). It never removes one
stopped less than `MIN_GRACE_MINUTES` (30) ago — the sandbox of a run that just failed
must still be openable — and if it cannot reach the target (typically the floor, or a
failed remove) it logs `FAIL  disk pressure` and exits nonzero. Cron redirects both
streams, so that log line is the signal; the monitor's C6 alert at 85% is the independent
backstop. An oversized writable layer over `BIG_GB` (5) gets `BIG_GRACE_HOURS` (2)
instead of `GRACE_HOURS` (24). `fabro-monitor.sh`'s C6
alert stays at `DISK_PCT=85` on purpose: 70 is where the sweep acts, 85 is where a human
is told it could not.

`/storage/scratch` inside the server container accumulates the same way — 178
directories, 9.6 MB. Left alone: at that rate it is not worth a script.

### Resurrected sandboxes — a read starts a stopped container, and nothing stops it twice

**`GET /runs/{id}/sandbox/file` on a STOPPED sandbox starts it again** (docker provider,
0.362.0-nightly.0, verified 2026-11-11 — even when the read 404s). A live run stops its
own sandbox, so a read that lands after the terminal state leaves a container `Up` with no
worker left to stop it. Nothing then removes it: the sweep's rule 2 kept every one.

Twice, from this tree:

* **2026-09-26 → 10-01, the run probe.** A lease outlives its run by up to one reconcile
  poll, and a beat landing in that window read `/tmp/fabro/tasks.json`. 14 succeeded runs
  held running containers for days — each restarted 0.3–11 s after fabro stopped it.
  Fixed by `aeb94e4`: `probe.py` reads the run's status kind first and skips both file
  reads once it is terminal.
* **2026-10-21 → 11-11, the scorecard collector.** `de3b2a7` added `_task_sources`, which
  reads the same `tasks.json` — and `collector.py` summarizes **released** runs by design,
  so it read every one of them. Not the probe's window: the collector's own 2-minute
  `SETTLE`. 34 succeeded `ralph` runs on 2026-11-11 alone were sitting on live containers
  0.3–41 h old; 112 containers and 82% of `/` before a human reaped them by hand. Fixed
  by moving the read to the live probe, which stores the counts on the lease and carries
  them into `run_history.task_sources` at release. Twice is the rule: **`probe.py` is now
  the only reader of a sandbox in this service** — see the row in `invariants-host.md`.

Two defences so a third repeat is loud instead of geological:

* **C9 `leaked-sandbox`** in `fabro-monitor.sh` — a running `fabro-run-*` container whose
  run is terminal, checked every 15 minutes against the live-run list C4 already fetched.
  That is day one of a leak, not day three of a full disk.
* **`MAX_RUNNING_HOURS` (48)** in the sweep — a running sandbox older than that is stopped
  and removed with a `WARN`. 48 h is above the longest run ever measured here (17.2 h, a
  `ralph` run, over 800 recent runs; p99 14.5 h), with room for `ralph-v2`, whose Task
  reviews add about 3 h to a run's average, so it cannot cut a real run off; under
  disk pressure the limit tightens to `PRESSURE_RUNNING_HOURS` (36).

The age rule is deliberately blunt — an age, not a run lookup — so the sweep still reads
nothing from the fabro API and needs no token. Making it ask *"is this run terminal?"* is
the obvious upgrade for whoever wants it.

```sh
DRY_RUN=1 ~/bin/fabro-sandbox-sweep.sh                 # default: dry run, 24h grace
DRY_RUN=0 ~/bin/fabro-sandbox-sweep.sh                 # remove
DRY_RUN=0 GRACE_HOURS=168 ~/bin/fabro-sandbox-sweep.sh # keep a week of post-mortems
DRY_RUN=1 PRESSURE_PCT=60 TARGET_PCT=50 ~/bin/fabro-sandbox-sweep.sh  # earlier pressure
DRY_RUN=1 MAX_RUNNING_HOURS=6 ~/bin/fabro-sandbox-sweep.sh  # exercise rule 2 (can kill a live run)
```

The dry run names the rule that would remove each container — `(grace)`, `(big)`,
`(pressure)` or `(stale-running)` — and its summary reports the bytes it would free and the
`df` use before and simulated after. A real pass reports the same, with `df` re-read after
the last removal.

Skip rules (mechanical, no judgment): the name must be exactly
`fabro-run-<26-char ULID>`, which is what keeps `fabro-fabro-1` and this host's
unrelated `sandcastle-*` containers out of reach — a substring filter would not;
running containers are never touched; containers that never ran are left alone; anything
stopped within `MIN_GRACE_MINUTES` is kept even under pressure; and in normal mode
anything stopped within its grace (`GRACE_HOURS`, or `BIG_GRACE_HOURS` when oversized) is
kept, because the sandbox of the run that just failed is the one you want to open.

## Sweeper usage

```sh
DRY_RUN=1 ~/bin/fabro-branch-sweep.sh            # default: dry run, 24h grace
DRY_RUN=0 RUN_GRACE_HOURS=1 WORK_GRACE_HOURS=24 ~/bin/fabro-branch-sweep.sh  # backfill
FABRO_SWEEP_REPOS="owner/repo" ~/bin/fabro-branch-sweep.sh  # one repo only
```

Skip rules (mechanical, no judgment): heads of open PRs are never touched; branches
within grace are kept; `fabro/run/*` that actually changes the tree (non-empty diff vs
the default branch) gets the longer `WORK_GRACE_HOURS` (168 default); empty checkpoint
branches get the short `RUN_GRACE_HOURS` (24 default). Only `refs/heads/fabro/run` and
`refs/heads/fabro/meta` are ever touched — never widen the prefixes.

## The merge queue's footprint (ADR 0024)

- `merge-queue-<repo>` fires every 20 minutes per repository, 288 runs a day in all (every 10
  minutes and 576 a day until 2026-10-15, when the UI's run list had grown to 1,864 sweeps). The host
  runs `max_concurrent_runs = 8` (4 until 2026-10-11) so sweeps do not starve the coder runs. The cap is read
  once at startup: raising it needs the drain-and-restart procedure above, and the container's
  `StartedAt` must be later than the overlay's mtime.
- Spike S7 (2026-10-11, two `backlog` runs live): 26 GiB available of 30, 16 cores. Two more
  sandboxes of the largest environment (`rust-node`, cpu=4, mem=8GB) fit. Spike S6 (cost of a
  minimal run per environment) was **not** measured; the first hand-fired run in task 10 does it.
  If a tick spends over 60 s before its first node, create a `light` environment (ADR 0024 D8).
- `fabro-run-prune.sh` prunes `merge-queue` runs older than 7 days (daily cron; it is not
  installed by `make deploy`). `fabro-monitor.sh` C3/C4 ignore `merge-queue` rows, so 288 runs a
  day cannot push the other workflows out of its page of runs.
- Pause the queue alone by disabling its schedules: `ops/fabro-automation-schedule.sh
  merge-queue-<repo> off`. Or turn a merge switch off (host `FABRO_AUTO_MERGE=0`, or the
  `auto_merge` token on `pr-review-<repo>`), which makes every sweep skip.

## Scout (ADR 0027)

The **Scout** is a seventh package with no agent stage. It runs once a day in each target
repository, reads that repository's `.fabro/scout.toml` (its declared **Ratchet rules** — lint
rules CI does not enforce yet) and the last 14 days of GitHub Actions runs (**Flaky jobs** — a
job that failed and then passed on a rerun of the same run). It files each new finding straight
to the queue as an `agent` issue whose body already carries the acceptance criteria and
non-goals, so it skips triage and, for a Ratchet rule, takes the `backlog` fast lane. A
repository with no `.fabro/scout.toml` runs only the flaky source, dry.

The four schedules are created **disabled** (ADR 0027 D16); enable them with
`ops/fabro-automation-schedule.sh`:

| Automation | Environment | Schedule (UTC) |
|---|---|---|
| `scout-jelly-swipe` | `python` | `0 2 * * *` |
| `scout-lawncare-saas` | `python-node` | `15 2 * * *` |
| `scout-womens-fantasy-sports` | `ts` | `30 2 * * *` |
| `scout-writers-app` | `rust-node` | `45 2 * * *` |

- **Go live.** A repository is **dry** until its own `.fabro/scout.toml` says `filing = true`.
  That file lives in the target repository, not in this one, and is committed there. A PR that
  touches it trips `config_changed` in the review-merge phase, so no agent PR can loosen it.
- **Fire one by hand.** The `api:manual` trigger takes no input, so fire it the way the
  Dependabot runbook does, with `scout-<repo>` in place of `dependabot-<repo>`:

  ```sh
  ssh andrew@10.10.0.32 'curl -fsS -X POST -H "Authorization: Bearer $(docker exec fabro-fabro-1 cat /storage/server.dev-token)" http://127.0.0.1:32276/api/v1/automations/scout-writers-app/runs'
  ```

- **Read a run.** `fabro events <run> -p`; the `plan` node's stderr lists every action's kind,
  fingerprint and detail.
- **Stop it.** Disable the schedule with `ops/fabro-automation-schedule.sh scout-<repo> off`,
  or set `filing = false` in the repository's `.fabro/scout.toml` (that repository then still
  reads and posts its plan as `DRY RUN`, and writes nothing).
- **Skip an aggregator job.** A job such as `re-actors/alls-green` runs with `if: always()`
  and fails only because a job it `needs` failed, so it looks flaky whenever that job is. Name
  it in `ignore_jobs` under `[flaky]` in the repository's `.fabro/scout.toml` (exact job
  names, at most 20). The job it waits on is still counted on its own.
- **FlakeRadar (ADR 0028).** A repository whose CI uploads JUnit to FlakeRadar declares it with
  `[flakeradar] covered = true` (optional `min_proven`, default 1) in its `.fabro/scout.toml`.
  Its flaky source then files one issue per flaky FlakeRadar test, ahead of the jobs and under
  the same caps, and a job counts only the flakes no failing test explains (the plan shows the
  rest as `explained`). The base URL is the server variable `FLAKERADAR_URL`, created by
  `make provision`. If FlakeRadar cannot be read, or the variable is empty, a covered
  repository files no flaky issue that day and the summary says `flaky skipped: flakeradar
  <reason>`; to go back to the job-only source, remove the `[flakeradar]` table instead. The
  scout links each issue it files to its FlakeRadar test or job (task 05, F12), and the summary
  names a link that conflicted or failed: FlakeRadar's own GitHub issue filing stays off, and the
  scout is the only filer.
- **Silence one finding.** Close its issue as **not planned** (or as a duplicate). Every run
  lists every `scout` issue, open and closed, and a close as not planned suppresses the
  fingerprint forever; any other close lets it come back as a regression issue.
