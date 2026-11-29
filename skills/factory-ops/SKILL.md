---
name: factory-ops
description: >
  Answers operator questions about the Fabro factory — runs, the dispatch queue, the coder
  pools, the precheck's calibration and the factory's vocabulary — through the factory MCP
  server's eleven tools, and names the raw recipe for whatever a tool's 8192-byte cap cut. Use when reviewing factory
  results, troubleshooting a Fabro run, or planning factory work.
---

# Factory ops

The Factory MCP server (ADR 0035, `ops/factory-mcp/`) answers questions about the factory in
one compact result each: runs and their routing, the queue, the pools, the precheck's
calibration, the scorecard and the factory's vocabulary. It talks to the factory alone —
fabro and the scheduler, never GitHub — so issues are `gh`'s (*Plan work*). Its only writes
are a cancel and a drain. Reach for a tool first; when a result is cut, its `truncated.see`
names the raw recipe below that reads the same data in full.

## Setup

The server listens on `http://10.10.0.32:32281/mcp` and wants a bearer token.

1. Create the token file on the Mac — mode 600, holding the same value as
   `FACTORY_MCP_TOKEN` in `~/fabro/factory-mcp.env` on the host:

   ```sh
   ssh andrew@10.10.0.32 'sed -n s/^FACTORY_MCP_TOKEN=//p ~/fabro/factory-mcp.env' \
     > ~/.fabro-deploy/factory-mcp.token
   chmod 600 ~/.fabro-deploy/factory-mcp.token
   ```

2. Register with Claude Code:

   ```sh
   claude mcp add --scope user --transport http factory http://10.10.0.32:32281/mcp \
     --header "Authorization: Bearer $(cat ~/.fabro-deploy/factory-mcp.token)"
   ```

3. Register with pi — a header in the `!command` form, so the token is read at connect time:

   ```json
   "Authorization": "!echo Bearer $(cat ~/.fabro-deploy/factory-mcp.token)"
   ```

**When every tool call fails at once,** the token is wrong. Compare the two files. Re-add the
server after changing the token, because Claude Code stored the expanded header.

## Review a result

`list_runs` lists finished runs (outcome, reason, tokens, cost), `get_run` opens one, and
`get_scorecard` rolls a window up. A typical flow:

```text
list_runs(since="2026-11-28", repo="owner/repo", outcome="failed")   # pick a run_id
get_run(run_id="01J…")                                               # summary, task reviews
```

Run history holds released Coder leases only: automation-fired, background and hand-fired
runs have no row, and `list_runs` repeats that in every result.

## Troubleshoot

- `get_run` — a live run's status and current stage from fabro; a finished one's history row.
- `get_run_routing` — the edges the run selected and why; where a wrong-route bug surfaces.
- `get_pools` — which pools are drained or leased, plus the box-health window.
- `get_scheduler` — the disk gate, the peak-hours window, the background lane, the repos.

For claim waits, cancellations and overlaps, run `ops/fabro-box-claims.py` — no tool reports
those.

## Plan work

- `get_queue` — the dispatch queue in order, each item with its Rank tier.
- `get_precheck` — the precheck's calibration view: how past verdicts matched the runs' outcomes.
- `get_factory_map` — the vocabulary: packages and what fires them, labels, glossary terms, ADRs.

Issues live on GitHub, which the server does not read. Use `gh`, GET only:

```sh
gh issue list --repo owner/repo --state open --limit 200 --json number,title,labels
gh issue list --repo owner/repo --label agent-held --json number,title     # Held issues: agent-held
gh issue list --repo owner/repo --label agent-remainder --json number,title #   and agent-remainder
# One issue's precheck verdict: its newest fabro:precheck marker comment
gh api 'repos/owner/repo/issues/<N>/comments?per_page=100' \
  --jq '[.[] | select(.body | startswith("<!-- fabro:precheck "))] | last | .body'
```

## Writes

Two tools change the factory. The server ships with them on (`FACTORY_MCP_READONLY=0`).

- `set_pool_drain(pool, drained)` — takes a pool out of dispatch rotation, or puts it back.
  The current run finishes; nothing is cancelled. Use it to free a box for maintenance or to
  keep work off a sick box.
