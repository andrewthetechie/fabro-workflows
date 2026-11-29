# Task 03: the compose service, the image, `make deploy-mcp`, verify and the smoke check

Read `00-overview-and-contracts.md` first (F12, C7, C12). Read these whole: `ops/deploy-host.sh`,
`Makefile`, `ops/check-host.sh`, the `scheduler` service in `ops/docker-compose.yaml` and
`ops/scheduler/Dockerfile`, and `docs/agents/deploying.md`.

## Goal

`make deploy` builds and starts the server on the host, `make verify-host` proves it matches the
checkout, and `make check-host` proves auth works end to end. Nothing here runs against the host in
this task. Task 12 runs it.

## Steps

1. **`ops/factory-mcp/Dockerfile`** and **`.dockerignore`**, as C12 says. Build it locally with
   `docker build ops/factory-mcp` if Docker is on the Mac. Then
   `docker run --rm <img> healthcheck` must exit 1, because no server is running. Report if Docker
   is absent.
2. **Compose.** Add the C12 service block verbatim after `scheduler`. It mounts no volume.
   `docker compose -f ops/docker-compose.yaml config -q` must pass, with dummy env files if needed.
   Run it in `$TMPDIR` and do not commit the dummies.
3. **`step_mcp`** in `ops/deploy-host.sh` (C12). Reuse `sync_tree`, `tree_id`, `stamp_get` and
   `stamp_set` exactly as `step_scheduler` does. Add `mcp` to the `all` list after `scheduler`, and
   to the single-step `case`. Add an `MCP_URL` beside `SCHEDULER_URL`.
4. **`step_verify`** gains three lines (C12): the tree, the stamp and `/health`.
5. **`Makefile`**: a `deploy-mcp` target, and a line in `help`.
6. **`ops/factory-mcp/smoke.py`** (C12). It speaks streamable HTTP: POST JSON-RPC to `/mcp` with
   `Accept: application/json, text/event-stream`, read either a JSON or an SSE body, and carry the
   `Mcp-Session-Id` header from `initialize`.
   - Test it offline in `ops/tests/` with `unittest`, against a stub HTTP server, so step 4 of
     `make check` runs it.
   - Also run it once by hand against the task-02 binary on the Mac (`cargo run -- serve` with
     dummy secrets).
7. **`ops/check-host.sh`** gains the smoke step (C12), and its header comment lists it.

## Do not

- Do not run `make deploy`, `make deploy-mcp`, `make verify-host` or `make check-host`.
- Do not change `step_scheduler`'s behaviour.

## Done when

- `CHECK_CARGO=always make check` passes, including the new `smoke.py` unit test.
- The hand run of `smoke.py` against the local binary exits 0. Report its output.
- One local commit: `feat(factory-mcp): compose service, image, deploy-mcp, verify, smoke (factory-mcp 03)`.
