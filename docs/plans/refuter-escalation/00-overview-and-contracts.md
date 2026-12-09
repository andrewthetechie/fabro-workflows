# Refuter escalation: overview and canonical contracts

**Status:** planned 2026-12-08 with the operator, from a study of the Refuter's runs.
Built 2026-12-08, not pushed. ADR 0013 gains an amendment in task 07.

**Read this file first.** Every task in this folder assumes the decisions, facts and
contracts below. If a task and this file disagree, this file is correct: stop and report the
conflict. **Before you edit a `.fabro` file or a `workflow.toml`, invoke the `/fabro-workflow`
skill**, then read `docs/agents/invariants-graph.md`, `docs/agents/invariants-ralph.md` (*The
Refuter*) and `docs/agents/invariants-ralph-v2.md`. Before task 06, read `ops/README.md`
*The coder scheduler*.

## Hard rule for this series: do not push

A push to `main` is a deploy: every automation reads `.fabro/workflows/**` from `main` at fire
time (`AGENTS.md`). The operator's reviewer reads the whole series before anything reaches
`main`.

- Work tasks 01–07 in order. Commit each task locally on `main`: one commit per task, with the
  Conventional Commit subject the task gives.
- After each task, run `make check` at the repository root with `gawk` first on `PATH`
  (`PATH="$(brew --prefix gawk)/libexec/gnubin:$PATH" make check`; two backlog gate tests fail
  under BSD awk). For task 06, also run `uv run pytest` in `ops/scheduler/` and `cargo test` in
  `ops/factory-mcp/`. All of it must pass.
- Do not run `git push`, any `make deploy*`, `make compose-up`, `make check-host`, `ssh`, or a
  `gh` command that writes. Do not edit a target repository.
- **Stop after task 07** and report: the commits, the check results, the node and edge counts
  you expect `make check-host` to print for `Ralph` and `RalphV2`, and anything you could not
  do or did differently from this folder. Task 08 is the reviewer's.

## Goal

