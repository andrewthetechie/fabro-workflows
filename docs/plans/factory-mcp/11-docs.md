# Task 11: the invariants file, the doc rows, and the end-of-build check

Read `00-overview-and-contracts.md` first. Invoke `/writing-for-agents`. Read `AGENTS.md`, the
`ops/README.md` sections *Contents*, *Secrets* and *The coder scheduler*, `docs/README.md`,
`docs/agents/deploying.md`, `docs/agents/validating.md`, and one existing invariants file
(`docs/agents/invariants-host.md`) for the table form.

`CONTEXT.md` and ADR 0035 are already written (M11). Do not edit them, except to stop and report a
statement that the build has made false.

## Steps

1. **`docs/agents/invariants-mcp.md`**, a table of rule against why:
   - an empty token fails startup
   - no token in a log or a response
   - the C6 input patterns, and that no input chooses a URL path
   - the 8 KB cap, and that the byte cap wins
   - never zero for missing
   - no sandbox read, and why
   - degradation per upstream
   - the scheduler's API, never its database (ADR 0035 D2)
   - the read-only switch is a guard, not a boundary
   - the catalogue is as fresh as the last `make deploy-mcp`
   - a scheduler rename fails at run time and names the field

   Add the file to `AGENTS.md`'s invariants list.
2. **`AGENTS.md`.**
   - a *Layout* row for `ops/factory-mcp/`
   - a row for `skills/factory-ops/`
   - in *Validating*, the cargo gate now covers both crates, and the catalogue gate
   - in *Deploying*, `make deploy-mcp` beside the other single steps
   - O13: *The server* opens with a three-line paragraph. For review, troubleshooting and planning,
     use the factory MCP tools (`/factory-ops`) first, then ssh and curl.
3. **`ops/README.md`.**
   - a *Contents* row for `factory-mcp/`, and one for `factory-mcp/smoke.py`
   - *Secrets*: `~/fabro/factory-mcp.env` on the host (mode 600, its three keys, created with
     `umask 077` by one whole command, never an append), and `~/.fabro-deploy/factory-mcp.token`
     on the Mac. Keep both existing rules: `~/.fabro-deploy/env` holds no `GITHUB_TOKEN`, and
     `FABRO_API_TOKEN` lives in the vault.
   - a new section, *The factory MCP server*, after *The coder scheduler*, with:
     - creating `factory-mcp.env`: `FACTORY_MCP_TOKEN` from `openssl rand -hex 32`,
       `FABRO_API_TOKEN` from the same command `scheduler.env` uses, and `GITHUB_TOKEN` as a
       fine-grained token with read-only Issues, Pull requests and Metadata on the six target
       repositories, never the scheduler's token
     - deploying and verifying
     - turning the writes off (`FACTORY_MCP_READONLY=1` in `~/fabro/.env`, then
       `docker compose up -d --no-deps factory-mcp`)
     - rotating `FACTORY_MCP_TOKEN`
4. **`docs/README.md`.** An index row for `docs/plans/factory-mcp/`, status **Built, not deployed**.
5. **`docs/agents/deploying.md`.** The `deploy-mcp` step and its manual commands.
6. **`docs/agents/validating.md`.** The two gates: what each covers and what each misses.
7. **The end-of-build check.** Read `#83`'s acceptance criteria 1–18 (`gh issue view 83`). Write
   `docs/plans/factory-mcp/build-report.md`: each criterion, as amended by `00`'s *Amendments* table,
   with yes or no and the test or file that proves it. Criteria 19–21 are host criteria, so mark
   them "task 12". A "no" is reported, not fixed in this task.

## Done when

- `CHECK_CARGO=always make check` passes.
- `build-report.md` exists, and every criterion from 1 to 18 is yes, or a no is listed in the
  task report.
- One local commit: `docs(factory-mcp): invariants, doc rows, build report (factory-mcp 11)`.
