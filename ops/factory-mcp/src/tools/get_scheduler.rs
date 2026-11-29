//! `get_scheduler` (C10): the scheduler's own state — health, the disk gate,
//! the peak window, the background lane, pools, repos — plus the precheck
//! calibration matrix. The `/health` read is the tool: its failure is
//! `upstream_unavailable`. The calibration read degrades (C10): any failure
//! leaves the rest of the answer and sets `"calibration":
//! "upstream_unavailable"`. `disk` passes through as published — `null` when
//! no gate is configured, never a fabricated `{gated: false}` (C8).

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::result::{Capped, ToolError};
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::unexpected_status;

pub const NAME: &str = "get_scheduler";

/// The C8 `see` for a result the cap cut: the skill's recipe for reading the
/// routes directly (task 10 names the heading).
const SEE: &str = "the raw scheduler recipe";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }))
    .expect("static get_scheduler schema");
    Tool::new(
        NAME,
        "The scheduler's state: health, the disk gate, the peak-hours window, the \
         background lane's switch and jobs, the coder pools, the starvation \
         ceiling, the repos, and the precheck calibration matrix.",
        schema,
    )
}

pub async fn call(config: &Config, _args: &Map<String, Value>) -> Result<String, ToolError> {
    let api = Scheduler::new(&config.scheduler_url);
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api))
        .await
        .expect("the get_scheduler blocking task")
}

/// The tool's whole behaviour against any [`SchedulerApi`], so the tests drive
/// it with a stub serving the fixture files.
fn run<S: SchedulerApi>(api: &S) -> Result<String, ToolError> {
    let (status, body) = api.health().map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_HEALTH, status, &body));
    }
    let health = scheduler::parse_health(&body).map_err(|error| error.tool_error())?;

    // C10: a failed calibration read degrades to the string, never to a
    // failed tool — the health half still answers.
    let calibration = calibration(api);

    Ok(Capped::object(
        vec![
            ("status".to_string(), json!(health.status)),
            ("disk".to_string(), json!(health.disk)),
            ("peak_hours".to_string(), health.peak_hours.clone()),
            ("github".to_string(), json!({"configured": health.github.configured})),
            ("fabro".to_string(), json!({"configured": health.fabro.configured})),
            (
                "background".to_string(),
                json!({"switch": health.background.switch, "jobs": health.background.jobs}),
            ),
            ("coder_pools".to_string(), json!(health.coder_pools)),
            (
                "starvation_ceiling_seconds".to_string(),
                json!(health.starvation_ceiling_seconds),
            ),
            (
                "repos".to_string(),
                json!(
                    health
                        .repos
                        .iter()
                        .map(|repo| {
                            json!({"name": repo.name, "priority": repo.priority, "enabled": repo.enabled})
                        })
                        .collect::<Vec<_>>()
                ),
            ),
            ("calibration".to_string(), calibration),
        ],
        &["calibration", "repos", "peak_hours", "background"],
        SEE,
    ))
}

