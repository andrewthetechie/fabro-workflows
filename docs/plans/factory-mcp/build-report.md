# Build report: #83's acceptance criteria against the built tree

Written by task 11 (2026-11-29) on local `main` at the task-11 commit, with tasks 01–10
committed below it (the relay ledger, `.scratch/factory-mcp-relay.md`, maps the commits).
Each criterion of #83 is judged **as amended by `00-overview-and-contracts.md`'s
*Amendments* table**; the amendment is named where it changes what "yes" means. A "no"
would be reported, not fixed, in task 11 — there are none. Criteria 19–21 are host
criteria and belong to task 12.

Test paths shorten `ops/factory-mcp/` to `fm/` and `ops/scheduler/tests/` to `st/`.

## Offline criteria (1–18)

**1. `GET /api/history/{run_id}` — yes.**
The route and its three cases are `st/test_history_api.py`:
`test_a_run_with_a_summary`, `test_a_run_without_a_summary` (`summary: null`),
`test_an_unknown_run_is_a_404_with_the_c2_sentence`; plus
`test_a_malformed_run_id_is_a_400`, `test_a_run_id_with_a_trailing_newline_is_a_400_not_a_404`
and `test_an_unparseable_json_column_is_published_as_unparsed`. The scheduler suite
(1191 passed, 1 skipped at task 01) is run by hand — `make check` does not run it.

**2. `/api/history` filters, cursor, and `rank_tier` — yes, as amended (M2, O8, O12).**
Filters: `st/test_history_api.py` `test_since_keeps_runs_finished_at_or_after`,
`test_until_keeps_runs_finished_before_it`, `test_repo_matches_exactly`,
`test_workflow_matches_the_runs_arm`, `test_kind_matches_the_run_outcome`,
`test_issue_matches_the_issue_number` (C1/O12 added `issue` beyond the criterion),
`test_pr_matches_the_pr_number`, `test_two_filters_combine_with_and`,
`test_a_bad_filter_value_is_a_400_naming_the_parameter`. Cursor:
`test_the_cursor_walks_a_table_in_pages_descending` / `..._ascending`,
`test_a_cursor_with_any_other_sort_is_a_400`. Tiers: `st/test_queue.py`
`test_rank_tier_names_each_rule`, `test_the_tier_names_are_the_contracts_four_in_dispatch_order`,
`test_rank_groups_the_items_by_their_tier_in_tier_order` — the four names are the
amended `override, priority_label, past_ceiling, repo_priority`, not the issue's
`priority`/`starved`/`waiting`.

**3. The crate and its cargo gate — yes.**
`ops/factory-mcp/` is a Rust crate (edition 2024, `rmcp = "=3.5.0"`, locked and built
`--locked`). `ops/check.sh` step 7 runs `cargo test` in both crates when `ops/fabro-io/`,
`_io/schemas/` or `ops/factory-mcp/` differ from `origin/main` (`CHECK_CARGO` rule);
`CHECK_CARGO=always make check` is green on the task-11 tree (178 factory-mcp
tests — 177 at the builder's commit, plus criterion 16's `get_queue` transport test,
added by the review).

**4. Bearer auth — yes.**
`fm/tests/http.rs` `a_request_without_a_token_is_401_with_www_authenticate_and_an_empty_body`
drives both the missing-token and wrong-token cases; `fm/src/config.rs`
`an_empty_secret_fails` and `each_missing_secret_is_named_never_valued` pin the startup
failure and the naming (the binary maps it to exit 2 in `fm/src/main.rs`);
`fm/tests/http.rs` `no_log_line_contains_a_token` exercises real calls
and a wrong-token 401 and greps every captured log line for all four secrets.

**5. `/health` — yes.**
`fm/tests/http.rs` `health_needs_no_token_and_answers_exactly_status_and_version`
asserts no token, 200, and exactly the two keys `status` and `version`.

**6. `get_factory_map` and the catalogue gate — yes.**
Sections under 8 KB and the full-term entry: `fm/src/tools/get_factory_map.rs`
`every_section_fits_the_cap_whole`, `every_term_in_full_fits_the_cap` (largest section
3751 B, largest term 834 B at task 04), plus `term_lookup_is_case_insensitive` and
`an_unknown_term_is_not_found`. The gate: `ops/check.sh` step 3 runs
`python3.11 ops/factory-mcp/catalogue.py check` (drift), and
`ops/tests/test_factory_mcp_catalogue.py` covers the package-directory-with-no-row
failure and the regenerate-in-memory equality (9 tests).

