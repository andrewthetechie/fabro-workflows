//! `get_scorecard` (C10): the scheduler's weekly scorecard — merges, held
//! reasons, rework, failovers, minutes and hosted-against-local tokens and
//! cost — or its per-workflow split. The tool keeps the scorecard's own key
//! names ([`KEPT_SCORECARD`], the exact list C10's categories name) and drops
//! the nested per-run list (`refute.ruled_merge_runs`), as the tool
//! description says. `by_workflow` answers the workflows route's members with
//! each workflow's card summarized to [`KEPT_WORKFLOW_CARD`]: the full card
//! per workflow does not fit the 8192-byte cap next to the strata and trial
//! blocks (the recorded week is 12 kB), and the byte cap wins (C8).

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::{UpstreamError, field, unexpected_status};

pub const NAME: &str = "get_scorecard";

/// The C8 `see` for a result the cap cut: the skill's recipe for reading the
/// routes directly (task 10 names the heading).
const SEE: &str = "the raw scorecard recipe";

/// The exact keys kept from `/api/scorecard` (C10, task 07 step 5), in result
/// order: the window and its coverage, then merges, merge rate, held by
/// reason, rework (the Refute line, its per-run `ruled_merge_runs` dropped),
/// failovers, minutes, and the hosted-against-local tokens and cost.
pub const KEPT_SCORECARD: [&str; 30] = [
    "start",
    "end",
    "runs",
    "runs_summarized",
    "prs",
    "merged_workflow",
    "merged_operator",
    "open",
    "closed",
    "unknown",
    "architecture_prs",
    "architecture_merged_workflow",
    "other_prs",
    "other_merged_workflow",
    "merge_rate",
    "architecture_merge_rate",
    "other_merge_rate",
    "held",
    "refute",
    "failovers",
    "box_hours",
    "box_hours_per_merge",
    "time_to_merge_hours",
    "lease_hours",
    "lease_share",
    "lease_hours_summarized",
    "hosted_tokens",
    "hosted_cost_usd",
    "models",
    "models_runs",
];

/// The keys of each per-workflow card `by_workflow` keeps (see the module
/// docs): the headline merges, merge rate, held, minutes and hosted cost.
pub const KEPT_WORKFLOW_CARD: [&str; 9] = [
    "runs",
    "prs",
    "merged_workflow",
    "merge_rate",
    "box_hours",
    "box_hours_per_merge",
    "held",
    "hosted_tokens",
    "hosted_cost_usd",
];

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "from": {"type": "string", "description": "First day, YYYY-MM-DD."},
            "to": {"type": "string", "description": "Last day, YYYY-MM-DD."},
            "repo": {"type": "string", "description": "One repository, owner/name. Not with by_workflow."},
            "by_workflow": {"type": "boolean", "description": "Split by workflow instead (takes no repo)."}
        },
        "additionalProperties": false
    }))
    .expect("static get_scorecard schema");
    Tool::new(
        NAME,
        "The factory scorecard for a window: merge rate, held-by-reason, rework, \
         provider failovers, minutes and hosted-against-local tokens and cost, \
         under the scorecard's own key names. Per-run lists \
         (refute.ruled_merge_runs) are dropped. by_workflow splits the window by \
         workflow, each workflow's card summarized to its headline numbers.",
        schema,
    )
}

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let parsed = parse_args(args)?;
    let api = Scheduler::new(&config.scheduler_url);
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api, &parsed))
        .await
        .expect("the get_scorecard blocking task")
}

/// The validated arguments (C6: checked before any URL is built).
#[derive(Debug)]
struct ScorecardArgs {
    query: Vec<(&'static str, String)>,
    by_workflow: bool,
}

fn parse_args(args: &Map<String, Value>) -> Result<ScorecardArgs, ToolError> {
    let from = inputs::day_arg(args, "from")?;
    let to = inputs::day_arg(args, "to")?;
    let repo = inputs::repo_arg(args, "repo")?;
    let by_workflow = inputs::bool_arg(args, "by_workflow")?.unwrap_or(false);
    if by_workflow && repo.is_some() {
        return Err(inputs::bad("by_workflow", "takes no repo (the workflows route has none)"));
    }
    // Dates pass through after the C6 check, in the route's own names.
    let mut query = Vec::new();
    if let Some(from) = from {
        query.push(("from", from));
    }
    if let Some(to) = to {
        query.push(("to", to));
    }
    if let Some(repo) = repo {
        query.push(("repo", repo));
    }
    Ok(ScorecardArgs { query, by_workflow })
}

/// The tool's whole behaviour against any [`SchedulerApi`], so the tests drive
/// it with a stub serving the fixture files.
fn run<S: SchedulerApi>(api: &S, args: &ScorecardArgs) -> Result<String, ToolError> {
    if args.by_workflow {
        run_by_workflow(api, args)
    } else {
        run_card(api, args)
    }
}

/// The plain scorecard: the kept keys of the one card, cut to the cap in the
/// stated order (the bulkiest, least headline blocks first).
fn run_card<S: SchedulerApi>(api: &S, args: &ScorecardArgs) -> Result<String, ToolError> {
    let (status, body) =
        api.scorecard(&args.query).map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_SCORECARD, status, &body));
    }
    let card = scheduler::parse_scorecard(scheduler::ROUTE_SCORECARD, &body)
        .map_err(|error| error.tool_error())?;
    let fields = filter_card(scheduler::ROUTE_SCORECARD, &card, &KEPT_SCORECARD)
        .map_err(|error| error.tool_error())?;
    Ok(Capped::object(
        fields,
        &["models", "refute", "failovers", "lease_hours", "time_to_merge_hours"],
        SEE,
    ))
}

