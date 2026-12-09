# 05. The report lists the escalation's rulings

Read `00-overview-and-contracts.md` first: C8, D13, and the Facts' *The report* line.

The PR comment shows the Refuter's findings from `refute.json`. After an escalation, a reader
needs to see which held findings gpt-6.1-terra cleared and on what ground, or a merged PR
shows `not_met` criteria with no explanation. The renderer lives in the shared phase's
`rm_setup`, and ralph's and ralph-v2's `merge_prep` are its R10 copies, so the change is made
once and copied. #92 changed this renderer the same way; follow its shape (the
`hygiene_rulings.json` copy line and the `ruling_line` helper).

## Steps

1. **`rm_setup`** (`.fabro/workflows/_shared/review-merge/review-merge.fabro:65`):
   - In `render_comment.sh`, after the `hygiene_rulings.json` copy line (`:238`), add the same
     test-and-copy for `review/refute_escalation_checked.json` to
     `$T/refute_escalation_checked.json`, writing `[]` otherwise.
   - Add `--slurpfile resc $T/refute_escalation_checked.json` to the `jq -rn -f
     /tmp/fabro/render.jq` call (`:257`).
   - In `render.jq`, bind `($resc[0] // []) as $RE` where the other contracts are bound.
   - Change *Unmet criteria* (`:144`) and *Refuter* (`:168`) as C8 says. Collapse whitespace
     in every field with the helper the rulings lines use.
   - Extend the `//` comment above `rm_setup` with one paragraph saying what this adds, that
     only ralph and ralph-v2 write the file, and that a missing file renders as before.

2. **Copies.** Copy `rm_setup`'s script over the scripts of `merge_prep` in
   `.fabro/workflows/ralph/workflow.fabro` (`:2801`) and in
   `.fabro/workflows/ralph-v2/workflow.fabro` (`:2641`). Their R10 rows have no replacements.

3. **Gate tests** in `ops/gate_tests/test_merge_report.py`:
   - `test_render` (`:264`) and `test_render_rulings` (`:439`) pass unchanged.
   - New `test_render_escalation`:
     - **Byte for byte.** With the file missing, and with `[]`, the comment is byte for byte
       the comment rendered before this task. Render both and compare with the output of
       the unchanged program: keep a copy of the old `render.jq` in the test's `tmp_path`, or
       compare against the missing-file render.
     - **A cleared criterion.** The *Unmet criteria* line carries
       ` (cleared on escalation: met)`.
     - **The Escalation block.** It reads `Escalation (gpt-6.1-terra): 1 of 2 held
       finding(s) cleared.`, with one line per entry. An upheld entry whose clear failed shows
       its ` - check: <reason>`.
     - **Whitespace.** A field with a newline renders on one line.
     - **A non-array file.** A file holding an object renders as `[]` does.

## Done when

- `make check` passes, with R10 holding all three copies identical and the new test.
- Rendering a backlog fixture (no escalation file) gives the same bytes as before this task.
- Commit: `feat(review-merge, ralph, ralph-v2): the report lists the escalation's rulings`.
