#!/bin/sh
# fabro-environment-jobs.sh — set each environment's toolchain job count from its
# `resources.cpu`.
#
# Usage: fabro-environment-jobs.sh [environment-id...]
#
# A sandbox is capped by a CFS **quota** (`CpuQuota`, with no `CpuShares` and no
# `CpusetCpus`), and Docker's quota does not mask the affinity mask: `nproc` inside a
# 2-CPU sandbox prints the host's 16. Every toolchain that sizes itself from `nproc` then
# asks for eight times the CPUs the cgroup can grant — `cargo build -j16`, `cargo nextest`
# with 16 test threads, `npx vitest` the same way. Measured in run
# `01M9BSRK84B12EJ3KDRV6Q48MX`'s 2-CPU sandbox: 21,194 of 212,189 periods throttled, 361 s
# of whole-container stall, and aggregate throughput flat from 4 jobs to 16 (#117).
#
# So each value lives beside the number it has to equal. `EnvironmentSettings.env` sits next
# to `resources` in one definition, both are written by one `PUT`, and the sandbox passes
# that map to every process in it: the container's `Config.Env` is this map plus the image's
# own `ENV` (verified against the run above — all seven of that run's
# `run_spec.settings.run.environment.env` keys are there), and nothing in `fabro-io` calls
# `env_clear`, so the `fabro-io` MCP server and the commands `run_tests` and `task_check`
# spawn inherit it too.
#
# A `test.toml` cannot hold these: it is per repository, and the count is per *environment*.
#
# fabro has no `PATCH` on an environment, so this is GET and then a full-body `PUT` with
# `If-Match` on the `revision` just read. `PUT` is a **full replacement**: the body is
# rebuilt from what was read and only `env` changes, because a body that dropped `image`,
# `resources` or `lifecycle` would reset them to defaults.
#
# Idempotent: an environment whose two keys already read the derived value is reported and
# not written. A `412` is fatal and loud — something else edited the environment between the
# read and the write, and retrying with a freshly read revision would silently overwrite
# that edit.
#
# Re-run after any change to an environment's `resources.cpu` (issue #116 raises
# `python-node` to 4) and after `POST /api/v1/environments` creates one. The two numbers are
# a pair that nothing enforces, so this script is the enforcement.
#
# Env:
#   FABRO_API_URL    http://10.10.0.32:32276/api/v1   includes the /api/v1 prefix
#   FABRO_DEV_TOKEN  —                                required; never echoed
#   FABRO_API_TOKEN  —                                accepted as a fallback name
#   DRY_RUN          1                                default; prints the PUT it would send
#
# POSIX sh. No secret belongs in this file: it is tracked in a public repo.
set -u

API_URL="${FABRO_API_URL:-http://10.10.0.32:32276/api/v1}"
TOKEN="${FABRO_DEV_TOKEN:-${FABRO_API_TOKEN:-}}"
DRY_RUN="${DRY_RUN:-1}"

# The two keys, and only two: `cargo` takes its build's job count from the first, and
# `cargo nextest` takes its test threads from the second. `RUST_TEST_THREADS` is
# deliberately not set — neither repository in scope runs `cargo test`, and a key nothing
# reads is one more value to keep in step.
JOBS_KEY="CARGO_BUILD_JOBS"
THREADS_KEY="NEXTEST_TEST_THREADS"

die() { printf '%s\n' "$1" >&2; exit 1; }

case "$DRY_RUN" in 1 | 0) ;; *) die "DRY_RUN must be 0 or 1, got '$DRY_RUN'" ;; esac
[ -n "$TOKEN" ] || die "FABRO_DEV_TOKEN (or FABRO_API_TOKEN) is not set"
for tool in jq curl; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required but not on PATH"
done

tmp="$(mktemp -d)" || die "could not create a temporary directory"
trap 'rm -rf "$tmp"' EXIT HUP INT TERM

# ------------------------------------------------------------ 1. read them all ----
# The list carries each entry's `revision`, which `If-Match` needs. Fetch to a file, then
# filter: piping curl into jq would take jq's exit status, so an API outage would look like
# "no such environment".
code="$(curl -sS -o "$tmp/list.json" -w '%{http_code}' \
  -H "Authorization: Bearer $TOKEN" "$API_URL/environments" 2>/dev/null)" || code=000