The Refuter (`.refute`, gpt-6-luna) is reliable and cheap: 425 visits from 2026-11-10 to
2026-12-08, no timeout, one invalid result, about $0.007 a visit. Its **holds** are where it
costs: in that window 44 ralph and 7 ralph-v2 runs ended with the Refuter holding the PR,
33 of the 35 held ralph PRs were merged by hand later (median 8.5 h after the run), and only 11
of those carried an operator commit. Of nine final-round holds read in full, three were
real, two real but trivial, three were literal misreadings (a `grep` criterion marked
`unverifiable` while the evidence quoted the answer, a gap the Refuter's own evidence called
pre-existing on `origin/main`, two closure annotations judged against "differ only by the
runner name"), and one was correct by the rules.

This series:

1. Fixes two prompt faults behind those misreadings (task 02).
2. Sends every Refuter hold to a stronger model, **gpt-6.1-terra**, which may **clear** a held
   finding it can show is wrong. When every held finding is cleared, the hold lifts and the
   run continues as if the Refuter had passed (tasks 03–05).
3. Takes GLM out of ralph-v2's luna fallback chain (task 01).
4. Measures the escalation (task 06).

## What this is

| Piece | Path | Task |
|---|---|---|
| ralph-v2's `gpt-6-luna` fallback row | `.fabro/workflows/ralph-v2/workflow.toml` | 01 |
| The Refuter prompt: search criteria, the pre-existing check | `ralph/prompts/refute.md.j2`, `ralph-v2/prompts/refute.md.j2` | 02 |
| The escalation in ralph: schema, prompt, manifest stage, three nodes, edges, Sealed lists, `io-guard` | `.fabro/workflows/ralph/`, `_io/`, `ops/gate_tests/test_ralph.py` | 03 |
| The escalation in ralph-v2: R10 copies and rows, edges, manifest | `.fabro/workflows/ralph-v2/`, `_io/`, `ops/check-graph-invariants.py`, `ops/gate_tests/test_ralph_v2.py` | 04 |
| The PR report shows the rulings | `_shared/review-merge/review-merge.fabro` (`rm_setup`), both `merge_prep` copies, `ops/gate_tests/test_merge_report.py` | 05 |
| The run summary, the scorecard row, the MCP field | `ops/scheduler/`, `ops/factory-mcp/` | 06 |
| ADR 0013 amendment, invariants rows, `docs/README.md`, `BASELINE` | `docs/`, `ops/check-host.sh` | 07 |
| Review, push, deploy, the read | reviewer and operator | 08 |

The prompt and schema of the new stage are in `assets/`. Copy them byte for byte: they are
what the operator's review read.

## Decisions (settled; do not re-open)

| # | Decision |
|---|---|
| D1 | **Every hold with findings escalates.** A Refute round whose `refute_gate` routes `hold` with verdict `fail` and a loop that has not run out goes to the escalation, at any round: an unverifiable-only hold in round 1 and a round-3 hold alike. |
| D2 | **Three holds never escalate.** A loop that ran out (a human must finish the Tasks), an `invalid` verdict (there are no findings to judge), and a round whose `hygiene_rulings.json` holds a `tampering` ruling (that hold is the diff-hygiene gate's, ADR 0013 #92 amendment). |
| D3 | **The escalation is gpt-6.1-terra**, class `.refute-escalate`, `reasoning_effort: high`. It is OpenAI, a family unlike the coder's (the box) and the reviewers' (GLM), so ADR 0013 D6's independence holds. Its overlay row exists (`ops/settings.toml.example:337`, live since 2026-11-26). |
| D4 | **No fallback.** Neither `workflow.toml` gets a `[run.model.fallbacks]` row keyed `gpt-6.1-terra`. A failed or timed-out escalation leaves the hold standing: today's outcome. |
| D5 | **Clear only wrong findings.** The three **grounds** are `met` (criterion), `wrong` (defect) and `pre_existing` (either), each with evidence code can check (C4). A real finding is upheld however small: severity is not a ground. |
| D6 | **A full clear is a pass.** When every held item is cleared, the gate writes `refute_verdict` = `pass` and the route `pass`, and the run continues exactly as a Refuter pass does: the reviews' findings become Tasks or the extra review pass runs (`review_gate`), and every merge gate still applies. A partial clear leaves the hold standing, and the reason lists only what was upheld. |
| D7 | **The escalation judges only the held items.** It raises no new finding and never sees the Refuter's `met` criteria, the reviewers' results, the Task list or the progress log (C6). |
| D8 | **Fail closed.** `refute_escalate_prep` and `refute_escalate_gate` always exit 0, and every path that is not a checked full clear leaves the hold as `refute_gate` wrote it. |
| D9 | **No switch.** The escalation is on from the push. The off path is a revert commit (task 08). |
| D10 | **The scheduler keeps the Refuter's own verdicts.** `run_summary.refute` still reads only `refute_gate`; the escalation is a separate record (C9), so the scorecard's Refuter rows stay comparable with their history. |
| D11 | **ralph-v2's luna fallback is `["orfallback:qwen3.8-27b"]`**, as ralph's is. `zai:glm-5.3-flash` is the reviewers' family. |
| D12 | **Prompt fixes only, no gate rule, for the pre-existing check.** A gate that dropped findings citing `origin/main` would also drop real regressions, whose evidence contrasts the branch with `origin/main`. The escalation's `pre_existing` ground is the backstop. |
| D13 | **Scope is ralph and ralph-v2.** The shared review-merge phase's Refuter prompt (`backlog`, `pr-review`, `dependabot`) is unchanged. Its report renderer changes (C8) only in a way that renders byte for byte as before when the new file is absent. |
| D14 | **Timeout 20m, `max_retries=1`** on `refute_escalate`. It is a bound, not a measurement; task 08's read re-derives it. |

## Facts (verified 2026-12-08 at `8b2d445`)

- **The Refuter nodes.** ralph: `refute_prep` at `.fabro/workflows/ralph/workflow.fabro:1171`,
  `refute` at `:1276`, `refute_gate` at `:1355`; stylesheet `.refute` at `:79`. ralph-v2:
  `refute_prep` `:1509`, `refute` `:1602`, `refute_gate` `:1605`, `.refute` at `:57`. The v2
  nodes are R10 copies of ralph's: `refute_prep` with no replacement, `refute_gate` with one
  (`ops/check-graph-invariants.py:1714-1745`), and `refute.md.j2` is in `R10_V2_PROMPTS`
  (`:1772`).
- **`refute_gate`'s route.** `ROUTE=hold` when the verdict is `fail` and either no `not_met`
  or defect survives or `refute_visits` is 3; `tasks` otherwise; an exhausted loop forces
  `hold` (`ralph/workflow.fabro:1514-1545`). It writes `review/refute_verdict` (`:1501`),
  `review/refute_survivors.json` (`:1499`, the kept criteria and defects, tampering defects
  appended at `:1494`), `review/refute_reason.txt` (`:1510`, format "The refuter could not
  confirm the work is done: " + up to five items + "."), `/tmp/fabro/refute_route` (`:1546`),
  and publishes `refute_verdict`, `refute_route`, `loop_exhausted` and six more keys (`:1547`).
  An invalid result writes `invalid` and routes `hold` (`:1367-1372`).
- **The edges out of `refute_gate`.** ralph `:4202-4205` and `:4243`; ralph-v2 `:3659-3662`
  and `:3701`. A non-exhausted `hold` goes to `review_prep` in ralph and `review_gate` in v2.
- **Who reads the hold.** `review_gate` reads `/tmp/fabro/refute_route` (ralph `:1686`, v2
  `:1864`): `hold` adds no Task, `pass` lets review findings become Tasks or the extra pass.
  `merge_gate` check 14 reads `review/refute_verdict` and refuses anything but `pass`, with
  `refute_reason.txt` as the reason (ralph `:3161-3162`, v2 `:2955`).
- **The scorecard's bucket** for a held PR matches the word "refuter" in its reason
  (`ops/scheduler/src/fabro_scheduler/scorecard.py:74`).
- **The evidence rule `refute_gate` applies:** the first `[A-Za-z0-9_./-]+:[0-9]+` token's path
  must be a file, or the evidence holds a backticked span (`ralph/workflow.fabro:1384-1387`).
- **Stage I/O.** `_io/manifest.json` → `workflows.ralph.stages.refute`: inputs `issues`,
  `diff`, `omitted`, `hygiene`, `validation`, `delta`, `history`; output
  `/tmp/fabro/review/refute.json`, schema `refute`; Sealed list of ten paths. v2's adds
  `task_review/`, `task_plans/`, `task_plan.json`, `review/standards.json`,
  `review/spec.json`. `standards`, `spec`, `local_standards` and `local_spec` seal
  `review/refute.json` and five more Refuter files. The generator
  (`ops/fabro-io-manifest.py generate`) inlines `schemas/<name>.schema.json`; `make check`
  fails on drift (`ops/check.sh:65`). A new schema and a new stage need no `fabro-io` change
  and no `min_binary` change (`_io/README.md`; the binary reads the inlined schema,
  `ops/fabro-io/src/manifest.rs:102-107`).
- **`io-guard`'s matcher** lists every stage with Sealed paths: ralph
  `workflow.toml:265`, ralph-v2 `workflow.toml:281`. R11 fails a stage with Sealed paths that
  the matcher misses.
- **Fallbacks.** ralph `workflow.toml:47`: `"gpt-6-luna" = ["orfallback:qwen3.8-27b"]`.
  ralph-v2 `workflow.toml:48-50`: `"gpt-6-luna" = ["zai:glm-5.3-flash",
  "orfallback:qwen3.8-27b"]`, under a comment that says "neither OpenAI nor GLM". No row is
  keyed `gpt-6.1-terra` in either file; terra appears only as the last rung of `glm-5.4`.
  Fallbacks are keyed on the requested model and are not recursive.
- **The report.** `rm_setup` in `_shared/review-merge/review-merge.fabro:65` writes
  `/tmp/fabro/render.jq` (`:95`) and `render_comment.sh`; `render_comment.sh` copies
  `review/hygiene_rulings.json` into its render tree or writes `[]` (`:238`) and runs `jq -rn -f
  render.jq` with one `--slurpfile` per contract (`:257`). *Unmet criteria* is at `:144`,
  *Refuter* at `:168`. ralph's `merge_prep` (`ralph/workflow.fabro:2801`) is an R10 copy of
  `rm_setup` with no replacement, and v2's `merge_prep` (`ralph-v2/workflow.fabro:2641`) a copy
  of ralph's. #92 changed this renderer the same way (comment at `review-merge.fabro:54`).
- **The summary.** `summary.py` reads `refute_gate`'s `stage.completed` `context_updates` into
  `RefuteVerdict` rows (`ops/scheduler/src/fabro_scheduler/summary.py:695-712`, dataclass at
  `:243`); per-workflow node ids are the `NODES` table (`:123`). `run_summary` columns added
  after the first schema are the added-columns map, `"run_summary"` in `store.py:553-582`. The MCP `get_run`
  tool passes the summary fields named in `SUMMARY_FIELDS` and `DROP_ORDER`
  (`ops/factory-mcp/src/tools/get_run.rs:29-55`).
- **Gate tests.** `ops/gate_tests/test_ralph.py` runs ralph's `refute_prep` and `refute_gate`
  under real git (`:690-800`) and checks the round's edges (`:460-473`).
  `ops/gate_tests/test_ralph_v2.py` pins the issue-level edge block in `C7_EDGES` (`:2478`) and
  walks the round as the edges route it (`IssueRound`, `:2634`, `THE_ROUND` `:2717`).
  `test_merge_report.py::test_render` (`:264`) and `test_render_rulings` (`:439`) pin the
  renderer.
- **Baselines.** `ops/check-host.sh:43` `[ralph]="59 nodes, 155 edges"`, `:49`
  `[ralph-v2]="68 nodes, 176 edges"`.

## Contracts

### C1. Entry: the edges

In both graphs, the one edge `refute_gate -> <hold target> [condition="context.refute_route=hold
&& context.loop_exhausted=false"]` is replaced by two, and the new nodes get these edges
(`<hold target>` is `review_prep` in ralph, `review_gate` in ralph-v2):

```dot
refute_gate -> refute_escalate_prep     [condition="context.refute_route=hold && context.loop_exhausted=false && context.refute_verdict=fail"]
refute_gate -> <hold target>            [condition="context.refute_route=hold && context.loop_exhausted=false && context.refute_verdict=invalid"]
refute_escalate_prep -> refute_escalate [condition="outcome=succeeded && context.refute_escalate=true"]
refute_escalate_prep -> <hold target>
refute_escalate -> refute_escalate_gate [condition="outcome=succeeded"]
refute_escalate -> refute_escalate_gate
refute_escalate_gate -> <hold target>
```

Every other `refute_gate` edge is unchanged. Each graph gains 3 nodes and 6 edges: ralph
62 nodes and 161 edges, ralph-v2 71 and 182, if `fabro validate` counts as it did at
`8b2d445`. The reviewer confirms the counts with `make check-host` (task 08).

### C2. `refute_escalate_prep`

`shape=parallelogram, timeout="2m", output_schema="routing"`. In order:

1. Delete `review/refute_held.json`, `review/refute_escalation.json` and
   `review/refute_escalation_checked.json`.
2. Skip, publishing `refute_escalate=false` and `refute_escalate_skip` with the reason, when:
   `review/hygiene_rulings.json` holds any entry with `ruling == "tampering"` (`tampering`);
   `review/refute_survivors.json` is missing or not a JSON object (`no_survivors`); or it holds
   no criterion whose status is not `met` and no defect (`nothing_held`).
3. Otherwise write `review/refute_held.json`:

   ```json
   {"round": 2,
    "criteria": [{"id": "c1", "status": "not_met", "criterion": "...", "evidence": "..."}],
    "defects":  [{"id": "d1", "file": "src/x.rs", "line": 244, "scenario": "..."}]}
   ```

   `round` is `/tmp/fabro/refute_visits`. `criteria` is every survivor criterion whose
   `status` is not `met`, in file order, numbered `c1`, `c2`, ...; `defects` is every survivor
   defect in file order, numbered `d1`, .... Publish `refute_escalate=true` and
   `refute_escalate_skip=""`.

Any command that fails takes the skip branch with reason `error`. The node exits 0 on every
path.

### C3. `refute_escalate` and its output

```dot
refute_escalate [label="Escalate the Refuter's hold", class="refute-escalate", timeout="20m", max_retries=1, prompt="@prompts/refute_escalate.md.j2"]
```

Stylesheet line in both graphs, after `.refute`:
`.refute-escalate  { model: gpt-6.1-terra; reasoning_effort: high; }`, with a comment line in
the class table naming D3 and D4.

The prompt is `assets/refute_escalate.md.j2`. Output `/tmp/fabro/review/refute_escalation.json`,
schema `refute_escalation` (`assets/refute_escalation.schema.json`, installed as
`_io/schemas/refute_escalation.schema.json`).

Manifest stage `refute_escalate` in `workflows.ralph.stages` and `workflows.ralph-v2.stages`,
`live: true`, `box: false`, `also: []`, prompt path its own package's, inputs in this order:

| name | path | required | about |
|---|---|---|---|
| `held` | `/tmp/fabro/review/refute_held.json` | true | the Refuter's held criteria and defects, each with its id |
| `issues` | `/tmp/fabro/review/refute_issues.json` | true | the issues this run closes, each with number, title and body; may be [] |
| `diff` | `/tmp/fabro/review/refute_diff.patch` | true | copy `refute`'s entry |
| `omitted` | `/tmp/fabro/review/refute_omitted.txt` | true | copy `refute`'s entry |
| `validation` | `/tmp/fabro/review/refute_validation.md` | true | copy `refute`'s entry |

### C4. `refute_escalate_gate`: the checks

`shape=parallelogram, timeout="5m", output_schema="routing"`. Shell variables: `R=/tmp/fabro/review`,
`H=$R/refute_held.json`, `E=$R/refute_escalation.json`.

1. **Receipt.** As `refute_gate`'s: the visit in `/tmp/fabro/.io/stage.json` must equal
   `._io.visit` in `$E`. A miss is outcome `invalid` (C5).
2. **One ruling per held id.** Group `$E.rulings` by `id` after `unique`. An id with two
   different entries, and a held id with none, is upheld with check `no single ruling`. An id
   not in `$H` is ignored, with one stderr line.
3. **Check each clear** by its ground. The item's kind comes from its id (`c` criterion, `d`
   defect):

   | ground | allowed for | the clear holds when |
   |---|---|---|
   | `met` | criterion | the evidence's first `[A-Za-z0-9_./-]+:[0-9]+` token names a file in the checkout (`[ -f ]`) that has a line N; or the evidence holds a backticked span whose first word is `grep`, `git grep`, `git ls-files`, `wc` or `test` |
   | `wrong` | defect | the evidence's first `[A-Za-z0-9_./-]+:[0-9]+` token names a file in the checkout that has a line N |
   | `pre_existing` | either | the evidence holds `origin/main:<path>:<N>` (path `[A-Za-z0-9_./-]+`, no `..`) and `git show origin/main:<path>` prints at least N lines |

   "Has a line N" means `N >= 1` and `sed -n "${N}p"` of it prints a line. A ground outside
   its allowed kind, or `none` with `clear`, fails the check. A failed check makes the ruling
   `uphold`, with the check's reason. The gate never runs a command from the evidence.
4. **Write `$R/refute_escalation_checked.json`**: a JSON array, one entry per held item in
   held order:

   ```json
   {"id": "c1", "kind": "criterion", "status": "not_met",
    "text": "<criterion>, or <file>[:<line>]: <scenario> for a defect",
    "ruling": "clear", "ground": "met", "evidence": "...", "check": "ok"}
   ```

   `status` is the Refuter's (`not_met`, `unverifiable`, or `defect`). `ruling` and `ground` are
   after the checks; `check` is `ok` or the reason a clear became an uphold.

### C5. `refute_escalate_gate`: the outcome

| outcome | when | writes |
|---|---|---|
| `cleared` | every held item's final ruling is `clear` | `review/refute_verdict` = `pass`; deletes `review/refute_reason.txt`; `/tmp/fabro/refute_route` = `pass` |
| `partial` | at least one clear and one uphold | `review/refute_reason.txt` rebuilt from the upheld items only, in `refute_gate`'s format, with ` (N cleared on escalation)` before the final `.`; verdict and route stay `fail` / `hold` |
| `upheld` | no clear | nothing beyond the checked file |
| `invalid` | the receipt failed, or `$E` or `$H` is unreadable | the checked file with every item `uphold`, check `no valid escalation result` |

It publishes `{"context_updates": {"refute_escalation": "<outcome>",
"refute_escalation_cleared": <n>, "refute_escalation_upheld": <n>, "refute_route": "<pass|hold>"}}`
and exits 0 on every path, so a fault leaves the hold as `refute_gate` wrote it (D8). The
reason keeps its opening words, so the scorecard still buckets it as `refuter`.

### C6. Sealing

- `refute_escalate`'s Sealed list is its package's `refute` Sealed list plus
  `/tmp/fabro/review/refute.json`, `/tmp/fabro/review/refute_verdict`,
  `/tmp/fabro/review/refute_reason.txt`, `/tmp/fabro/review/refute_survivors.json`,
  `/tmp/fabro/review/refute_dropped.json`, `/tmp/fabro/review/refute_history.md`,
  `/tmp/fabro/review/standards.json` and `/tmp/fabro/review/spec.json` (each once; v2's
  `refute` list already has the last two).
- `/tmp/fabro/review/refute_held.json`, `/tmp/fabro/review/refute_escalation.json` and
  `/tmp/fabro/review/refute_escalation_checked.json` join the Sealed list of `refute` and of
  every stage whose Sealed list names `/tmp/fabro/review/refute.json`, in both packages.
- `refute_escalate` joins `io-guard`'s matcher in both `workflow.toml` files.
- `refute_prep` deletes the three files at its top: append them to its `rm -f $R/refute.json
  ...` line. The line is in ralph's node and its R10 copy, so both change together.

### C7. ralph-v2

The three nodes are copies of ralph's, recorded in `R10_V2_COPIES` with `()`, and
`refute_escalate` joins `R10_V2_PROMPTS`. v2's prompt file is ralph's byte for byte. v2's edges
are C1's with `<hold target>` = `review_gate`.

### C8. The report

In `rm_setup` (`_shared/review-merge/review-merge.fabro`), then copied unchanged to ralph's
and v2's `merge_prep` (R10):

- `render_comment.sh` copies `review/refute_escalation_checked.json` to `$T/refute_escalation_checked.json`
  only when it is one JSON array (the `hygiene_rulings.json` line's test), and writes `[]`
  otherwise; the `jq -rn -f render.jq` call gains `--slurpfile resc $T/refute_escalation_checked.json`.
- `render.jq` binds `($resc[0] // []) as $RE`.
  - *Unmet criteria*: a non-met criterion whose text equals a `$RE` entry's `text` with
    `ruling == "clear"` renders with ` (cleared on escalation: <ground>)` after its status.
  - *Refuter*: when `$RE` is non-empty, after the Refuter's lines add a blank line,
    `Escalation (gpt-6.1-terra): N of M held finding(s) cleared.`, a blank line, and one line
    per entry: `- **<ruling>** <id> (<ground>) - <text> - <evidence>`, plus ` - check: <check>`
    when `check` is not `ok`. Whitespace in each field collapses to one space, as the rulings
    lines do.
- With the file missing or `[]`, the rendered comment is byte for byte today's.

### C9. The record

`refute_escalate_gate`'s `stage.completed` becomes a run-summary field `refute_escalation`: a JSON
array, in order, of `{outcome, cleared, upheld}`, NULL for a run summarized before it existed.
The scorecard gains one row (task 06).

## Tasks

| Task | File | Commit subject |
|---|---|---|
| 01 | `01-v2-luna-fallback.md` | `fix(ralph-v2): the Refuter's fallback leaves GLM out` |
| 02 | `02-refute-prompt-fixes.md` | `feat(ralph, ralph-v2): the Refuter runs search criteria and checks origin/main before it holds` |
| 03 | `03-escalation-ralph.md` | `feat(ralph): escalate a Refuter hold to gpt-6.1-terra` |
| 04 | `04-escalation-ralph-v2.md` | `feat(ralph-v2): escalate a Refuter hold to gpt-6.1-terra` |
| 05 | `05-report.md` | `feat(review-merge, ralph, ralph-v2): the report lists the escalation's rulings` |
| 06 | `06-measurement.md` | `feat(scheduler, factory-mcp): record the Refuter escalation` |
| 07 | `07-docs.md` | `docs(refuter-escalation): ADR 0013 amendment, invariants and baselines` |
| 08 | `08-review-deploy-measure.md` | the reviewer's and the operator's |