/// The per-workflow split: the route's members pass through, each workflow's
/// card summarized to [`KEPT_WORKFLOW_CARD`].
fn run_by_workflow<S: SchedulerApi>(api: &S, args: &ScorecardArgs) -> Result<String, ToolError> {
    let route = scheduler::ROUTE_SCORECARD_WORKFLOWS;
    let (status, body) =
        api.scorecard_workflows(&args.query).map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(route, status, &body));
    }
    let document = scheduler::parse_scorecard(route, &body).map_err(|error| error.tool_error())?;
    let workflows = field(route, &document, "workflows").map_err(|error| error.tool_error())?;
    let Some(cards) = workflows.as_object() else {
        return Err(UpstreamError::missing_field(route, "workflows").tool_error());
    };
    let workflows = cards
        .iter()
        .map(|(name, card)| {
            filter_card(route, card, &KEPT_WORKFLOW_CARD).map(|filtered| {
                (name.clone(), Value::Object(filtered.into_iter().collect()))
            })
        })
        .collect::<Result<Map<String, Value>, _>>()
        .map_err(|error| error.tool_error())?;
    let member = |name: &str| -> Result<(String, Value), ToolError> {
        Ok((
            name.to_string(),
            field(route, &document, name).map_err(|error| error.tool_error())?.clone(),
        ))
    };
    // The cap order keeps the same principle as `run_card`'s: the bulkiest,
    // least headline blocks first. The summarized cards are the headline of a
    // `by_workflow` call and small by construction; `strata` (one row per
    // repo x pool x workflow) is the bulk, so it goes first and the cards
    // stay to the end.
    Ok(Capped::object(
        vec![
            member("window")?,
            ("workflows".to_string(), Value::Object(workflows)),
            member("strata")?,
            member("ralph")?,
            member("arms")?,
            member("trial")?,
            member("task_reviews")?,
        ],
        &["strata", "task_reviews", "ralph", "workflows"],
        SEE,
    ))
}

