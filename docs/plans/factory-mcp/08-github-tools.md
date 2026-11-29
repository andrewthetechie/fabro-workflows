# Task 08: `list_issues` and `get_precheck`

Read `00-overview-and-contracts.md` first (F10, C6, C8, C9, C10 `list_issues` and `get_precheck`,
C13). Read `fs/precheck.py` (the marker regex) and `CONTEXT.md` **Held issue**, **Split parent** and
**Child issue**.

## Goal

"What is waiting in repo X" and "what did the precheck say about issue N" are answered in one call
each, with the glossary's meaning of held.

## Steps

1. **GitHub client.** Base `https://api.github.com`, bearer `GITHUB_TOKEN`, with
   `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28` and a generic
   `User-Agent: factory-mcp`. It needs TLS through `ureq`'s `rustls` (C4). A test proves the agent
   is built with TLS. It does not reach the network.
2. **Record** (C13, `gh api` GET only) and anonymize into `fixtures/github/`:
   - `issues-list.json`, which must include an issue carrying `agent-held`, one carrying
     `agent-remainder`, one carrying `agent-split`, one carrying a `precheck-*` label, and one pull
     request, which the tool drops
   - `search-count.json`
   - `comments-precheck.json`: two precheck comments of different ages, one of them `blocked`
     with `blocker=`, and one ordinary comment
   - `comments-none.json`

   Replace every body text with placeholders except the marker line, which stays verbatim.
3. **`list_issues`.** Tests:
   - each flag
   - `held_count` from two search responses
   - pull requests dropped
   - `labels` joined as GitHub expects (comma-separated)
   - an 11th label → `bad_argument`
4. **`get_precheck`, issue form.**
   - Parse the marker with a Rust regex that accepts the same fields as `fs/precheck.py:56`.
   - Take the **newest** marker comment.
   - Page comments 100 at a time, up to 10 pages, inside the 60 s deadline.
   - Tests: newest wins, `blocker` is present only for `blocked`, no marker → `not_found`, and
     evidence is cut by the cap.
5. **`get_precheck`, calibration form.** Read `/api/background/calibration` (task 07's fixture).
   Rows are newest first and cut by the cap, with `see`. Only one of `repo` and `issue` →
   `bad_argument`.

## Done when

- `CHECK_CARGO=always make check` passes, `fixtures_are_anonymous` included.
- One local commit: `feat(factory-mcp): list_issues, get_precheck (factory-mcp 08)`.
