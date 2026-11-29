//! `get_run_routing` (C10): which edges a run took and why, from fabro's event
//! pages, with the Run summary's `path` as the fallback for a run fabro no
//! longer has. Built in task 06.
//!
//! The recorded `edge.selected` properties (`tests/fixtures/fabro/events-page-*.json`,
//! fabro 0.362.0-nightly.0, 2026-11-28) are `{from_node, to_node, reason,
//! condition?, stage_status, is_jump}`: `reason` is the selection kind
//! (`"unconditional"` or `"condition"`) and `condition` the condition text
//! (`"outcome=succeeded"`). `why` is the `condition` when the event carries
//! one, else the `reason` — the reason the edge was selected (C10). Every
//! recorded event carries `reason`, so it is required like `from_node` and
//! `to_node` (C9's shape rule): an `edge.selected` without it is
//! `upstream_unavailable` naming the field, never a silent `"why": null`.

use rmcp::model::Tool;
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::tools::COVERAGE;
use crate::upstream::fabro::{self, Event, Fabro, FabroApi, EventPager, PageError};
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::{UpstreamError, field};

pub const NAME: &str = "get_run_routing";

/// The C8 `see` for a byte-cut edge list: no next call can continue it (the
/// page cursor is fabro's, not the caller's), so the skill's raw recipe takes
/// over (task 10 names the heading).
const SEE: &str = "the raw run events recipe";

/// C10's note on the fallback result, verbatim.
const PATH_TAIL_NOTE: &str = "the last 8 edges only (PATH_TAIL)";

const DEFAULT_LIMIT: i64 = 40;

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "run_id": {"type": "string", "description": "The run's 26-character id."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 200, "description": "Edges to return, newest last (default 40)."}
        },
        "required": ["run_id"],
        "additionalProperties": false
    }))
    .expect("static get_run_routing schema");
    Tool::new(
        NAME,
        "The edges one run selected, with the reason each was chosen: where a \
         wrong-route bug surfaces. For a finished run fabro no longer holds, the \
         last 8 edges from its Run summary.",
        schema,
    )
}

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let scheduler = Scheduler::new(&config.scheduler_url);
    let fabro = Fabro::new(&config.fabro_url, &config.fabro_token);
    let args = args.clone();
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&scheduler, &fabro, &args))
        .await
        .expect("the get_run_routing blocking task")
}

/// One selected edge, in C10's field order.
#[derive(Clone, Debug, Serialize)]
struct Edge {
    seq: u64,
    ts: Option<String>,
    from: String,
    to: String,
    why: String,
}

/// The tool against any [`SchedulerApi`] and [`FabroApi`], so the tests drive
/// it with stubs serving the fixture files.
fn run<S: SchedulerApi, F: FabroApi>(
    scheduler: &S,
    fabro: &F,
    args: &Map<String, Value>,
) -> Result<String, ToolError> {
    let run_id = inputs::run_id_arg(args)?;
    let limit = inputs::range_arg(args, "limit", 1, 200)?.unwrap_or(DEFAULT_LIMIT) as usize;
    let mut edges: Vec<Edge> = Vec::new();
    for event in EventPager::new(fabro, &run_id) {
        match event {
            // Fabro no longer has the run: the Run summary's path is what is
            // left (C10).
            Err(PageError::NotFound) => return run_summary_fallback(scheduler, &run_id, limit),
            Err(PageError::Upstream(error)) => return Err(error),
            Ok(event) if event.event == "edge.selected" => edges.push(edge_of(&event)?),
            Ok(_) => {}
        }
    }
    let total = edges.len();
    let shown = edges.split_off(total.saturating_sub(limit));
    // A byte cut keeps the newest edges: the end of the route is where a
    // wrong-route bug shows, so the oldest are the ones to lose.
    Ok(Capped::list_tail("edges", &shown, &[("total_edges", json!(total))], Some(total), SEE))
}