**7. Twelve tools, typed errors, `bad_argument` reaches no URL — yes, as amended (M1, M3).**
The names are the amended set (`get_pools`, not `get_boxes`; `list_runs`'s input is
`outcome`): `fm/tests/http.rs` `tools_list_is_exactly_the_twelve_names` and
`one_bad_argument_per_input_rule` (one failing input per C6 rule, each `is_error` with
`bad_argument`, against real upstream clients pointed at a dead port, so a reached
upstream could only have produced `upstream_unavailable`). Per-tool tests pin the
no-URL half: `...reaches_no_upstream` in `cancel_run`, `get_scorecard` and
`set_pool_drain`, empty call-log assertions in `list_runs` and `get_precheck`, and
`unreachable!` stubs for every route a tool never calls.

**8. The 8 KB cap — yes.**
`fm/src/result.rs`: `a_result_at_8191_and_8192_bytes_is_untouched`,
`a_result_at_8193_bytes_is_cut`, `a_list_is_cut_at_the_last_whole_item_that_fits`,
`the_next_arguments_come_from_the_shown_count`, `the_cap_wins_when_the_drop_order_runs_out`,
`an_error_result_is_is_error_with_the_c9_shape`. `list_runs`'s 50-row cap:
`fm/src/tools/list_runs.rs` `limit_51_is_bad_argument`,
`the_row_cap_cut_is_truncated_with_a_cursor_too`.

**9. `get_run`'s four sources and never-zero — yes, as amended (M8).**
`fm/src/tools/get_run.rs`: `a_summarized_run_renders_the_whole_detail`,
`an_unsummarized_run_says_so` (`"note": "not summarized yet"`),
`a_live_run_answers_from_fabro` (source named; per M8 the live result carries the
last-event age, not the last-edge age), `a_finished_run_with_no_lease_answers_from_fabro`,
`a_run_in_neither_source_is_not_found_with_the_coverage_sentence`. Never-zero:
the `nullable` deserializer makes a missing key a shape error —
`a_history_row_missing_run_id_is_upstream_unavailable_naming_it`.

**10. `get_run_routing` — yes.**
`fm/src/tools/get_run_routing.rs`: `a_two_page_stream_keeps_only_the_edges` (every
`edge.selected` with its reason; `why` = `condition` when present, else `reason`, per
the recorded shape), `the_limit_cuts_the_head`,
`a_run_fabro_does_not_have_falls_back_to_the_summary_path` (the last-8-edges note),
`an_edge_without_reason_is_upstream_unavailable_never_a_null_why`.

**11. `get_queue` and the pools tool — yes, as amended (M1, O5).**
`fm/src/tools/get_queue.rs` `the_four_tiers_pass_through_in_order` (tier passed
through, never derived; `a_missing_rank_tier_is_upstream_unavailable_naming_it` covers
the pre-task-12 live scheduler). `fm/src/tools/get_pools.rs`
`two_pools_on_one_host_group_together`, `a_null_host_groups_under_null`,
`box_health_keeps_the_c10_keys`, `hours_defaults_to_24_and_the_range_is_inclusive`.

**12. `list_issues` flags and counts — yes, as amended (M4, O10).**
`fm/src/tools/list_issues.rs` `each_flag_is_read_from_the_recorded_items`
(`split_parent`, `held` = `child`/`remainder`/null, the `precheck-*` label) and
`held_count_comes_from_the_two_searches` — the amended `held_count: {child, remainder}`
from two `search/issues` `total_count`s, counting the repository's open issues, not the
page.

**13. The read-only switch — yes.**
`fm/src/tools/cancel_run.rs` and `set_pool_drain.rs`
`read_only_stops_the_call_before_any_request`, plus the router-level
`fm/tests/http.rs` `the_read_only_switch_stops_the_writes_before_any_upstream` (a
`call()` dropping `config.read_only` goes red).

**14. `cancel_run`'s path — yes, as amended (M7).**
`fm/src/tools/cancel_run.rs`: `a_run_in_no_lease_is_not_found_with_no_post` (the pool is
resolved from `/api/pools` first, so "no lease" never POSTs),
`a_matching_cancel_succeeds`, `a_200_with_a_different_id_is_a_conflict_naming_it`,
`both_409s_are_conflicts_quoting_the_detail` (M7: every 409 is `conflict`),
`a_404_is_bad_argument`, `a_502_and_a_503_are_upstream_unavailable`. Never fabro's
cancel: `fm/tests/no_fabro_cancel.rs` greps `src/` for a fabro cancel call.

