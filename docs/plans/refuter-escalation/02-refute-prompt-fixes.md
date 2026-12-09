# 02. The Refuter runs search criteria and checks origin/main before it holds

Read `00-overview-and-contracts.md` first (D12, D13).

Two faults in `refute.md.j2` caused false holds:

- **Search criteria.** A criterion such as ``grep -c "showErrorToast(refusalSentence"
  frontend/src/queries/leagueMutations.ts` prints `1` `` is a command criterion, so the prompt
  sends the Refuter to `validation`. `ci.sh` never runs a `grep`, so the Refuter marks it
  `unverifiable`, even when its own evidence quotes the line that answers it
  (womens-fantasy-sports PR #2461).
- **The pre-existing rule is a paragraph, not a step.** The Refuter held flakeradar PR #192 on a
  `not_met` whose evidence ends "This is the same unaccepted added-path case the baseline had
  (`origin/main` ...)". The *Done when* of Method step 3 checks defects against `origin/main`,
  but nothing checks a `not_met` criterion.

Edit `.fabro/workflows/ralph/prompts/refute.md.j2`, then copy it over
`.fabro/workflows/ralph-v2/prompts/refute.md.j2`. R10 (`R10_V2_PROMPTS`) fails `make check`
unless the two are identical. The shared phase's prompt
(`_shared/review-merge/prompts/refute.md.j2`) is out of scope (D13).

## Steps

1. **Rules.** In the *Read-only* bullet, replace the parenthesis
   ``(`grep`, `git log`, `git show`, `git diff`)`` with
   ``(`grep`, `git grep`, `git ls-files`, `git log`, `git show`, `git diff`, `wc`, `test`)``.

2. **Command criteria.** In the section's first paragraph, the sentence "Judge it from
   `validation` without running the command." spans a line break. Replace it with:

   ```markdown
   Judge it from `validation` without running the command, unless it is a search criterion,
   which you run yourself (**Search criteria**).
   ```

   Re-wrap the paragraph to the file's line width.

3. **Search criteria.** Insert this section directly before `## Criterion checks`:

   ```markdown
   ## Search criteria

   A **search criterion** is a command criterion whose command only reads the checkout: it
   is built from `grep`, `git grep`, `git ls-files`, `wc` and `test`, joined by `|` at most,
   with no `>`, `<`, `;`, `&&`, backquote or `$(`. `ci.sh` never runs one, so `validation`
   cannot answer it. Run the command yourself, exactly as the criterion writes it, from the
   checkout root, and judge from its output:

   - `met` when the output is what the criterion says ("prints nothing", "prints `1`",
     "shows lines only inside `applyLeagueRefreshPolicy`"). In `evidence`, put the command in
     backticks, then its output, or "no output".
   - `not_met` when it is not. Put the command in backticks and quote the lines that break
     the criterion.

   A criterion that names any other command is a command criterion (**Command criteria**).
   ```

4. **Pre-existing behaviour.** Append this paragraph to the end of the section:

   ```markdown
   A pre-existing gap never goes in `defects`. It makes a criterion `not_met` only when the
   criterion names its case, and then `evidence` quotes the criterion's words that name it.
   A finding whose own evidence says `origin/main` has the same gap is pre-existing by your
   own account.
   ```

5. **Method step 5.** Replace the step's text ("Re-open every `path:N` you cite and confirm
   it says what you claim. Then call `submit`.") with:

   ```markdown
   5. **Verify your claims.** Re-open every `path:N` you cite and confirm it says what you
       claim. Then, for every `not_met` criterion and every defect, read the same code on
       `origin/main` (`git show origin/main:<path>`): when the same input takes the same path
       there, move the finding to `summary` as **Pre-existing behaviour** says. Then call
       `submit`.
       *Done when* every `not_met` and every defect is checked against `origin/main`.
   ```

   Keep the indentation the other Method steps use (four spaces under the number).

6. Copy the file to ralph-v2: `cp .fabro/workflows/ralph/prompts/refute.md.j2
   .fabro/workflows/ralph-v2/prompts/refute.md.j2`.

## Done when

- `cmp .fabro/workflows/ralph/prompts/refute.md.j2 .fabro/workflows/ralph-v2/prompts/refute.md.j2`
  prints nothing.
- In that file, `grep -c '^## Search criteria$'` is 1, `grep -c 'Search criteria\*\*'` is at
  least 1 (the Command criteria pointer), and `grep -c 'pre-existing by your'` is 1.
- `git diff --stat` shows only the two prompt files.
- `make check` passes. Commit:
  `feat(ralph, ralph-v2): the Refuter runs search criteria and checks origin/main before it holds`.
