# Task 02: the crate, its transport, auth, inputs, cap and errors

Read `00-overview-and-contracts.md` first (F11, F12, C4–C9, C13). **Invoke `/ms-rust`.** Read
`ops/fabro-io/Cargo.toml`, `ops/fabro-io/src/serve.rs` (the rmcp and axum wiring) and the way
`fabro-io` returns an `is_error` tool result rather than a JSON-RPC error. Read `ops/check.sh` whole.

## Goal

A server that starts, refuses a request without a token, answers `/health`, and registers twelve
tools. Each tool checks its inputs and returns `bad_argument` or a placeholder, `upstream_unavailable`
"not built yet". Every later task fills one tool into a frame that already enforces C5, C6, C8 and C9.

## Steps

1. **Crate (C4).** `cargo new --bin ops/factory-mcp`, edition 2024, pinned as C4 says.
   - Track `Cargo.lock`, and add `ops/factory-mcp/target/` to `.gitignore`.
   - The modules are:
     - `main.rs`: subcommands
     - `config.rs`: C7, parsed once, with a `Debug` impl that redacts the three secrets
     - `auth.rs`: an axum layer
     - `inputs.rs`: C6 validators
     - `result.rs`: the C8 cap helper and the C9 error type
     - `upstream.rs`: a blocking `ureq` agent with a 10 s timeout and a typed error that carries
       route and field, never a URL with its query
     - `tools/`: one file per tool
2. **Auth (C5).**
   - Constant-time comparison.
   - `401` with `WWW-Authenticate: Bearer` and an empty body.
   - `/health` is outside the layer.
   - Missing secrets fail startup with exit 2, naming the variable.
3. **Tools.** Register all twelve, with the C10 names and inputs and an input schema for each. Each
   description is one or two sentences stating what the tool answers. `list_runs` and `get_run`
   carry `COVERAGE` (C10). Validation runs before anything else, then the stub error.
4. **The cap (C8).** One helper, for example `Capped::list(items, next_args)` and
   `Capped::object(fields_in_drop_order, see)`. It serializes compact JSON, keeps the result ≤ 8192
   bytes, and writes the `truncated` block. Test it at 8191, 8192 and 8193 bytes, with a list whose
   first item alone is over the cap, and with an object that must drop two fields.
5. **Errors (C9).** One `ToolError { code, message }` maps to an `is_error` result. No tool path
   returns `Err` to rmcp. A test calls each stub through the rmcp router and asserts
   `is_error: true` with a valid code.
6. **`healthcheck`** subcommand (C4), with a test against a server bound to an ephemeral port.
7. **The fixture gate (C13).** Add `fixtures_are_anonymous` as an integration test. It reads
   `../scheduler/repos.toml` (with the `toml` crate, as a dev-dependency) and scans
   `tests/fixtures/**`. Task 01's three files must pass it.
8. **Integration tests** run over HTTP against the real router on `127.0.0.1:0`:
   - no token → 401, a wrong token → 401, and the right token → `initialize` succeeds
   - `/health` with no token → `{"status":"ok","version":…}` and no other key
   - `tools/list` → exactly the twelve names
   - one `bad_argument` per C6 rule, through `tools/call`
   - a log-capture test: after a call made with the token, no captured log line contains the
     token string
9. **`make check` (F12).**
   - Extend step 7 of `ops/check.sh`. `auto` now diffs `ops/fabro-io`,
     `.fabro/workflows/_io/schemas` **and `ops/factory-mcp`**, and when it runs, it runs `cargo test`
     in both crates.
   - Keep the one `CHECK_CARGO` switch, and update the step's comment and its skip message.
   - Update the header comment in `ops/check.sh` that lists what runs.

## Done when

- `cargo test` passes in `ops/factory-mcp`. `cargo clippy --all-targets -- -D warnings` is clean.
- `CHECK_CARGO=always make check` passes and runs both crates' tests.
- One local commit: `feat(factory-mcp): crate skeleton, auth, inputs, cap and errors (factory-mcp 02)`.
