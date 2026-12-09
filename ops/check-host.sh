#!/usr/bin/env bash
# check-host.sh — the gates that need the fabro host and container (opt-in, LAN).
#
# There is no `fabro` binary on the Mac, and the host CLI resolves `@prompts` the
# way the server does, so the graphs are validated in the fabro container on
# `andrew@10.10.0.32`. This needs ssh to that host, so it is opt-in: an agent or
# operator with LAN access runs `make check-host`; a pre-push hook never does.
#
# It rsyncs `.fabro/` up, runs the routing-schema checker in the container, and
# runs `fabro validate` on all sixteen packages, comparing each node/edge count to
# BASELINE below (the one place the counts live). It also
# checks the live settings overlay for the openai Agent profile (ADR 0017), and
# runs the factory-mcp smoke check (ops/factory-mcp/smoke.py, C12) against the
# live server: /health, the 401 without a token, and the authenticated MCP
# handshake, with the token read from ~/.fabro-deploy/factory-mcp.token.
#
# Environment:
#   HOST=andrew@10.10.0.32   ssh target (default)
#
# Exit 0 = every host gate passed. Exit 1 = a baseline mismatch or a failed check.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

HOST=${HOST:-andrew@10.10.0.32}

say() { builtin printf '\n== %s ==\n' "$*"; }

# The node/edge baselines, keyed by package name: the one place they live. A commit that
# adds or removes a node or an edge updates its row. fabro validate prints
# `Workflow: Backlog (72 nodes, 175 edges)`; match on the counts. The deliberate warnings
# each package prints are in docs/agents/validating.md.
declare -A BASELINE=(
    [backlog]="84 nodes, 209 edges"
    [pr-review]="39 nodes, 87 edges"
    [issue-triage]="16 nodes, 36 edges"
    [arch-review]="24 nodes, 54 edges"
    [dependabot]="51 nodes, 115 edges"
    [merge-queue]="8 nodes, 10 edges"
    [scout]="9 nodes, 11 edges"
    # 2026-12-08 (refuter-escalation 03): the hold's escalation -- refute_escalate_prep,
    # refute_escalate and refute_escalate_gate (+3 nodes), refute_gate's hold edge split in two
    # (+1) and the three nodes' five edges: 62 nodes and 161 edges.
    [ralph]="62 nodes, 161 edges"
    # `ralph-v2`, the trial's second arm (ADR 0034, docs/plans/ralph-v2/05): ralph minus the
    # fourth rung, plus the per-Task plan (task 07: task_plan and task_plan_gate), the per-Task
    # review loop (task 08: task_review_prep, task_refute, task_review, their two check nodes,
    # their two hosted fallbacks and task_review_gate) and the issue-level order (task 09: the
    # reviews first, the Refuter last, one combined fix), 68 nodes and 176 edges.
    # 2026-12-08 (refuter-escalation 04): the hold's escalation, R10 copies of ralph's
    # refute_escalate_prep, refute_escalate and refute_escalate_gate (+3 nodes), with
    # refute_gate's hold edge split in two (+1) and the three nodes' five edges: 71 and 182.
    [ralph-v2]="71 nodes, 182 edges"
    # The background lane's box-only package (more-local-inference task 04).
    [box-noop]="4 nodes, 3 edges"
    # The issue precheck (more-local-inference task 07): start, exit, claim, stop, prep,
    # check, gate, post.
    [issue-precheck]="8 nodes, 11 edges"
    # The context pack (more-local-inference task 08): start, exit, claim, stop, prep,
    # gather, gate, post.
    [context-pack]="8 nodes, 11 edges"
    # The precheck calibration (pre-review-and-calibration): start, exit, claim, prep, check,
    # gate, record -- no stop and no post, because it re-checks an issue that already has a
    # live marker and writes nothing.
    [precheck-calibration]="7 nodes, 9 edges"
    # The flaky investigation (more-local-inference task 10): start, exit, claim, stop, prep,
    # investigate, gate, post -- the precheck's shape.
    [flaky-investigation]="8 nodes, 11 edges"
    # The repository orientation (task 10): the same shape -- claim, stop, prep, map, gate,
    # post -- with no issue number: the subject is the run's own repository.
    [repo-orientation]="8 nodes, 11 edges"
    # Issue sharpening (ADR 0033), a leased box package: claim, prep, draft, draft_gate, the
    # three lenses, audit_gate, apply, the four recheck nodes, post, record and fail.
    [issue-sharpen]="18 nodes, 35 edges"
)

say "rsync .fabro/ to $HOST:/tmp/check/"
rsync -a --delete .fabro/ "$HOST:/tmp/check/"

say "mount the tree into the fabro container"
ssh "$HOST" 'docker exec fabro-fabro-1 rm -rf /tmp/check && docker cp /tmp/check fabro-fabro-1:/tmp/check'

