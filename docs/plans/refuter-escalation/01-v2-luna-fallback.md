# 01. ralph-v2's Refuter fallback leaves GLM out

Read `00-overview-and-contracts.md` first (D11, and the Facts' *Fallbacks* line).

ralph-v2's `.refute` (gpt-6-luna) falls back to `zai:glm-5.3-flash` first. GLM is the family
of both hosted reviewers (`glm-5.4`), so a luna outage would make the Refuter and the
reviewers one family, which ADR 0013 D6 forbids. Its comment already says the fallback is
"neither OpenAI nor GLM". ralph's row is the target.

## Steps

1. In `.fabro/workflows/ralph-v2/workflow.toml`, replace the `gpt-6-luna` row and its
   two-line comment with:

   ```toml
   # The adversarial reviewer (`.refute`): an OpenRouter model that is neither OpenAI nor
   # GLM, so an OpenAI outage still leaves a Refuter independent of the coder and the
   # reviewers (ADR 0013 D6). ralph's row is the same.
   "gpt-6-luna" = ["orfallback:qwen3.8-27b"]
   ```

2. Leave every other row unchanged. The generated `FABRO_IO_MANIFEST` block does not change.

## Done when

- `grep -n '"gpt-6-luna"' .fabro/workflows/ralph*/workflow.toml` prints the same right-hand
  side, `["orfallback:qwen3.8-27b"]`, for both packages.
- `git diff .fabro/workflows/ralph-v2/workflow.toml` touches only that comment and that row.
- `make check` passes. Commit: `fix(ralph-v2): the Refuter's fallback leaves GLM out`.
