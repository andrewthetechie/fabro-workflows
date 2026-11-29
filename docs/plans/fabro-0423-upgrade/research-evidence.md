# Research evidence (2026-11-29, on the Mac)

This file records how the overview's **verified** findings were observed, so that any of them can
be repeated. Paths under the session's scratch directory are written as `$S`. Every run here used
a fresh local storage directory, the `local` sandbox provider and no LLM. Nothing reached the host
or a GitHub repository.

## Binaries

```sh
gh release download v0.423.0-nightly.0 -R fabro-sh/fabro -p 'fabro-aarch64-apple-darwin.tar.gz*'
shasum -a 256 -c fabro-aarch64-apple-darwin.tar.gz.sha256   # OK
# fabro 0.423.0-nightly.0 (526d61b 2026-11-20)
# fabro 0.362.0-nightly.0 (a192bce 2026-09-20)   (the same for v0.362.0-nightly.0)
```

`HOME` pointed at an empty directory, and `FABRO_NO_UPGRADE_CHECK=1` was set.

## F2, F3, F5: validation

`fabro validate` from the repository root, on 0.362 and 0.423, for each package. On 0.362 every
package printed `Validation: OK`. On 0.423:

- the eleven packages without imports failed only on `{{ vars.* }}`
  (`unsupported.template.unbound_input`, F5).
- the five importing packages also failed with `attractor.file_not_found` on every prompt inside
  the import, and printed lower counts (`Backlog (55 nodes, 139 edges)`, F3).

On a copy of `.fabro/` with `{{ vars.NAME }}` replaced by `VAR_NAME`, `fabro validate
workflow.fabro` run **inside each package directory** printed `Validation: OK` and the counts of
F2 for all sixteen packages.

## F4: the minimal import repro

```sh
mkdir -p .fabro/workflows/a .fabro/workflows/_shared/s/prompts .fabro/workflows/b/sub/prompts
cat > .fabro/workflows/_shared/s/s.fabro <<'EOF'
digraph S { start [shape=Mdiamond]; exit [shape=Msquare]; work [prompt="@prompts/p.md"]; start -> work -> exit }
EOF
echo hi > .fabro/workflows/_shared/s/prompts/p.md
printf '_version = 1\n[workflow]\ngraph = "workflow.fabro"\n' > .fabro/workflows/a/workflow.toml
cat > .fabro/workflows/a/workflow.fabro <<'EOF'
digraph A { start [shape=Mdiamond]; exit [shape=Msquare]; ph [import="../_shared/s/s.fabro"]; start -> ph -> exit }
EOF
# b: the same graph with the shared phase copied to b/sub/, imported as "sub/s.fabro"
```

| Case | 0.362 | 0.423 from the root | 0.423 from the package directory |
|---|---|---|---|
| `a` (`../_shared/…`) | OK | `refers to @../_shared/s/prompts/p.md … cannot be read (attractor.file_not_found)` | OK |
| `b` (`sub/…`) | OK | OK | OK |

On the local 0.423 **server**, `fabro run backlog --dry-run` (and `pr-review`, `issue-triage`)
failed with `could not create run ╰─▶ run intent could not be compiled: Validation failed:
attractor.file_not_found: node review_merge.standards prompt refers to
@../_shared/review-merge/prompts/standards.md.j2 …`. After `backlog/shared/review-merge/` was
added as a copy and the import changed to `shared/review-merge/review-merge.fabro`, the same run
creation failed only on `fabro.model.no_ready_provider` (no LLM configured), which shows that the
graph compiled. 0.362 validated the same tree.

## The local server

```sh
# settings.toml: [server.listen] 127.0.0.1:39998, [server.auth] methods = ["dev-token"],
# [server.sandbox.providers.local] enabled = true, [environments.local] provider = "local"
SESSION_SECRET=<random> FABRO_DEV_TOKEN=fabro_dev_<64 hex> \
  fabro server start --foreground --no-web --storage-dir $S/fstore
fabro auth login --dev-token "$FABRO_DEV_TOKEN"
fabro variable set PROBE_VAR hello-var
fabro run probe --auto-approve --environment local      # from a git repo holding the probe
```

0.423 refuses to start without `SESSION_SECRET` when auth is configured, and refuses a dev token
that is not `fabro_dev_` plus 64 hex characters.

## The probe graph (F10, F11, F12, F14, F20, F21)

```dot
digraph Probe {
  graph [goal="probe", stall_timeout="5m"]
  start [shape=Mdiamond]
  exit [shape=Msquare]
  route [shape=parallelogram, output_schema="routing", script="echo '{\"context_updates\":{\"probe_key\":\"v1\",\"issue_seen\":\"{{ inputs.issue_number }}\"}}'"]
  runid [shape=parallelogram, stdin_source="context.internal.run_id", script="echo stdin=$(cat); echo env_run=${FABRO_RUN_ID:-unset}; env | grep -c GIT_AUTHOR || true"]
  flaky [shape=parallelogram, script="echo flaky-visit"]
  selfless [shape=parallelogram, script="echo selfless-visit"]
  fail [shape=parallelogram, script="echo boom; exit 3"]
  start -> route -> runid -> flaky
  flaky -> flaky [condition="context.never_set=yes"]
  flaky -> selfless
  selfless -> fail
  fail -> exit [condition="outcome=failed"]
  fail -> exit
}
```

Its `workflow.toml` had host hooks (`sandbox = false`) on `stage_start`, `stage_complete`,
`checkpoint_saved` and `run_complete` that saved their stdin and environment. It also had an
`edge_selected` hook (matcher `^(flaky|selfless)$`, blocking) that printed
`{"decision":"override","edge_to":"<FABRO_NODE_ID>"}` once per node.