/// One `edge.selected` event as an [`Edge`]. `from_node`, `to_node` and
/// `reason` are required (C9's shape rule — every recorded event carries all
/// three); `condition` is optional and wins when present (see the module
/// docs), so `why` is never `null`.
fn edge_of(event: &Event) -> Result<Edge, ToolError> {
    let shape = |error: UpstreamError| error.tool_error();
    let properties = event
        .properties
        .as_ref()
        .ok_or_else(|| shape(UpstreamError::missing_field(fabro::ROUTE_EVENTS, "properties")))?;
    let from = str_field(properties, "from_node").map_err(shape)?;
    let to = str_field(properties, "to_node").map_err(shape)?;
    let reason = str_field(properties, "reason").map_err(shape)?;
    let condition = match properties.get("condition") {
        None | Some(Value::Null) => None,
        Some(value) => Some(
            value
                .as_str()
                .map(str::to_string)
                .ok_or_else(|| shape(UpstreamError::missing_field(fabro::ROUTE_EVENTS, "condition")))?,
        ),
    };
    Ok(Edge { seq: event.seq, ts: event.ts.clone(), from, to, why: condition.unwrap_or(reason) })
}

/// A required string field of an event's properties, as a C9 shape error
/// naming the route and the key.
fn str_field(properties: &Value, name: &str) -> Result<String, UpstreamError> {
    field(fabro::ROUTE_EVENTS, properties, name)?
        .as_str()
        .map(str::to_string)
        .ok_or_else(|| UpstreamError::missing_field(fabro::ROUTE_EVENTS, name))
}

/// C10's fallback: the last `limit` of the Run summary's `path` (the run's
/// last `PATH_TAIL` edges, F4). A run neither fabro nor the summary can
/// describe is `not_found` (C10).
fn run_summary_fallback<S: SchedulerApi>(
    scheduler: &S,
    run_id: &str,
    limit: usize,
) -> Result<String, ToolError> {
    let (status, body) = scheduler.history_run(run_id).map_err(|error| error.tool_error())?;
    match status {
        404 => Err(ToolError::not_found(format!(
            "run {run_id} is in neither fabro nor Run history; {COVERAGE}"
        ))),
        200 => {
            let detail =
                scheduler::parse_run_detail(&body).map_err(|error| error.tool_error())?;
            let path = match detail.summary.and_then(|summary| summary.path) {
                None => None,
                Some(value) => Some(path_edges(value)?),
            };
            let Some(path) = path.filter(|path| !path.is_empty()) else {
                return Err(ToolError::not_found(format!(
                    "fabro has no run {run_id} and its Run summary has no path yet; {COVERAGE}"
                )));
            };
            let total = path.len();
            let shown = &path[total.saturating_sub(limit)..];
            Ok(Capped::list(
                "edges",
                shown,
                &[("source", json!("run_summary")), ("note", json!(PATH_TAIL_NOTE))],
                Some(total),
                false,
                None,
                SEE,
            ))
        }
        status => Err(crate::upstream::unexpected_status(
            scheduler::ROUTE_HISTORY_RUN,
            status,
            &body,
        )),
    }
}

