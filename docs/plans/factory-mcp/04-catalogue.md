# Task 04: the catalogue, its drift gate and `get_factory_map`

Read `00-overview-and-contracts.md` first (F13, C10 `get_factory_map`, C11). Read
`ops/fabro-io-manifest.py`, the model for a generate-and-check gate, and step 2 of `ops/check.sh`.
Read the `AGENTS.md` *Layout* row for `.fabro/workflows/` to learn what each package does and
what fires it.

## Goal

A session learns the factory's packages, labels, terms and ADRs in one call each, from a file that
`make check` keeps in step with its sources.

## Steps

1. **`ops/factory-mcp/packages.toml`** (C11). Write one row per package directory. Take `does` and
   `fired_by` from `AGENTS.md`'s layout row and *The server*, and from each package's
   `workflow.toml` comment where it has one.
   - `issue-sharpen` is `sharpen-queue`.
   - The six box-only packages are `background`, and `box-noop` is also `hand`.
   - `ralph-v2` is `scheduler` and `hand`.
   - If a package's trigger is unclear from those sources, stop and report it rather than guess.
2. **`ops/factory-mcp/catalogue.py`** (C11).
   - The term parser follows F13 exactly: a term starts at a line matching
     `^\*\*(.+?)\*\*( \*\(retired\)\*)?:$`, and its text runs to the next term or the end.
   - Test it in `ops/tests/` with `unittest`, on a small fixture `CONTEXT.md`. Cover a normal term,
     a retired term and a term whose text contains bold words.
   - Test the package-directory check both ways: a missing row, and a row with no directory.
3. **Generate** `ops/factory-mcp/catalogue.json` and commit it.
4. **Gate.** Add a step to `ops/check.sh`, after step 2:
   `python3.11 ops/factory-mcp/catalogue.py check`. It runs always, because it needs no cargo.
   Show that it fails: change one word in a scratch copy of `CONTEXT.md` (`--context` and similar
   path flags make this possible without touching the real file), confirm `check` exits 1, and
   restore.
5. **`get_factory_map`** in the crate (C10). Embed with `include_str!` and parse once at startup.
   Tests:
   - each section's result is ≤ 8192 bytes **whole**, with no `truncated`. If one is not, stop
     and report its size.
   - `term` lookup is case-insensitive
   - an unknown term is `not_found`
   - `term` without `section=terms` is `bad_argument`
   - no `section` lists the four sections

## Done when

- `CHECK_CARGO=always make check` passes with the new step. A deliberately stale catalogue makes
  it fail.
- `catalogue.json` is committed, and a fresh `generate` leaves it unchanged.
- One local commit: `feat(factory-mcp): catalogue, drift gate, get_factory_map (factory-mcp 04)`.