/// The kept keys of one card, in the constant's order, each required (C9's
/// shape rule). The one nested per-run list, `refute.ruled_merge_runs`, is
/// dropped when `refute` is among the kept keys.
fn filter_card(
    route: &str,
    card: &Value,
    kept: &[&str],
) -> Result<Vec<(String, Value)>, UpstreamError> {
    let mut fields = Vec::with_capacity(kept.len());
    for key in kept {
        let value = field(route, card, key)?;
        let value = if *key == "refute" {
            let mut refute = value.clone();
            if let Some(object) = refute.as_object_mut() {
                object.remove("ruled_merge_runs");
            }
            refute
        } else {
            value.clone()
        };
        fields.push((key.to_string(), value));
    }
    Ok(fields)
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;

    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;
    use crate::upstream::scheduler::{
        ROUTE_BOX_HEALTH, ROUTE_CALIBRATION, ROUTE_HEALTH, ROUTE_HISTORY, ROUTE_HISTORY_RUN,
        ROUTE_POOLS, ROUTE_QUEUE,
    };

    const SCORECARD: &str = include_str!("../../tests/fixtures/scheduler/scorecard.json");
    const WORKFLOWS: &str =
        include_str!("../../tests/fixtures/scheduler/scorecard-workflows.json");

    /// The stub the tool is tested against: canned answers for the two
    /// scorecard routes, recording the query each was asked with.
    struct Stub {
        scorecard: (u16, String),
        workflows: (u16, String),
        query: RefCell<Vec<(String, String)>>,
    }

    impl Stub {
        fn ok() -> Self {
            Self {
                scorecard: (200, SCORECARD.to_string()),
                workflows: (200, WORKFLOWS.to_string()),
                query: RefCell::new(Vec::new()),
            }
        }
    }

    impl SchedulerApi for Stub {
        fn scorecard(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            *self.query.borrow_mut() =
                query.iter().map(|(k, v)| (k.to_string(), v.clone())).collect();
            Ok(self.scorecard.clone())
        }

        fn scorecard_workflows(
            &self,
            query: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            *self.query.borrow_mut() =
                query.iter().map(|(k, v)| (k.to_string(), v.clone())).collect();
            Ok(self.workflows.clone())
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_HISTORY_RUN}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_QUEUE}")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_POOLS}")
        }

        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never POSTs")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_BOX_HEALTH}")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_HEALTH}")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scorecard never calls {ROUTE_CALIBRATION}")
        }
    }

    fn parsed(args: Value) -> ScorecardArgs {
        parse_args(&args.as_object().expect("object").clone()).expect("valid arguments")
    }

    fn call_ok(stub: &Stub, args: Value) -> Value {
        let out = run(stub, &parsed(args)).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// C10 and task 07 step 5: every kept key is present in the fixture
    /// result, under the scorecard's own name, and the nested per-run list is
    /// dropped.
    #[test]
    fn every_kept_key_is_present_in_the_fixture_result() {
        let value = call_ok(&Stub::ok(), json!({}));
        let object = value.as_object().expect("an object");
        for key in KEPT_SCORECARD {
            assert!(object.contains_key(key), "kept key {key} is in the result");
        }
        assert_eq!(object.len(), KEPT_SCORECARD.len(), "nothing but the kept keys");
        assert!(value["refute"].is_object());
        assert!(
            value["refute"].get("ruled_merge_runs").is_none(),
            "the per-run list is dropped"
        );
        assert_eq!(value["refute"]["fix_turns"], json!(12), "the rework line stays");
        assert_eq!(value["runs"], json!(72));
        assert_eq!(value["held"]["refuter"], json!(6));
        assert_eq!(value["models"].as_array().expect("models").len(), 3);
        assert_eq!(value["models"][0]["local"], json!(true));
        assert!(value.get("truncated").is_none(), "the fixture card fits whole");
    }

    /// The window filters pass through after the C6 check, in the route's own
    /// names; `by_workflow` calls the workflows route.
    #[test]
    fn dates_and_repo_pass_through_after_the_c6_check() {
        let stub = Stub::ok();
        call_ok(&stub, json!({"from": "2026-11-01", "to": "2026-11-28", "repo": "owner/repo-a"}));
        let query = stub.query.borrow().clone();
        assert_eq!(
            query,
            vec![
                ("from".to_string(), "2026-11-01".to_string()),
                ("to".to_string(), "2026-11-28".to_string()),
                ("repo".to_string(), "owner/repo-a".to_string()),
            ]
        );
    }

    #[test]
    fn by_workflow_with_repo_is_bad_argument() {
        let args = json!({"by_workflow": true, "repo": "owner/repo-a"});
        let error = parse_args(&args.as_object().expect("object").clone())
            .expect_err("the workflows route takes no repo");
        assert_eq!(error.code.as_str(), "bad_argument");
        assert!(error.message.contains("by_workflow"), "{}", error.message);
    }

    #[test]
    fn a_bad_date_is_bad_argument_and_reaches_no_upstream() {
        for args in [
            json!({"from": "last Tuesday"}),
            json!({"to": "2026-13-01"}),
            // The route ignores a timestamp and widens to its default window.
            json!({"from": "2026-11-01T00:00:00Z"}),
        ] {
            let error = parse_args(&args.as_object().expect("object").clone())
                .expect_err("a bad date");
            assert_eq!(error.code.as_str(), "bad_argument");
        }
    }

    /// The workflows route: every member passes through, each card summarized
    /// to the kept card keys, each of those present in the fixture's cards.
    #[test]
    fn by_workflow_renders_summarized_cards() {
        let stub = Stub::ok();
        let value = call_ok(&stub, json!({"by_workflow": true, "from": "2026-11-01"}));
        let query = stub.query.borrow().clone();
        assert_eq!(query, vec![("from".to_string(), "2026-11-01".to_string())]);
        for member in ["window", "workflows", "strata", "ralph", "arms", "trial", "task_reviews"] {
            assert!(value.get(member).is_some(), "{member} is in the result");
        }
        let workflows = value["workflows"].as_object().expect("workflows");
        assert_eq!(workflows.len(), 3, "backlog, ralph and ralph-v2");
        for (name, card) in workflows {
            let object = card.as_object().expect("a card");
            for key in KEPT_WORKFLOW_CARD {
                assert!(object.contains_key(key), "{name}: kept card key {key}");
            }
            assert_eq!(object.len(), KEPT_WORKFLOW_CARD.len(), "{name}: nothing but the card keys");
        }
        assert_eq!(workflows["ralph"]["runs"], json!(65));
        assert_eq!(workflows["ralph"]["merge_rate"], json!(0.7222222222222222));
        assert_eq!(value["arms"].as_array().expect("arms").len(), 2);
        assert_eq!(value["trial"]["merge_verdict"], json!("unclear"));
        assert_eq!(value["task_reviews"]["reviews"], json!(11));
        assert_eq!(value["strata"].as_array().expect("strata").len(), 3);
        assert!(value.get("truncated").is_none(), "the fixture fits whole");
    }

    #[test]
    fn a_card_missing_a_kept_key_is_upstream_unavailable_naming_it() {
        let mut card: Value = serde_json::from_str(SCORECARD).expect("fixture");
        card.as_object_mut().expect("object").remove("merge_rate");
        let stub = Stub { scorecard: (200, card.to_string()), ..Stub::ok() };
        let error = run(&stub, &parsed(json!({}))).expect_err("merge_rate is kept");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("merge_rate"), "{}", error.message);
        assert!(error.message.contains("GET /api/scorecard"), "{}", error.message);
    }

    #[test]
    fn a_workflows_document_missing_a_member_names_it() {
        let mut document: Value = serde_json::from_str(WORKFLOWS).expect("fixture");
        document.as_object_mut().expect("object").remove("trial");
        let stub = Stub { workflows: (200, document.to_string()), ..Stub::ok() };
        let error =
            run(&stub, &parsed(json!({"by_workflow": true}))).expect_err("trial is read");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("trial"), "{}", error.message);
        assert!(error.message.contains("GET /api/scorecard/workflows"), "{}", error.message);
    }

    /// The byte cap: a card that does not fit drops its bulkiest blocks first
    /// and says so (C8).
    #[test]
    fn an_oversized_card_drops_the_bulkiest_blocks_first() {
        let mut card: Value = serde_json::from_str(SCORECARD).expect("fixture");
        let models = card.get_mut("models").and_then(Value::as_array_mut).expect("models");
        for model in models.iter_mut() {
            model.as_object_mut().expect("model").insert(
                "pad".to_string(),
                json!("x".repeat(3000)),
            );
        }
        let stub = Stub { scorecard: (200, card.to_string()), ..Stub::ok() };
        let out = run(&stub, &parsed(json!({}))).expect("a cut card is a result");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["truncated"]["omitted"], json!(["models"]));
        assert_eq!(value["truncated"]["see"], json!(SEE));
        assert_eq!(value["runs"], json!(72), "the headline keys stay");
    }

    /// The byte cap on a `by_workflow` answer: the bulk (`strata`, one row
    /// per repo x pool x workflow) drops first, and the summarized cards —
    /// the headline of the call — stay.
    #[test]
    fn an_oversized_by_workflow_answer_drops_strata_before_the_cards() {
        let mut document: Value = serde_json::from_str(WORKFLOWS).expect("fixture");
        let strata = document.get_mut("strata").and_then(Value::as_array_mut).expect("strata");
        let row = strata[0].clone();
        for _ in 0..40 {
            let mut padded = row.clone();
            padded
                .as_object_mut()
                .expect("row")
                .insert("pad".to_string(), json!("x".repeat(200)));
            strata.push(padded);
        }
        let stub = Stub { workflows: (200, document.to_string()), ..Stub::ok() };
        let out = run(&stub, &parsed(json!({"by_workflow": true})))
            .expect("a cut answer is a result");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["truncated"]["omitted"], json!(["strata"]));
        assert_eq!(value["truncated"]["see"], json!(SEE));
        let workflows = value["workflows"].as_object().expect("the cards stay");
        assert_eq!(workflows.len(), 3, "backlog, ralph and ralph-v2");
        assert_eq!(workflows["ralph"]["runs"], json!(65));
        assert!(value.get("strata").is_none(), "the bulk went first");
    }

    #[test]
    fn a_non_200_is_upstream_unavailable_with_the_detail() {
        let stub = Stub {
            scorecard: (400, r#"{"detail":"from must be a date"}"#.to_string()),
            ..Stub::ok()
        };
        let error = run(&stub, &parsed(json!({"from": "2026-11-01"}))).expect_err("400");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("400"), "{}", error.message);
        assert!(error.message.contains("from must be a date"), "{}", error.message);
    }
}