- `cancel_run(run_id)` — ends one leased run now, outcome failed, reason cancelled. It
  reaches leased runs only (a run with no lease is `not_found`), and **a cancel is final**:
  there is no undo, only a re-fire. Use it for a run that is burning time, never as a way to
  reorder work — that is `set_pool_drain`'s job or the queue's Override.

## Raw data

A tool result is capped at 8192 bytes. When the cap cuts one, `truncated.see` names one of
the recipes below — each reads the full data from disk (a file under `$TMPDIR`, or the
repository's own files for the catalogue) with `grep` and `jq`, never poured into the
context.

### the catalogue

`get_factory_map` embeds `ops/factory-mcp/catalogue.json`, generated from
`ops/factory-mcp/packages.toml`, `skills/setup-repo-for-factory/data/labels.toml`,
`CONTEXT.md` and `docs/adr/*.md`. The file is larger than a tool result, so `jq` one
section or entry out of it rather than reading it whole:

```sh
jq '.packages' ops/factory-mcp/catalogue.json
jq '.terms[] | select(.name == "Coder lease") | .text' ops/factory-mcp/catalogue.json
```

### the raw run history recipe

The scheduler's history API, which `list_runs` and `get_run` read:

```sh
curl -s 'http://10.10.0.32:32280/api/history?since=2026-11-28&limit=all' > "$TMPDIR/history.json"
curl -s "http://10.10.0.32:32280/api/history/<run_id>" > "$TMPDIR/<run_id>.history.json"
```

For a window of runs with their events, `ops/fabro-export-runs.sh --since <ISO> [--until <ISO>]
[OUTDIR]` writes one `.jsonl` per run plus an `index.tsv` (OUTDIR outside every git work tree).

### the raw run events recipe

One run's full event log, rendered for reading:

```sh
ssh andrew@10.10.0.32 'cd ~/fabro && docker compose exec -T fabro fabro events <run> -p' \
  > "$TMPDIR/<run>.events"
```

Or page the fabro API from the host, so the token never leaves it (`since_seq` is the last
seq you have plus one, until `meta.has_more` is false):

```sh
ssh andrew@10.10.0.32 'curl -s -H "Authorization: Bearer $(docker exec fabro-fabro-1 cat /storage/server.dev-token)" \
  "http://127.0.0.1:32276/api/v1/runs/<id>/events?limit=1000&since_seq=0"' \
  > "$TMPDIR/<id>.events.0.json"
```

### the raw queue recipe

```sh
curl -s http://10.10.0.32:32280/api/queue > "$TMPDIR/queue.json"
```

### the raw pools recipe

```sh
curl -s http://10.10.0.32:32280/api/pools > "$TMPDIR/pools.json"
curl -s 'http://10.10.0.32:32280/api/box-health?hours=24' > "$TMPDIR/box-health.json"
```

### the raw scheduler recipe

```sh
curl -s http://10.10.0.32:32280/health > "$TMPDIR/scheduler-health.json"
curl -s http://10.10.0.32:32280/api/background/calibration > "$TMPDIR/calibration.json"
```

Any other scheduler GET route follows the same form: `curl -s
http://10.10.0.32:32280/<route>`. Never a POST from a read.

### the raw scorecard recipe

```sh
curl -s 'http://10.10.0.32:32280/api/scorecard?days=7' > "$TMPDIR/scorecard.json"
curl -s 'http://10.10.0.32:32280/api/scorecard?days=7&format=md'   # the log-friendly form
curl -s http://10.10.0.32:32280/api/scorecard/workflows > "$TMPDIR/scorecard-workflows.json"
```

### the raw precheck recipe

The calibration rows live on the scheduler:

```sh
curl -s http://10.10.0.32:32280/api/background/calibration > "$TMPDIR/calibration.json"
```

## Boundary

The server answers the questions above, and anything else is a direct API call — the recipes
above, or the host access `docs/agents/server.md` describes. Never read a sandbox file: a run
that has ended has no sandbox left to read (`docs/agents/invariants-host.md`).