**15. No sandbox reads — yes.**
`fm/tests/no_sandbox_reads.rs` greps `src/` for the endpoint string. `skills/factory-ops/SKILL.md`
names no sandbox endpoint (its Boundary section says only "Never read a sandbox file",
pointing at `docs/agents/invariants-host.md`).

**16. Degradation and the shape rule — yes.**
`fm/src/tools/get_run.rs`
`a_down_scheduler_still_answers_from_fabro_with_the_degradation_marker`;
`get_queue` with the scheduler down is `upstream_unavailable`
(`a_non_200_is_upstream_unavailable_with_the_detail`, and
`a_transport_failure_is_upstream_unavailable_naming_the_route`, added by this task's
review — the claim stood here without the test). Missing fields name route and field:
every tool's missing-field test (`...names_it`, `...names_the_field` or
`...names_route_and_field` in `get_queue`, `get_pools`, `get_run`, `get_run_routing`,
`get_scorecard`, `get_scheduler`, `list_issues`, `list_runs`, `cancel_run`,
`set_pool_drain`).

**17. The skill — yes.**
`skills/factory-ops/SKILL.md` carries Setup, Review a result, Troubleshoot, Plan work
and Raw data (plus Writes and Boundary); the raw recipes go through ssh, `gh` and
`ops/fabro-export-runs.sh`; Setup creates `~/.fabro-deploy/factory-mcp.token` and the
"when every tool call fails at once" paragraph is the token fix. The nine
`### ` raw-recipe headings match the nine `see` constants in `src/tools/` exactly,
enforced by `fm/tests/recipe_names.rs`.

**18. The documents — yes (this task).**
`AGENTS.md`: the `ops/factory-mcp/` and `skills/factory-ops/` layout rows, the
invariants-list entry, the Validating and Deploying updates, and O13's three-line
opening of *The server*. `ops/README.md`: the *Contents* rows (`factory-mcp/`,
`factory-mcp/smoke.py`), the *Secrets* entries, and *The factory MCP server* section.
`docs/README.md`: the index row (**Built, not deployed**).
`docs/agents/deploying.md`: the `deploy-mcp` step and its manual commands.
`docs/agents/invariants-mcp.md`: exists. `CONTEXT.md`: the corrected **Run history**
entry and the **Factory MCP** entry (written in the planning session, M11 — verified
present, untouched here). `docs/adr/0035-factory-mcp-server.md`: exists (`proposed`;
task 12 marks it accepted, O7).

## Host criteria (19–21)

**19. Compose, `deploy-mcp`, `verify-host` — task 12.** Built in task 03
(`ops/docker-compose.yaml`'s `factory-mcp` service, `ops/deploy-host.sh` `step_mcp`,
the three `step_verify` checks) but proven only on the host.

**20. `docker compose ps` healthy — task 12.** The healthcheck
(`["CMD", "factory-mcp", "healthcheck"]`) is built and unit-tested
(`fm/tests/http.rs` `the_healthcheck_subcommand_exits_zero_only_on_a_live_server`);
the live `healthy` state is the deploy's.

**21. `make check-host` with `/health` and one authenticated call — task 12.**
The smoke step exists (`ops/check-host.sh`, `ops/factory-mcp/smoke.py`) and currently
FAILs by design on the missing `~/.fabro-deploy/factory-mcp.token`; it goes green with
the deploy and the token file.

## Task 12's review (2026-11-29)

The review changed what some criteria above now point at. They are not re-judged here.

- **No GitHub (M12, ADR 0035 D7).** The operator removed `list_issues` and `get_precheck`'s per-issue
  form, with `GITHUB_TOKEN` and `upstream/github.rs`: the server talks to fabro and the scheduler
  alone. **Criterion 12 is withdrawn**. Criterion 7 is now eleven tools
  (`tools_list_is_exactly_the_eleven_names`). Criterion 4 now covers two secrets.
- **Live-only faults fixed**:
  - ureq's 10 MB body default against 7.9 MB fabro event pages
  - unknown arguments that were silently ignored
  - the scorecard's timestamp `from`/`to`, which the scheduler widened to its default window
  - the routing byte cut, which dropped the newest edges
  - an unparsed `summary.path`, which failed `get_run`
  - the raw tool name in the log line

  Each has a test. `docs/agents/invariants-mcp.md` carries the rules.
- **`no_log_line_contains_a_token` reached the live host.** Its child server ran with the default
  upstream URLs (the LAN addresses, M10), so it passed only while the live `/api/queue` lacked
  `rank_tier`. After Group A's deploy it failed, and the orphaned child hung `cargo test`. The
  child now gets dead loopback URLs and is killed on drop.
