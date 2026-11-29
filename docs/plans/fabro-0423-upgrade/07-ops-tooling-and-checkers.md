# 07 · The ops scripts, `check-host`, and the skills

## Outcome

Every script in `ops/` and every skill recipe that reads fabro's events, its CLI output or
`fabro parse` works on 0.423, and keeps working on 0.362 until cutover. `make check-host`
validates the sixteen packages by contract C6. The parity step that needed `fabro parse` has a
replacement or a recorded retirement.

## Why

`fabro parse` is gone (F19). `fabro events --json` and `-p` print the Petri stream (F13, F19).
`fabro validate` fails imports unless it runs from the package directory (F3). Server variables
are errors in an unbound validate (F5).

## Read first

- `fixtures/` (task 01), including the output of `fabro events <run> --json` and `-p` for P1 and
  P2. Record both outputs in task 01 if they are missing.
- `stream.py` (task 05). Expose a `translate(item) -> list[dict]` function there for scripts that
  read JSONL lines.
- `ops/check-host.sh` whole. `ops/check-graph-invariants.py` lines 1–60 and its `--dump` and
  `--normalize` modes (ADR 0019 D2).
- `docs/agents/validating.md`.

## The inventory (on 2026-11-29)

| File | Reads | Change |
|---|---|---|
| `ops/check-host.sh` | `fabro parse` (parity), `fabro validate <toml>` from `/`, the baseline text | C6: a copy with variables stubbed, `cd` into each package, `validate --json`, compare `nodes` and `edges` and the rule set. The parity step: see step 3. |
| `ops/check-graph-invariants.py` | its own DOT reader, and parity with `fabro parse` | the reader stays. `--dump` and `--normalize` stay for 0.362 until task 11 removes the parity step. |
| `ops/fabro-box-claims.py` | `GET /runs`, `/runs/{id}/events?since_seq=`, `/runs/{id}/settings` | read events through `stream.translate` or a copy of it. Confirm that `/runs/{id}/settings` still answers on 0.423. |
| `ops/fabro-agent-tools.py`, `ops/iterate-attempts.py`, `ops/fabro-exploration-share.py` | JSONL from `fabro events --json`: `run.created`, `stage.*`, `agent.tool.*` | translate each line first. Keep the metric code. |
| `ops/fabro-export-runs.sh` | writes `fabro events <id> --json` per run | no format change in the script. Its consumers translate. Note the new format in its header. |
| `ops/fabro-run-status.sh` | `fabro events -p` banners (`▶ <stage label>`) | 0.423 prints node ids in the banners (F19). Match the node id, or read `GET /runs/{id}/stages` for the running stage, as `probe.py` does. |
| `ops/fabro-trial-review.sh` | edges from `fabro events -p` | read edges from the translated stream (`edge.selected`) instead of the text. |
| `ops/check-agent-profiles.py` | the overlay file, and the `agent.memory.loaded` event (in its docstring) | read its check against 0.423 (agent profiles come from Pebble). Change the docstring at least. |
| `ops/fabro-sandbox-sweep.sh`, `ops/fabro-monitor.sh` (C9) | container names `fabro-run-<ULID>` | follow U5. If the names change, both match the new names, and the sweep's "exact shape" rule stays strict. |
| `ops/fabro-run-prune.sh` | `fabro archive` | confirm that `fabro archive` exists on 0.423 (it does in `--help`) and that the API filter it uses still answers. |
| `skills/factory-ops/SKILL.md` | the raw recipes: `fabro events -p`, `/events?limit=1000&since_seq=0` | `after=0`, and a note on the new event names. The recipe that `truncated.see` names must still work. |
| `skills/setup-repo-for-factory/scripts/onboard.py` | prints a `fabro events -p` hint | no change in the hint. Check its live run checks against 0.423. |

Before you start, run `grep -rlnE 'fabro events|/events|fabro parse|stage\.(started|completed|failed)|edge\.selected|agent\.(tool|llm|route)' ops skills docs/agents`
to find any file this table misses.

## Steps

1. Change each file as the table says. Each script detects the shape from its input, so it works
   on both versions.
2. **Tests.** `ops/tests/` holds fixtures for some scripts (`test_fabro_export_runs.py`). Add a
   0.423 case from `fixtures/` for every script whose parser changes.
3. **The parity step (ADR 0019 D2).** Two options. Record the choice in ADR 0019 as an amendment:
   - **Recommended:** replace parity with a count check. `check-graph-invariants.py --dump` gives
     the node and edge counts that its reader sees after imports. `check-host.sh` compares them
     with `fabro validate --json`'s `nodes` and `edges`. It is a weaker proof than statement
     parity, but it catches a reader that drops or invents nodes or edges.
   - Retire parity. The reader's correctness then rests on its own tests in `make check`.
4. **`check-host.sh` on 0.362.** Keep the 0.362 path until cutover. Select the path by
   `fabro --version` in the container, so one script serves both versions on cutover day.
5. **Docs.** `docs/agents/validating.md`: C6, the new warning names and the parity decision.

## Acceptance criteria

- `make check` passes. `make check-host` passes on 0.362 (production).
- `make check-host` passes against the scratch server (task 01) with all sixteen packages, using
  a `HOST`/container override if the script needs one. Add that override if it does not exist.
- Each changed script ran once on a 0.423 fixture, and its output is in the report.

## Report