/// The calibration half (C10): `{matrix, counts, ready_unproductive}` from
/// `/api/background/calibration`, or the string `"upstream_unavailable"` when
/// the read fails for any reason — transport, status or shape.
fn calibration<S: SchedulerApi>(api: &S) -> Value {
    let Ok((200, body)) = api.calibration() else {
        return json!("upstream_unavailable");
    };
    let Ok(calibration) = scheduler::parse_calibration(&body) else {
        return json!("upstream_unavailable");
    };
    json!({
        "matrix": calibration.matrix,
        "counts": calibration.counts,
        "ready_unproductive": calibration.ready_unproductive,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;
    use crate::upstream::scheduler::{
        ROUTE_BOX_HEALTH, ROUTE_CALIBRATION, ROUTE_HISTORY, ROUTE_HISTORY_RUN, ROUTE_POOLS,
        ROUTE_QUEUE, ROUTE_SCORECARD, ROUTE_SCORECARD_WORKFLOWS,
    };

    const HEALTH: &str = include_str!("../../tests/fixtures/scheduler/health.json");
    const CALIBRATION: &str = include_str!("../../tests/fixtures/scheduler/calibration.json");

    /// The stub the tool is tested against: canned answers for `/health` and
    /// `/api/background/calibration`. No test reaches the network.
    struct Stub {
        health: (u16, String),
        calibration: Result<(u16, String), ()>,
    }

    impl Stub {
        fn ok() -> Self {
            Self {
                health: (200, HEALTH.to_string()),
                calibration: Ok((200, CALIBRATION.to_string())),
            }
        }
    }

    impl SchedulerApi for Stub {
        fn health(&self) -> Result<(u16, String), UpstreamError> {
            Ok(self.health.clone())
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            match &self.calibration {
                Ok(answer) => Ok(answer.clone()),
                Err(()) => Err(UpstreamError {
                    route: ROUTE_CALIBRATION.to_string(),
                    kind: crate::upstream::UpstreamErrorKind::Transport(
                        "connection failed".to_string(),
                    ),
                }),
            }
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_HISTORY_RUN}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_QUEUE}")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_POOLS}")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_BOX_HEALTH}")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_SCORECARD}")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never calls {ROUTE_SCORECARD_WORKFLOWS}")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_scheduler never POSTs")
        }
    }

    fn call_ok(stub: &Stub) -> Value {
        let out = run(stub).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// The fixture: every C10 field of the `/health` half, and the
    /// calibration matrix beside it.
    #[test]
    fn the_health_half_and_the_calibration_render() {
        let value = call_ok(&Stub::ok());
        assert_eq!(value["status"], json!("ok"));
        assert_eq!(value["disk"]["gated"], json!(false));
        assert_eq!(value["disk"]["free_gb"], json!(559.2));
        assert_eq!(value["peak_hours"]["in_block"], json!(false));
        assert_eq!(value["peak_hours"]["blocking"], json!(false));
        assert_eq!(value["github"], json!({"configured": true}));
        assert_eq!(value["fabro"], json!({"configured": true}));
        assert_eq!(value["background"]["switch"], json!("on"));
        assert_eq!(value["background"]["jobs"]["done"], json!(1836));
        assert_eq!(
            value["coder_pools"],
            json!(["coders-a", "coders-b", "coders-c", "coders-d"])
        );
        assert_eq!(value["starvation_ceiling_seconds"], json!(14400));
        let repos = value["repos"].as_array().expect("repos");
        assert_eq!(repos.len(), 3);
        assert_eq!(repos[0]["name"], json!("owner/repo-e"));
        assert_eq!(repos[0]["priority"], json!(10));
        assert_eq!(repos[0]["enabled"], json!(true));
        assert!(repos[0].get("environment_id").is_none(), "not one of the C10 fields");
        assert_eq!(value["calibration"]["ready_unproductive"], json!(58));
        assert_eq!(value["calibration"]["counts"]["jobs"], json!(1097));
        assert!(value["calibration"]["matrix"]["blocked"]["stuck"].is_i64());
        assert!(value.get("truncated").is_none(), "the fixture fits whole");
    }

    /// C10: a failed calibration read leaves the rest and sets the string.
    /// Both failure kinds: transport and a non-200.
    #[test]
    fn a_failed_calibration_read_degrades_to_the_string() {
        let down = Stub { calibration: Err(()), ..Stub::ok() };
        let value = call_ok(&down);
        assert_eq!(value["calibration"], json!("upstream_unavailable"));
        assert_eq!(value["status"], json!("ok"), "the health half still answers");
        assert_eq!(value["coder_pools"].as_array().expect("pools").len(), 4);

        let error = Stub { calibration: Ok((500, r#"{"detail":"x"}"#.to_string())), ..Stub::ok() };
        let value = call_ok(&error);
        assert_eq!(value["calibration"], json!("upstream_unavailable"));
    }

    /// C8/C10: a `disk: null` (no gate configured) passes through as `null`,
    /// never as a fabricated `{gated: false}`.
    #[test]
    fn a_null_disk_stays_null() {
        let mut health: Value = serde_json::from_str(HEALTH).expect("fixture");
        *health.get_mut("disk").expect("disk") = Value::Null;
        let stub = Stub { health: (200, health.to_string()), ..Stub::ok() };
        let value = call_ok(&stub);
        assert_eq!(value["disk"], json!(null));
    }

    #[test]
    fn a_health_failure_fails_the_tool() {
        let stub = Stub { health: (500, r#"{"detail":"wedged"}"#.to_string()), ..Stub::ok() };
        let error = run(&stub).expect_err("health is the tool");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("GET /health"), "{}", error.message);
        assert!(error.message.contains("wedged"), "{}", error.message);
    }

    #[test]
    fn a_health_missing_a_read_field_names_it() {
        let mut health: Value = serde_json::from_str(HEALTH).expect("fixture");
        health.as_object_mut().expect("object").remove("peak_hours");
        let stub = Stub { health: (200, health.to_string()), ..Stub::ok() };
        let error = run(&stub).expect_err("peak_hours is read");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("peak_hours"), "{}", error.message);
        assert!(error.message.contains("GET /health"), "{}", error.message);
    }
}