case "$code" in
  200) ;;
  *) die "GET $API_URL/environments answered $code: $(head -c 300 "$tmp/list.json" 2>/dev/null)" ;;
esac

# ------------------------------------------------------------ 2. which ones ----
# Named arguments restrict the run. The default is every environment: a key nothing reads
# costs nothing, and a list kept here would need an edit the day a repository gains a Rust
# crate.
if [ "$#" -gt 0 ]; then
  wanted=""
  for id in "$@"; do
    given="$(jq -r --arg id "$id" '[.data[] | select(.id == $id)] | length' "$tmp/list.json")"
    [ "$given" = 1 ] ||
      die "no environment '$id'; have: $(jq -r '[.data[].id] | join(", ")' "$tmp/list.json")"
    wanted="$wanted $id"
  done
else
  wanted="$(jq -r '.data[].id' "$tmp/list.json" | tr '\n' ' ')"
fi

# ------------------------------------------------------------ 3. one at a time ----
changed=0
same=0
failed=0
for id in $wanted; do
  row="$(jq -c --arg id "$id" '.data[] | select(.id == $id)' "$tmp/list.json")"
  cpu="$(printf '%s' "$row" | jq -r '.resources.cpu // empty')"
  case "$cpu" in
    '' | *[!0-9]*)
      printf '%s: resources.cpu is %s, so there is no count to derive; skipped\n' \
        "$id" "$(printf '%s' "$row" | jq -r '.resources.cpu | tostring')" >&2
      continue
      ;;
  esac
  if [ "$cpu" -lt 1 ]; then
    printf '%s: resources.cpu is %s, so there is no count to derive; skipped\n' "$id" "$cpu" >&2
    continue
  fi
  rev="$(printf '%s' "$row" | jq -r '.revision')"
  have_jobs="$(printf '%s' "$row" | jq -r --arg k "$JOBS_KEY" '.env[$k] // empty')"
  have_threads="$(printf '%s' "$row" | jq -r --arg k "$THREADS_KEY" '.env[$k] // empty')"
  if [ "$have_jobs" = "$cpu" ] && [ "$have_threads" = "$cpu" ]; then
    printf '%s: %s and %s are already %s\n' "$id" "$JOBS_KEY" "$THREADS_KEY" "$cpu"
    same=$((same + 1))
    continue
  fi
  body="$(printf '%s' "$row" | jq -c \
    --arg jobs "$JOBS_KEY" --arg threads "$THREADS_KEY" --arg n "$cpu" \
    '{provider, cwd, image, resources, network, lifecycle, labels,
      env: ((.env // {}) + {($jobs): $n, ($threads): $n})}')"
  if [ "$DRY_RUN" != 0 ]; then
    printf '%s: would set %s=%s %s=%s (now %s / %s)\n' \
      "$id" "$JOBS_KEY" "$cpu" "$THREADS_KEY" "$cpu" \
      "${have_jobs:-unset}" "${have_threads:-unset}"
    printf '%s' "$body" | jq -S . | sed 's/^/  /'
    changed=$((changed + 1))
    continue
  fi
  code="$(curl -sS -o "$tmp/put.json" -w '%{http_code}' -X PUT \
    -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -H "If-Match: $rev" --data-binary "$body" \
    "$API_URL/environments/$id" 2>/dev/null)" || code=000
  case "$code" in
    200)
      printf '%s: set %s=%s %s=%s\n' "$id" "$JOBS_KEY" "$cpu" "$THREADS_KEY" "$cpu"
      changed=$((changed + 1))
      ;;
    412)
      printf '%s\n' "$id: If-Match 412 — the environment changed between the read and the write," \
        "so something else is editing it. Nothing was written; re-run." >&2
      failed=$((failed + 1))
      ;;
    *)
      printf '%s: PUT answered %s: %s\n' "$id" "$code" "$(head -c 300 "$tmp/put.json" 2>/dev/null)" >&2
      failed=$((failed + 1))
      ;;
  esac
done

printf '\n%s environment(s): %s %s, %s already set, %s failed\n' \
  "$(printf '%s' "$wanted" | wc -w | tr -d ' ')" "$changed" \
  "$([ "$DRY_RUN" = 0 ] && echo changed || echo "would change")" "$same" "$failed"
[ "$failed" -eq 0 ] || exit 1
