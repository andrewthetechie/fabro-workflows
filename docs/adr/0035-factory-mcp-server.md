# A host-side factory MCP server answers the operator's questions through the scheduler's API

**Status:** accepted (2026-11-29, issue #83). Proposed 2026-11-28; accepted after
`docs/plans/factory-mcp/12-review-deploy.md`'s live verification on 2026-11-29: `make check-host`
green, smoke step included, and every tool called once against the deployed server at `07864a7`,
each under 8192 bytes, with both O4 write probes. Every decision is the operator's, from the
planning session of 2026-11-28, except D7 (2026-11-29, task 12's review). Contracts: `docs/plans/factory-mcp/00-overview-and-contracts.md`.

An agent that reviews, troubleshoots or plans against this factory starts every session with the
same reading. That is `AGENTS.md`, `CONTEXT.md` and `docs/agents/`, about 1,700 lines, then ssh to
the host, then two HTTP APIs whose shapes it has to learn again. The questions repeat: which runs
failed, why one run ended, what is queued and why, which pool is drained, what the precheck said,
whether the Refuter held a PR. The answers arrive as thousands of tokens of raw JSON.

## D1. One server on the host, beside the scheduler

`ops/factory-mcp/` is a Rust crate (`rmcp`, streamable HTTP, the pin of `fabro-io`). It runs as a
third service in the `~/fabro` compose project, on port 32281, behind a bearer token. The agent
reaches it over the LAN from its own machine.

Rejected: a stdio server on the Mac. It would put fabro's one API token on every machine that
runs an agent. Fabro supports exactly one token, so that token could not be rotated on its own.
Rejected: no server, only a skill of curl recipes. That gives up typed tool schemas and an offline
gate, and it keeps the raw JSON in the context window.

## D2. The scheduler's API, never its database

The server reads finished runs through new scheduler routes (`GET /api/history/{run_id}`, filters
on `/api/history`) and never opens `scheduler.db`.

Rejected: a read-only mount of `scheduler-data`. It couples the crate to the schema. The database
is also in WAL mode. When the scheduler closes, SQLite removes `-wal` and `-shm`, and a new
`mode=ro` connection on a `:ro` mount then cannot open, while an old connection reads a frozen
snapshot with no error. Every deploy that changes the scheduler's tree recreates it, so this would
happen often and in silence.

## D3. Questions, not endpoints; no raw tools

Each tool answers one question in at most 8 KB, with a `truncated` block that names the next call.
No tool dumps events, logs or sandbox files. The `factory-ops` skill teaches raw access through
ssh, `gh` and `ops/fabro-export-runs.sh`, which write to disk and not into the context. No tool
reads a sandbox file, because a read of a stopped sandbox starts its container again and nothing
stops it a second time (`docs/agents/invariants-host.md`).

## D4. Two writes, on from the start

`cancel_run` (through the scheduler's pool cancel, the one release path) and `set_pool_drain` are
the only writes. Dispatch stays with the scheduler and the fire scripts. `FACTORY_MCP_READONLY=1`
turns both writes off, but it is a guard against a client's mistake and not a security
boundary: the scheduler's API on `:32280` takes the same POSTs from any LAN host with no token.
The switch ships at `0`.

## D5. The vocabulary is a tracked, generated catalogue

`get_factory_map` serves packages, labels, terms and ADR titles from `ops/factory-mcp/catalogue.json`.
A generator builds the file from `CONTEXT.md`, `labels.toml`, `docs/adr/` and a hand-written
`packages.toml`, and `make check` fails when the file drifts from its sources. The crate embeds the
file, so the catalogue is as fresh as the last deploy of the server. That is accepted: the sources
change slowly, and a stale catalogue is visible in a diff. There is no `docs` section: the rows
of `docs/README.md` are 27,817 bytes and change with every series.

## D6. Names follow the glossary

The tools use the glossary's words where the scheduler's API uses its storage names. A run's
**Run outcome** is `outcome` (the scheduler's `kind`, a word the background lane already uses for
job types). A **Queue item**'s **Rank tier** is one of `override`, `priority_label`, `past_ceiling`
or `repo_priority`, and the scheduler publishes it so that no client derives it. `get_pools`
reports pools grouped by their **Box**.

## D7. The factory alone: no GitHub

The server talks to fabro and the scheduler, and to nothing else. It holds no GitHub token. The
operator decided this on 2026-11-29, in task 12's review, after the build had shipped two GitHub
reads: `list_issues` (one repository's issues, with the **Held issue** counts from GitHub's
search) and `get_precheck`'s per-issue form (the verdict, read from the issue's
`fabro:precheck` marker comment). Both were removed before the first deploy. `get_precheck` keeps
its calibration view, which the scheduler serves.

Issues are GitHub's, and `gh` answers them from the operator's machine with the operator's own
credential. The `factory-ops` skill names the commands. The queue's view of issues stays, through
`get_queue`.

Rejected: a fine-grained read-only GitHub token in `factory-mcp.env`. It is a third upstream and a
third secret for questions `gh` already answers, and it makes the server a GitHub client rather
than the factory's own window. Deferred: scheduler routes over its issue cache and the precheck
marker it parses. They would bring issue views back without GitHub, narrowed to the factory's
view (open `agent` issues). That is a separate change if the need shows.