say "parity: fabro parse against check-graph-invariants.py --dump, eighteen files (ADR 0019, D2)"
scp -q ops/check-graph-invariants.py "$HOST:/tmp/check-graph-invariants.py"
PARITY_BAD=0
for f in workflows/backlog/workflow.fabro workflows/pr-review/workflow.fabro \
         workflows/issue-triage/workflow.fabro workflows/arch-review/workflow.fabro \
         workflows/dependabot/workflow.fabro workflows/merge-queue/workflow.fabro \
         workflows/scout/workflow.fabro workflows/ralph/workflow.fabro \
         workflows/ralph-v2/workflow.fabro \
         workflows/box-noop/workflow.fabro \
         workflows/issue-precheck/workflow.fabro workflows/context-pack/workflow.fabro \
         workflows/precheck-calibration/workflow.fabro \
         workflows/flaky-investigation/workflow.fabro \
         workflows/repo-orientation/workflow.fabro \
         workflows/issue-sharpen/workflow.fabro \
         workflows/_shared/review-merge/review-merge.fabro workflows/_shared/triage/triage.fabro; do
    # Both sides are normalized on the host: fabro's {"Str": v} wrappers, and the reader's plain strings.
    if ssh "$HOST" "cd ~/fabro && docker compose exec -T fabro fabro parse /tmp/check/$f </dev/null \
            | python3 /tmp/check-graph-invariants.py --normalize > /tmp/parity-fabro.json \
        && python3 /tmp/check-graph-invariants.py --dump /tmp/check/$f > /tmp/parity-reader.json \
        && cmp -s /tmp/parity-fabro.json /tmp/parity-reader.json"; then
        echo "  ok   $f"
    else
        echo "  FAIL $f: fabro parse and the reader disagree"
        PARITY_BAD=$((PARITY_BAD + 1))
    fi
done
ssh "$HOST" 'rm -f /tmp/parity-fabro.json /tmp/parity-reader.json /tmp/check-graph-invariants.py' || true
if [ "$PARITY_BAD" -ne 0 ]; then
    echo "  FAIL: $PARITY_BAD file(s) differ between fabro parse and the reader"
    exit 1
fi

say "fabro validate on all sixteen packages (node/edge vs BASELINE)"
for w in backlog pr-review issue-triage arch-review dependabot merge-queue scout ralph ralph-v2 box-noop issue-precheck context-pack precheck-calibration flaky-investigation repo-orientation issue-sharpen; do
    OUT=$(ssh "$HOST" "cd ~/fabro && docker compose exec -T fabro fabro validate /tmp/check/workflows/$w/workflow.toml" 2>&1)
    LINE=$(printf '%s\n' "$OUT" | grep -E '^Workflow: ' | head -1)
    echo "  $LINE"
    case "$LINE" in
        *"${BASELINE[$w]}"*) : ;;
        *)
            echo "  FAIL: $w baseline changed (expected '${BASELINE[$w]}'). Update BASELINE in ops/check-host.sh."
            printf '%s\n' "$OUT" | grep -E '^(Workflow|warning|Validation|Error)' | sed 's/^/    /'
            exit 1
            ;;
    esac
    if ! printf '%s\n' "$OUT" | grep -qE '^Validation: OK'; then
        echo "  FAIL: $w did not validate OK"
        printf '%s\n' "$OUT" | grep -E '^(Workflow|warning|Validation|Error)' | sed 's/^/    /'
        exit 1
    fi
done

say "check-agent-profiles.py against the live settings overlay (ADR 0017)"
scp -q ops/check-agent-profiles.py "$HOST:/tmp/check-agent-profiles.py"
if ssh "$HOST" 'umask 077; o=$(mktemp) && docker exec fabro-fabro-1 cat /storage/.home/settings.toml >"$o" && python3 /tmp/check-agent-profiles.py "$o"; rc=$?; rm -f "$o"; exit $rc'; then
    :
else
    echo "  FAIL: live overlay check-agent-profiles failed" >&2
    ssh "$HOST" 'rm -f /tmp/check-agent-profiles.py' || true
    exit 1
fi
ssh "$HOST" 'rm -f /tmp/check-agent-profiles.py' || true

say "factory-mcp smoke: auth end to end against the live server (C12)"
MCP_TOKEN_FILE="$HOME/.fabro-deploy/factory-mcp.token"
if [ ! -f "$MCP_TOKEN_FILE" ]; then
    echo "  FAIL: $MCP_TOKEN_FILE is missing (ops/README.md *The factory MCP server* creates it)"
    exit 1
fi
python3.11 ops/factory-mcp/smoke.py "http://${HOST#*@}:32281" "$MCP_TOKEN_FILE"

printf '\nPASS: make check-host — all host gates green\n'
