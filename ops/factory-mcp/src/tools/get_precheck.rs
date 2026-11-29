//! `get_precheck` (C10): the calibration view of the issue precheck — how past
//! verdicts matched the runs' outcomes, from the scheduler's
//! `/api/background/calibration`.
//!
//! One issue's own verdict is not here. It lives only in the issue's
//! `fabro:precheck` marker comment on GitHub, and the server talks to the
//! factory alone (fabro and the scheduler, task 12's review): the skill's
//! raw precheck recipe reads the comment with `gh`.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::result::{Capped, ToolError};
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::{UpstreamError, field, parse_json, unexpected_status};

pub const NAME: &str = "get_precheck";

/// The C8 `see` for a result the cap cut: the skill's raw recipe for reading
/// the calibration route directly — no next call can continue it.
const SEE: &str = "the raw precheck recipe";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }))
    .expect("static get_precheck schema");
    Tool::new(
        NAME,
        "The issue precheck's calibration view: how past verdicts matched the runs' \
         outcomes (the matrix, the counts, per-verdict statistics and the newest rows). \
         One issue's own verdict is its fabro:precheck comment on GitHub; read it with \
         gh (the factory-ops skill's raw precheck recipe).",
        schema,
    )
}

pub async fn call(config: &Config, _args: &Map<String, Value>) -> Result<String, ToolError> {
    let api = Scheduler::new(&config.scheduler_url);
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run_calibration(&api))
        .await
        .expect("the get_precheck blocking task")
}

/// The calibration form (C10): the matrix, the counts, the per-verdict
/// statistics and the rows of `/api/background/calibration`, newest first as
/// the route publishes them, cut by the cap. `matrix`, `counts` and
/// `ready_unproductive` come from the scheduler module's typed parse;
/// `verdicts` and `rows` are read loose from the same body (task 07's note).
fn run_calibration<S: SchedulerApi>(api: &S) -> Result<String, ToolError> {
    let (status, body) = api.calibration().map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_CALIBRATION, status, &body));
    }
    let calibration =
        scheduler::parse_calibration(&body).map_err(|error| error.tool_error())?;
    let loose = parse_json(scheduler::ROUTE_CALIBRATION, &body).map_err(|error| error.tool_error())?;
    let verdicts = field(scheduler::ROUTE_CALIBRATION, &loose, "verdicts")
        .map_err(|error| error.tool_error())?
        .clone();
    let rows = field(scheduler::ROUTE_CALIBRATION, &loose, "rows")
        .map_err(|error| error.tool_error())?
        .as_array()
        .ok_or_else(|| UpstreamError::missing_field(scheduler::ROUTE_CALIBRATION, "rows"))
        .map_err(|error| error.tool_error())?
        .clone();
    Ok(Capped::list(
        "rows",
        &rows,
        &[
            ("matrix", calibration.matrix),
            ("counts", calibration.counts),
            ("verdicts", verdicts),
            ("ready_unproductive", json!(calibration.ready_unproductive)),
        ],
        Some(rows.len()),
        false,
        None,
        SEE,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::scheduler::{
        ROUTE_BOX_HEALTH, ROUTE_HEALTH, ROUTE_HISTORY, ROUTE_HISTORY_RUN, ROUTE_POOLS,
        ROUTE_QUEUE, ROUTE_SCORECARD, ROUTE_SCORECARD_WORKFLOWS,
    };

    const CALIBRATION: &str = include_str!("../../tests/fixtures/scheduler/calibration.json");

    /// The scheduler stub for the calibration form.
    struct CalibrationStub {
        answer: (u16, String),
    }

    impl SchedulerApi for CalibrationStub {
        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            Ok(self.answer.clone())
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_HISTORY_RUN}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_QUEUE}")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_POOLS}")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_BOX_HEALTH}")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_HEALTH}")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_SCORECARD}")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never calls {ROUTE_SCORECARD_WORKFLOWS}")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never POSTs")
        }
    }

    /// The calibration form (C10): the five members, rows newest first as
    /// the route publishes them.
    #[test]
    fn the_calibration_form_renders_the_recorded_shape() {
        let stub = CalibrationStub { answer: (200, CALIBRATION.to_string()) };
        let out = run_calibration(&stub).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert!(value["matrix"]["blocked"]["stuck"].is_i64());
        assert_eq!(value["counts"]["jobs"], json!(1097));
        assert_eq!(value["ready_unproductive"], json!(58));
        assert_eq!(value["verdicts"].as_array().expect("verdicts").len(), 3);
        let rows = value["rows"].as_array().expect("rows");
        assert_eq!(rows.len(), 3);
        assert_eq!(rows[0]["finished_at"], json!("2026-11-29T01:24:33.504606+00:00"));
        assert_eq!(rows[0]["run_id"], json!("01M8HGSWM88D9J9F10P01NYPEM"));
        assert!(value.get("truncated").is_none(), "the fixture fits whole");
    }

    /// C8: rows that do not fit are cut at the last whole row, with `see` —
    /// no next call can continue them.
    #[test]
    fn calibration_rows_are_cut_by_the_cap_with_see() {
        let mut body: Value = serde_json::from_str(CALIBRATION).expect("fixture");
        let row = body["rows"][0].clone();
        let rows: Vec<Value> = (0..200)
            .map(|n| {
                let mut row = row.clone();
                row["job_id"] = json!(n);
                row["terminal_node"] = json!("x".repeat(200));
                row
            })
            .collect();
        body["rows"] = json!(rows);
        let stub = CalibrationStub { answer: (200, body.to_string()) };
        let out = run_calibration(&stub).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let shown = value["truncated"]["shown"].as_u64().expect("shown");
        assert!(shown > 0 && shown < 200, "cut: {shown}");
        assert_eq!(value["rows"].as_array().expect("rows").len() as u64, shown);
        assert_eq!(value["truncated"]["total"], json!(200));
        assert_eq!(value["truncated"]["see"], json!(SEE));
    }

    #[test]
    fn a_calibration_failure_names_the_route() {
        let stub = CalibrationStub { answer: (500, r#"{"detail":"wedged"}"#.to_string()) };
        let error = run_calibration(&stub).expect_err("a 500");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("GET /api/background/calibration"), "{}", error.message);

        let mut body: Value = serde_json::from_str(CALIBRATION).expect("fixture");
        body.as_object_mut().expect("object").remove("rows");
        let stub = CalibrationStub { answer: (200, body.to_string()) };
        let error = run_calibration(&stub).expect_err("rows is read");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("rows"), "{}", error.message);
    }
}
