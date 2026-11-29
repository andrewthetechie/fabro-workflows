# Task 10: the `factory-ops` skill

Read `00-overview-and-contracts.md` first (O6, C10, C12). Invoke `/writing-for-agents` and
`/write-a-skill`. Read `skills/plan-factory-issues/SKILL.md` for this repository's skill style, and
read the final tool descriptions in `ops/factory-mcp/src/tools/`.

## Goal

A fresh session in any repository knows which tool answers which question, how to connect, and how
to get raw data without flooding its context.

## Steps

Write `skills/factory-ops/SKILL.md`, with frontmatter `name: factory-ops` and a description that
triggers on reviewing factory results, troubleshooting a Fabro run, or planning factory work.
It has these sections:

1. **Setup.**
   - Create the token file: on the Mac, `~/.fabro-deploy/factory-mcp.token`, mode 600, holding the
     same value as `FACTORY_MCP_TOKEN` in `~/fabro/factory-mcp.env` on the host.
   - Register with Claude Code:
     `claude mcp add --scope user --transport http factory http://10.10.0.32:32281/mcp --header "Authorization: Bearer $(cat ~/.fabro-deploy/factory-mcp.token)"`.
   - Register with pi: a header in the `!command` form,
     `"Authorization": "!echo Bearer $(cat ~/.fabro-deploy/factory-mcp.token)"`.
   - **When every tool call fails at once,** the token is wrong. Compare the two files. Re-add the
     server after changing the token, because Claude Code stored the expanded header.
2. **Review a result.** `list_runs`, `get_run`, `get_scorecard`, with a two-line example flow.
3. **Troubleshoot.** `get_run`, `get_run_routing`, `get_pools`, `get_scheduler`. For claim waits,
   cancellations and overlaps, use `ops/fabro-box-claims.py`.
4. **Plan work.** `get_queue`, `list_issues`, `get_precheck`, `get_factory_map`.
5. **Writes.** `cancel_run` and `set_pool_drain`: when to use each, and that a cancel is final.
6. **Raw data.** Each recipe writes to disk under `$TMPDIR`, never into the context:
   - events: `ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T fabro fabro events <run> -p' > "$TMPDIR/<run>.events"`
     then `grep`/`jq` there
   - the fabro API: the one-remote-command form of `00` C13, with `limit=1000` and `since_seq` paging
   - a window of runs: `ops/fabro-export-runs.sh`
   - GitHub: `gh`
   - the scheduler: `curl -s http://10.10.0.32:32280/<route>`

   Name each recipe with a short heading. The cap helper's `see` values must match those headings
   exactly, so check every `see` string in the crate against them.
7. **Boundary.** The server answers the questions above, and anything else is a direct API call.
   Never read a sandbox file (`docs/agents/invariants-host.md`). Do not mention the sandbox endpoint
   by path.

Also check that the **raw recipe names** match: a cargo test reads `skills/factory-ops/SKILL.md`
and asserts that every `see` value in the crate is one of its headings.

## Done when

- `SKILL.md` has the seven sections. It contains no token and no `sandbox/file`.
- The recipe-name test passes in `CHECK_CARGO=always make check`.
- One local commit: `feat(factory-ops): the skill (factory-mcp 10)`.