/// The summary's `path` as its `"from>to"` strings. Anything else (C2's
/// `{"unparsed": …}` for a column that failed to parse) is a C9 shape error
/// naming the field.
fn path_edges(value: Value) -> Result<Vec<String>, ToolError> {
    serde_json::from_value::<Vec<String>>(value).map_err(|_| {
        UpstreamError::missing_field(scheduler::ROUTE_HISTORY_RUN, "summary.path").tool_error()
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::{Code, RESULT_CAP};
    use crate::upstream::UpstreamErrorKind;

    const PAGE_ONE: &str = include_str!("../../tests/fixtures/fabro/events-page-one.json");
    const PAGE_TWO: &str = include_str!("../../tests/fixtures/fabro/events-page-two.json");
    const RUN_NOT_FOUND: &str = include_str!("../../tests/fixtures/fabro/run-not-found.json");
    const SUMMARIZED: &str =
        include_str!("../../tests/fixtures/scheduler/history-run-summarized.json");
    const RUN_ID: &str = "01M8H5S0Q5BWVJAX23Q24J4QTD";

    /// The fabro stub: page one for `since_seq=1`, page two with `has_more`
    /// off for `since_seq=30`; `gone` answers 404 instead.
    struct FabroStub {
        gone: bool,
        extra: Option<Value>,
    }

    impl FabroStub {
        fn live() -> Self {
            Self { gone: false, extra: None }
        }

        fn gone() -> Self {
            Self { gone: true, extra: None }
        }
    }

    impl FabroApi for FabroStub {
        fn run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never reads the run record")
        }

        fn stages(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never reads the stage list")
        }

        fn events(
            &self,
            _run_id: &str,
            since_seq: u64,
            _limit: u32,
        ) -> Result<(u16, String), UpstreamError> {
            if self.gone {
                return Ok((404, RUN_NOT_FOUND.to_string()));
            }
            match since_seq {
                1 => {
                    let mut page: Value = serde_json::from_str(PAGE_ONE).expect("fixture");
                    if let Some(extra) = &self.extra {
                        page["data"].as_array_mut().expect("data").push(extra.clone());
                    }
                    Ok((200, page.to_string()))
                }
                30 => {
                    let mut page: Value = serde_json::from_str(PAGE_TWO).expect("fixture");
                    page["meta"]["has_more"] = Value::Bool(false);
                    Ok((200, page.to_string()))
                }
                other => panic!("unexpected since_seq {other}"),
            }
        }
    }

    /// The scheduler stub: one canned answer for `/api/history/{run_id}`.
    struct SchedulerStub {
        status: u16,
        body: String,
    }

    impl SchedulerStub {
        fn summarized() -> Self {
            Self { status: 200, body: SUMMARIZED.to_string() }
        }

        fn no_row() -> Self {
            Self { status: 404, body: r#"{"detail":"no row"}"#.to_string() }
        }
    }

    impl SchedulerApi for SchedulerStub {
        fn history(&self, _query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/history")
        }

        fn history_run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            Ok((self.status, self.body.clone()))
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/queue")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/pools")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/box-health")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /health")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/background/calibration")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/scorecard")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never calls /api/scorecard/workflows")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_run_routing never POSTs")
        }
    }

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("object").clone()
    }

    fn call(
        scheduler: &SchedulerStub,
        fabro: &FabroStub,
        arguments: Value,
    ) -> Result<Value, ToolError> {
        let out = run(scheduler, fabro, &args(arguments)).inspect_err(|error| {
            assert!(error.message.len() < 1000, "a sentence: {}", error.message);
        })?;
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        Ok(serde_json::from_str(&out).expect("valid JSON"))
    }

    #[test]
    fn a_two_page_stream_keeps_only_the_edges() {
        // A non-edge event mixed into page one must not become an edge.
        let fabro = FabroStub {
            gone: false,
            extra: Some(json!({"seq": 25, "ts": "2026-11-28T13:34:00.000000001Z",
                               "event": "stage.started", "properties": {"stage": "plan"}})),
        };
        let value = call(
            &SchedulerStub::no_row(),
            &fabro,
            json!({"run_id": RUN_ID}),
        )
        .expect("a result");
        let edges = value["edges"].as_array().expect("edges");
        assert_eq!(edges.len(), 6);
        assert_eq!(value["total_edges"], json!(6));
        assert_eq!(
            edges.iter().map(|edge| edge["seq"].as_u64().expect("seq")).collect::<Vec<_>>(),
            [16, 22, 29, 236, 243, 250]
        );
        assert_eq!(edges[0]["from"], json!("start"));
        assert_eq!(edges[0]["to"], json!("claim"));
        assert_eq!(edges[0]["why"], json!("unconditional"), "no condition: the reason");
        assert_eq!(edges[1]["why"], json!("outcome=succeeded"), "the condition when present");
        assert_eq!(
            edges[1]["ts"],
            json!("2026-11-28T13:33:45.631224486Z"),
            "the recorded ts passes through"
        );
        assert!(value.get("truncated").is_none(), "everything fits");
    }

    #[test]
    fn why_is_the_condition_when_the_event_carries_one() {
        let value = call(&SchedulerStub::no_row(), &FabroStub::live(), json!({"run_id": RUN_ID}))
            .expect("a result");
        let edges = value["edges"].as_array().expect("edges");
        assert_eq!(edges[2]["why"], json!("outcome=succeeded"));
        assert_eq!(
            edges[5]["why"],
            json!("outcome=succeeded && context.plan_review_go=true")
        );
    }

    #[test]
    fn the_limit_cuts_the_head() {
        let value = call(
            &SchedulerStub::no_row(),
            &FabroStub::live(),
            json!({"run_id": RUN_ID, "limit": 2}),
        )
        .expect("a result");
        let edges = value["edges"].as_array().expect("edges");
        assert_eq!(edges.len(), 2, "the last two");
        assert_eq!(edges[0]["seq"], json!(243));
        assert_eq!(edges[1]["seq"], json!(250));
        assert_eq!(value["total_edges"], json!(6), "the total is the whole stream's");
    }

    #[test]
    fn a_run_fabro_does_not_have_falls_back_to_the_summary_path() {
        let value = call(&SchedulerStub::summarized(), &FabroStub::gone(), json!({"run_id": RUN_ID}))
            .expect("a result");
        assert_eq!(value["source"], json!("run_summary"));
        assert_eq!(value["edges"], json!(["claim>prep", "prep>decompose"]));
        assert_eq!(value["note"], json!("the last 8 edges only (PATH_TAIL)"));
        assert!(value.get("total_edges").is_none(), "the fallback's shape is C10's");
    }

    #[test]
    fn a_run_neither_source_has_is_not_found() {
        let error = call(&SchedulerStub::no_row(), &FabroStub::gone(), json!({"run_id": RUN_ID}))
            .expect_err("no run anywhere");
        assert_eq!(error.code, Code::NotFound);
        assert!(error.message.contains(RUN_ID), "{}", error.message);
        assert!(
            error.message.contains("Run history holds released Coder leases only"),
            "{}",
            error.message
        );
    }

    #[test]
    fn a_summary_without_a_path_is_not_found() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["summary"]["path"] = Value::Null;
        let scheduler =
            SchedulerStub { status: 200, body: serde_json::to_string(&detail).expect("body") };
        let error = call(&scheduler, &FabroStub::gone(), json!({"run_id": RUN_ID}))
            .expect_err("no path");
        assert_eq!(error.code, Code::NotFound);
        assert!(error.message.contains("no path"), "{}", error.message);
    }

    #[test]
    fn an_unparsed_path_is_upstream_unavailable_naming_it() {
        let mut detail: Value = serde_json::from_str(SUMMARIZED).expect("fixture");
        detail["summary"]["path"] = json!({"unparsed": "claim>prep,"});
        let scheduler =
            SchedulerStub { status: 200, body: serde_json::to_string(&detail).expect("body") };
        let error = call(&scheduler, &FabroStub::gone(), json!({"run_id": RUN_ID}))
            .expect_err("an unparsed path");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("summary.path"), "{}", error.message);
    }

    /// A stub serving one doctored page one and nothing else.
    struct OnePage(Value);
    impl FabroApi for OnePage {
        fn run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!()
        }
        fn stages(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!()
        }
        fn events(&self, _: &str, since_seq: u64, _: u32) -> Result<(u16, String), UpstreamError> {
            match since_seq {
                1 => Ok((200, self.0.to_string())),
                _ => panic!("no second page"),
            }
        }
    }

    #[test]
    fn an_edge_without_from_node_is_upstream_unavailable_naming_it() {
        let mut page: Value = serde_json::from_str(PAGE_ONE).expect("fixture");
        page["data"][0]["properties"]
            .as_object_mut()
            .expect("properties")
            .remove("from_node");
        let error = run(
            &SchedulerStub::no_row(),
            &OnePage(page),
            &args(json!({"run_id": RUN_ID})),
        )
        .expect_err("from_node is required");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("from_node"), "{}", error.message);
        assert!(error.message.contains("GET /runs/{id}/events"), "{}", error.message);
    }

    #[test]
    fn an_edge_without_reason_is_upstream_unavailable_never_a_null_why() {
        // Every recorded edge.selected carries `reason` (the module docs), so
        // losing it is the C9 shape change, not a `"why": null`.
        let mut page: Value = serde_json::from_str(PAGE_ONE).expect("fixture");
        page["data"][0]["properties"]
            .as_object_mut()
            .expect("properties")
            .remove("reason");
        let error = run(
            &SchedulerStub::no_row(),
            &OnePage(page),
            &args(json!({"run_id": RUN_ID})),
        )
        .expect_err("reason is required");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("reason"), "{}", error.message);
        assert!(error.message.contains("GET /runs/{id}/events"), "{}", error.message);
    }

    #[test]
    fn a_transport_failure_is_upstream_unavailable_never_the_fallback() {
        struct Down;
        impl FabroApi for Down {
            fn run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn stages(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn events(&self, _: &str, _: u64, _: u32) -> Result<(u16, String), UpstreamError> {
                Err(UpstreamError {
                    route: fabro::ROUTE_EVENTS.to_string(),
                    kind: UpstreamErrorKind::Transport("connection failed".to_string()),
                })
            }
        }
        let error = run(
            &SchedulerStub::summarized(),
            &Down,
            &args(json!({"run_id": RUN_ID})),
        )
        .expect_err("fabro is down");
        assert_eq!(error.code, Code::UpstreamUnavailable);
        assert!(error.message.contains("GET /runs/{id}/events"), "{}", error.message);
    }
}
