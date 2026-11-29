# 06 · The Factory MCP reads the run stream

## Outcome

`get_run` and `get_run_routing` answer for 0.362 and 0.423 runs. The fabro upstream client reads
`GET /runs/{id}/events` through a Rust adapter that implements contract C1 as task 05 built it.
The 8192-byte cap, the shape errors and the degradation rules of ADR 0035 hold on both versions.

## Why

`ops/factory-mcp/src/upstream/fabro.rs` documents the 0.362 event shape (`{seq, ts, event,
properties}`, an inclusive `since_seq`). `get_run_routing` reads `edge.selected` with its
`condition`. On 0.423 neither the name nor the cursor exists (F13, F14).

## Read first

- `docs/agents/invariants-mcp.md` whole. The no-sandbox-read rule, the upstream shape rule and
  the degradation rule all apply.
- `ops/factory-mcp/src/upstream/fabro.rs`, `src/tools/get_run.rs`, `src/tools/get_run_routing.rs`
  and `tests/fixtures/fabro/`.
- `stream.py` and its tests from task 05. The Rust adapter must give the same translation.
- The `/ms-rust` skill, before any Rust edit (the skill list requires it).

## Steps

1. **Adapter.** Add `src/upstream/stream.rs`: shape detection and translation per C1, the same
   rows as `stream.py`. `fabro.rs`'s event pager calls it, and its callers keep their types.
2. **Routing.** `get_run_routing` builds each decision from a translated `edge.selected`. On
   0.423 the condition comes from `subject.node.meta.edges[edge].condition`. An unconditional
   edge has no `condition`, which the tool already reports as unconditional. Check that this
   holds for both shapes.
3. **Shape errors.** A 0.423 page with no `data`, no `event_contract_version` or an item with no
   `kind` is a C9 shape error with the route name (`GET /runs/{id}/events`), as today.
4. **Fixtures.** Copy the anonymized 0.423 pages from `fixtures/` into
   `tests/fixtures/fabro/petri/`. Add tests that run both tools over them.
5. **Catalogue.** If a tool description names a fabro event, update `catalogue.py`'s source and
   regenerate `catalogue.json`. `make check` fails on drift otherwise.
6. **Docs.** `docs/agents/invariants-mcp.md`, the upstream-shape paragraph: both shapes, and
   the adapter as the one reader. The doc comment at the top of `fabro.rs`.
7. **Deploy.** `make deploy-mcp`. Call `get_run_routing` for a recent 0.362 run before and after
   the deploy and compare the answers.

## Acceptance criteria

- `cargo test` passes in `ops/factory-mcp` and `ops/fabro-io` (`make check` runs both when either
  changed).
- The 0.362 answers are unchanged for three recent runs (one `ralph`, one `backlog`, one
  background kind).
- Deployed before task 09.

## Report
