#!/usr/bin/env bash
# check.sh — the offline gates that must pass before a push to `main`.
#
# A push to `main` is live on the next automation fire (AGENTS.md, *Pushing to
# `main` deploys*), so these run on every push: `make hooks` installs the pre-push
# hook (ops/hooks/pre-push) that runs this. They need no host, no container and no
# LAN — only jq, awk, git, python3.11, uv (for the pytest suites, which it fetches once and
# then caches) and (when a Rust crate's tree changed) cargo — so they are cheap enough to
# gate every push.
#
# The gates are the commands AGENTS.md *Validating* used to list by hand. Each one
# is echoed as it starts; with `set -e` the script stops at the first failure, so
# `make check` exits non-zero exactly when a gate fails.
#
# Environment:
#   CHECK_CARGO=always|auto|never   when to run `cargo test` in ops/fabro-io/ and
#                                    ops/factory-mcp/ (default auto: only when one of
#                                    those trees changed)
#   CHECK_SHELL=always|never        whether to run ops/test-gates.sh, the gate tests in
#                                    ops/gate_tests/ (default always). ~2,400 checks,
#                                    ~35s in parallel: kept out of the pre-push hook,
#                                    which sets never via `make check-fast`. Run
#                                    `make check` for the lot.
#
# Exit 0 = every gate passed. Exit 1 = the first gate that failed.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# When git runs a hook it exports GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE and more,
# pointing at this repository. The gate tests build real scratch repositories;
# with those variables inherited, its nested `git init`/`commit`/`push` act on THIS
# repository and its GitHub remote instead (2026-10-10: main rewritten locally and on
# origin). Clear every repository-local variable git lists, whether we are entered by
# a hook or by hand. ops/test-gates.sh and its harness clear them too, and the harness
# refuses to run if a scratch repository still resolves elsewhere.
# shellcheck disable=SC2046  # one word per variable name, by design
unset $(git rev-parse --local-env-vars)

PY=python3.11

say() { builtin printf '\n== %s ==\n' "$*"; }

# 1. The command-node shell. `fabro validate` parses the graphs but never runs the
#    embedded `jq`/`awk` scripts; their bugs pass validation and fail at runtime.
case "${CHECK_SHELL:-always}" in
    always)
        say "ops/test-gates.sh"
        ops/test-gates.sh
        ;;
    never)
        say "ops/test-gates.sh"
        echo "  skipped: CHECK_SHELL=never (make check-fast); run make check for the full suite"
        ;;
    *)
        echo "ERROR: CHECK_SHELL must be always or never (got '$CHECK_SHELL')" >&2
        exit 1
        ;;
esac

# 2. The Stage manifest (ADR 0016) is generated, never hand-edited. `fabro validate`
#    is blind to drift, so regenerate in memory and fail on any drift or Gate break.
say "python3.11 ops/fabro-io-manifest.py check"
"$PY" ops/fabro-io-manifest.py check

# 3. The factory catalogue (C11, ADR 0035) is generated, never hand-edited: the crate
#    embeds catalogue.json, so a packages.toml, labels.toml, CONTEXT.md or ADR change
#    that skipped `catalogue.py generate` would ship a stale get_factory_map.
say "python3.11 ops/factory-mcp/catalogue.py check"
"$PY" ops/factory-mcp/catalogue.py check

# 4. Every enabled provider must resolve to the openai Agent profile (ADR 0017),
#    against the tracked template (the live overlay is checked by make check-host).
say "python3.11 ops/check-agent-profiles.py ops/settings.toml.example"
"$PY" ops/check-agent-profiles.py ops/settings.toml.example

# 5. The ops/ Python unit tests.
say "python3.11 -m unittest discover -s ops/tests"
"$PY" -m unittest discover -s ops/tests

# 6. The dotted-key trap: a workflow.toml that only parses under TOML's dotted-key
#    semantics passes `fabro validate` but makes the fire endpoint return 422. Parse
#    every generated workflow.toml the way it will be read.
say "tomllib parse of every .fabro/workflows/*/workflow.toml"
n=0
for f in .fabro/workflows/*/workflow.toml; do
    "$PY" -c 'import sys, tomllib; tomllib.load(open(sys.argv[1], "rb"))' "$f"
    n=$((n + 1))
done
echo "  ok: $n workflow.toml files parse"

# 7. The dispatch payload. A run uploads one package plus `workflows/_shared/` (ralph-v2 01),
#    and the server refuses a version over 2 MiB for EVERY workflow, not just the one that
#    grew. This is the offline headroom check on that number: 1,500,000 bytes a package and
#    512 KiB a file, one line of byte counts per package.
say "workflow version payload, per package"
"$PY" ops/check-payload.py

# 8. The Rust crates. The output schemas (ADR 0016 D7) are compiled in Rust: cargo
#    test in ops/fabro-io/ compiles every _io/schemas/*.schema.json under draft
#    2020-12. cargo test in ops/factory-mcp/ runs the Factory MCP server's tests
#    (ADR 0035, docs/plans/factory-mcp). Compiling Rust is slow, so by default this
#    runs only when one of those trees (or the schemas fabro-io reads) changed vs
#    origin/main. CHECK_CARGO overrides: auto (default), always (every push — the CI
#    backstop), never.
say "cargo test (ops/fabro-io, ops/factory-mcp)"
case "${CHECK_CARGO:-auto}" in
    always) RUN_CARGO=1 ;;
    never)  RUN_CARGO=0 ;;
    auto)
        if git diff --quiet origin/main -- ops/fabro-io .fabro/workflows/_io/schemas ops/factory-mcp 2>/dev/null; then
            echo "  skipped: ops/fabro-io, _io/schemas and ops/factory-mcp unchanged since origin/main (CHECK_CARGO=always to force)"
            RUN_CARGO=0
        else
            RUN_CARGO=1
        fi
        ;;
    *)
        echo "ERROR: CHECK_CARGO must be auto, always or never (got '$CHECK_CARGO')" >&2
        exit 1
        ;;
esac
if [ "$RUN_CARGO" = 1 ]; then
    (cd ops/fabro-io && cargo test)
    (cd ops/factory-mcp && cargo test --locked)
fi

# 9. The graph invariants (ADR 0019, #12): R1-R8 over every package and shared phase. The
#    checker reads the .fabro files itself, so it needs no fabro binary and runs on every push.
say "python3.11 ops/check-graph-invariants.py"
"$PY" ops/check-graph-invariants.py

# 10. The onboarding tool (skills/setup-repo-for-factory) edits ops/ files by anchor and reads the
#    labels and images from them. A change here it cannot follow fails now, not during an onboarding.
say "pytest skills/setup-repo-for-factory/tests"
(unset VIRTUAL_ENV; uv run --no-project --quiet --python 3.11 --with 'pytest>=8' --with 'pyyaml>=6' \
    pytest -q -p no:cacheprovider skills/setup-repo-for-factory/tests)

# 11. The planning skill (skills/plan-factory-issues): its lint is the tooling's definition of a
#    verifiable criterion, and its publisher writes the Child-issue markers the scheduler reads.
say "pytest skills/plan-factory-issues/tests"
(unset VIRTUAL_ENV; uv run --no-project --quiet --python 3.11 --with 'pytest>=8' \
    pytest -q -p no:cacheprovider skills/plan-factory-issues/tests)

printf '\nPASS: make check — all offline gates green\n'