Observed:

- `flaky` ran twice (`flaky@2`, shown as `flaky → flaky continue (loop) when
  context.never_set=yes`). `selfless` ran once. The override without an edge was ignored (F10).
- The `checkpoint_saved` hook never ran. The stream holds eight `checkpoint` platform records, each
  with a new `git_commit_sha` and `diff_summary.files_changed: 0` (F9, F20).
- The `stage_complete` stdin of `route`:
  `{"event":"stage_complete","run_id":"petri","workflow_name":"Probe","node_id":"route","node_label":"route","handler_type":"command","status":"succeeded"}`.
- The `edge_selected` stdin:
  `{"event":"edge_selected","run_id":"petri",…,"node_id":"runid","handler_type":"command","edge_from":"runid","edge_to":"flaky"}`.
  The matcher `^(flaky|selfless)$` matched it through `edge_to` (F12).
- A host hook's environment: `FABRO_RUN_ID=petri`, `FABRO_EVENT`, `FABRO_NODE_ID`,
  `FABRO_WORKFLOW`, `FABRO_CONFIG`, `FABRO_LOG_DESTINATION`. There was no `FABRO_HOOK_CONTEXT`
  (F11, F12).
- The `runid` node printed `stdin=petri` and `env_run=unset`, and two `GIT_AUTHOR_*` variables
  (F11, F12).
- The workspace branch was `fabro/run/01M8M5K4F73SVFF6H321A9E9JG` (the run's ULID), with commits
  `fabro(<ULID>): <node> (<status>)`.
- `fail` failed with class `exit_status:3`, and the run ended `{"kind":"succeeded","reason":"completed"}` (F21).
- `run.started` carried `"key": "<the run ULID>"` and `"middleware_chain": ["circuit-breaker"]`.
  So Petri knows the real id, and only the hook and command surfaces show `petri`.

A second probe added sandbox hooks (`sandbox = true`) and a server variable:

- The sandbox hook got `FABRO_HOOK_CONTEXT=<workspace>/.fabro-hook-context-<n>.json`, whose
  content added `cwd` (the workspace path, which on the local provider contains the run ULID),
  `attempt` and `max_attempts`.
- `[run.environment.env] PROBE_VAR = "{{ vars.PROBE_VAR }}"` gave `PROBE_VAR=hello-var` in commands
  and hooks (F5).
- A run without `-I issue_number=…` was refused: `could not create run … unsupported.template.unbound_input:
  node envs script reads {{ inputs.issue_number }}, which no input binds` (F6).
- `stage_failed` stdin: `{"event":"stage_failed",…,"status":"failed","failure_reason":"script exited with status 4\nboom"}`.
- A command with `max_retries=1` that exited 4 ran once (F8).

## Stream excerpts (F13, F14)

A page: `{"data":[…149 items…],"event_contract_version":6,"meta":{"has_more":false}}`. Item counts
for the first probe: 40 `step.progress.recorded`, 16 `wait.state.changed`, 9 `admission.decided`,
8 each of `visit.started`, `token.emitted`, `step.started`, `step.finished`, `visit.completed`,
`routing.resolved`, 7 `route.applied`, and platform `checkpoint` ×8, `run.lifecycle` ×6,
`run.created`, `run.branch`, `git.identity`, `run.diff`.

`step.finished` of `route` (shortened):

```json
{"subject": {"node": {"name": "route", "kind": "attractor/command",
   "meta": {"kind": "command", "edges": {"1": {"to": "runid", "label": null}}}},
   "firing": 2, "visit": 1, "attempt": 1},
 "record": {"body": {"event": "step.finished", "outcome": {"status": "success",
   "output": {"exit_status": 0, "outcome": "succeeded", "failure_class": ""},
   "context_updates": {"command.output": "…", "failure_class": "", "issue_seen": "7", "probe_key": "v1"}}}},
 "derived": {"final": true, "exhausted": false}}
```

`route.applied` of the `flaky` self-edge (shortened):

```json
{"subject": {"node": {"name": "flaky", "meta": {"edges": {
   "3": {"to": "flaky", "label": null, "condition": "context.never_set=yes"},
   "4": {"to": "selfless", "label": null}}}}, "visit": 2},
 "record": {"body": {"event": "route.applied", "kind": "edge", "firing": 4, "group": 0, "edge": 3}},
 "derived": {"target": {"name": "flaky"}, "transition": "Continue", "back": true}}
```

`run.lifecycle` platform record: `{"kind":"run.lifecycle","transition":"succeeded","status":{"kind":"succeeded","reason":"completed"}}`.

`GET /runs/{id}/state` checkpoints: `{"seq":28,"checkpoint":{"timestamp":"…","current_node":"start","git_commit_sha":"f516f7f…"},"diff":{…}}`. There are no context values (F15).

`GET /runs/{id}/stages` item: `{"graph_visit":1,"handler":"command","id":"route@1","name":"route","node_id":"route","started_at":"…","status":"succeeded","usage":{"tokens":{…}},"visit":1,"wall_time_ms":47}` (F16).

## The API spec diff (F13, F16)

```sh
git diff v0.362.0-nightly.0 v0.423.0-nightly.0 -- docs/public/api-reference/fabro-api.yaml
```

Removed paths: `/runs/{id}/checkpoint`, `/runs/{id}/events/{seq}`, `/runs/{id}/stages/{stageId}/events`.
Added: `/runs/{id}/artifacts/content/{digest}` and six `/runs/{id}/petri/*` paths. Removed schemas
include `RunEvent`, `EventEnvelope`, `PaginatedEventList`, `EventOrder`, `BeforeSeq`. The `Run`,
`RunStage` and `RunUsage` schemas are unchanged.
