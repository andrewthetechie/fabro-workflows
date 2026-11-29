//! `get_pools` (C10): the coder pools grouped by box, with drains, leases and
//! the box-health window. Pools group by `box_host` (a `null` host groups
//! under `"host": null`), sorted by pool name within a group. The box-health
//! object keeps the eight keys C10 names (`window`, `runs`, `visits`,
//! `failovers`, `failover_rate`, `reviews`, `reviews_missed`, `miss_rate`).
//! The tool answers both halves or neither: a box-health failure is
//! `upstream_unavailable` for the whole call, because pools without their
//! health window would be half a picture.

use rmcp::model::Tool;
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::upstream::scheduler::{
    self, PoolRow, ROUTE_BOX_HEALTH, Scheduler, SchedulerApi,
};
use crate::upstream::{unexpected_status, field};

pub const NAME: &str = "get_pools";

/// The C8 `see` for a result the cap cut: the skill's recipe for reading the
/// routes directly (task 10 names the heading).
const SEE: &str = "the raw pools recipe";

/// The box-health keys C10 keeps, in result order. The route's `terra` count
/// is not one of them.
const BOX_HEALTH_KEYS: [&str; 8] = [
    "window",
    "runs",
    "visits",
    "failovers",
    "failover_rate",
    "reviews",
    "reviews_missed",
    "miss_rate",
];

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "hours": {"type": "integer", "minimum": 1, "maximum": 168, "description": "The box-health window in hours (default 24)."}
        },
        "additionalProperties": false
    }))
    .expect("static get_pools schema");
    Tool::new(
        NAME,
        "The coder pools grouped by box: which are drained, which hold a lease and \
         on what, plus the box-health window (failovers, reviews missed). For claim \
         waits, cancellations and overlaps run ops/fabro-box-claims.py.",
        schema,
    )
}

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let hours = parse_hours(args)?;
    let api = Scheduler::new(&config.scheduler_url);
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api, hours))
        .await
        .expect("the get_pools blocking task")
}

/// C6 and C10: `hours` is an integer from 1 to 168, default 24, checked before
/// any URL is built.
fn parse_hours(args: &Map<String, Value>) -> Result<u32, ToolError> {
    Ok(inputs::range_arg(args, "hours", 1, 168)?.unwrap_or(24) as u32)
}

/// One pool of a box group (C10): the lease passes through whole, `null` when
/// the pool is idle.
#[derive(Serialize)]
struct PoolEntry<'a> {
    pool: &'a str,
    drained: bool,
    lease: &'a Option<scheduler::Lease>,
}

/// One box group (C10): `host` is the shared `box_host`, `null` for a pool
/// whose config names no URL.
#[derive(Serialize)]
struct BoxGroup<'a> {
    host: Option<&'a str>,
    pools: Vec<PoolEntry<'a>>,
}

/// The tool's whole behaviour against any [`SchedulerApi`], so the tests drive
/// it with a stub serving the fixture files.
fn run<S: SchedulerApi>(api: &S, hours: u32) -> Result<String, ToolError> {
    let (status, body) = api.pools().map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_POOLS, status, &body));
    }
    let rows = scheduler::parse_pool_rows(&body).map_err(|error| error.tool_error())?;
    // The box-health read is not optional (C10, task 07 step 3): a failure of
    // either status or shape fails the whole tool.
    let (status, body) = api.box_health(hours).map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(ROUTE_BOX_HEALTH, status, &body));
    }
    let health = scheduler::parse_scorecard(ROUTE_BOX_HEALTH, &body)
        .map_err(|error| error.tool_error())?;
    let mut box_health = Map::new();
    for key in BOX_HEALTH_KEYS {
        let value = field(ROUTE_BOX_HEALTH, &health, key).map_err(|error| error.tool_error())?;
        box_health.insert(key.to_string(), value.clone());
    }

    let mut groups: Vec<(Option<&str>, Vec<&PoolRow>)> = Vec::new();
    for row in &rows {
        let host = row.box_host.as_deref();
        match groups.iter_mut().find(|(name, _)| *name == host) {
            Some((_, pools)) => pools.push(row),
            None => groups.push((host, vec![row])),
        }
    }
    // Groups sorted by host name, the `null` host last; pools by pool name.
    groups.sort_by(|(a, _), (b, _)| (a.is_none(), a).cmp(&(b.is_none(), b)));
    let boxes: Vec<BoxGroup> = groups
        .into_iter()
        .map(|(host, mut pools)| {
            pools.sort_by(|a, b| a.coder_pool.cmp(&b.coder_pool));
            BoxGroup {
                host,
                pools: pools
                    .into_iter()
                    .map(|row| PoolEntry { pool: &row.coder_pool, drained: row.drained, lease: &row.lease })
                    .collect(),
            }
        })
        .collect();

    Ok(Capped::object(
        vec![
            ("boxes".to_string(), json!(boxes)),
            ("box_health".to_string(), Value::Object(box_health)),
        ],
        &["box_health"],
        SEE,
    ))
}

#[cfg(test)]
mod tests {
    use std::cell::RefCell;

    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;
    use crate::upstream::scheduler::{
        ROUTE_CALIBRATION, ROUTE_HEALTH, ROUTE_HISTORY, ROUTE_HISTORY_RUN, ROUTE_QUEUE,
        ROUTE_SCORECARD, ROUTE_SCORECARD_WORKFLOWS,
    };

    const POOLS: &str = include_str!("../../tests/fixtures/scheduler/pools.json");
    const BOX_HEALTH: &str = include_str!("../../tests/fixtures/scheduler/box-health-24.json");

    /// The stub the tool is tested against: canned answers for `/api/pools`
    /// and `/api/box-health`, and it records the hours it was asked with.
    struct Stub {
        pools: (u16, String),
        box_health: (u16, String),
        hours: RefCell<Vec<u32>>,
    }

    impl Stub {
        fn ok() -> Self {
            Self {
                pools: (200, POOLS.to_string()),
                box_health: (200, BOX_HEALTH.to_string()),
                hours: RefCell::new(Vec::new()),
            }
        }
    }

    impl SchedulerApi for Stub {
        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            Ok(self.pools.clone())
        }

        fn box_health(&self, hours: u32) -> Result<(u16, String), UpstreamError> {
            self.hours.borrow_mut().push(hours);
            Ok(self.box_health.clone())
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_HISTORY_RUN}")
        }

        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_QUEUE}")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_HEALTH}")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_CALIBRATION}")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_SCORECARD}")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never calls {ROUTE_SCORECARD_WORKFLOWS}")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_pools never POSTs")
        }
    }

    fn call_ok(stub: &Stub, hours: u32) -> Value {
        let out = run(stub, hours).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// The fixture: two pools on one host group together, pools sorted by
    /// name; the lease passes through whole.
    #[test]
    fn two_pools_on_one_host_group_together() {
        let stub = Stub::ok();
        let value = call_ok(&stub, 24);
        let boxes = value["boxes"].as_array().expect("boxes");
        assert_eq!(boxes.len(), 2, "two hosts: {value}");
        assert_eq!(boxes[0]["host"], json!("10.10.0.29"));
        let pools = boxes[0]["pools"].as_array().expect("pools");
        assert_eq!(pools.len(), 2, "coders-a and coders-b share the host");
        assert_eq!(pools[0]["pool"], json!("coders-a"));
        assert_eq!(pools[1]["pool"], json!("coders-b"));
        assert_eq!(pools[0]["drained"], json!(false));
        assert_eq!(pools[1]["drained"], json!(true));
        assert_eq!(pools[1]["lease"], json!(null), "an idle pool's lease is null");
        let lease = &pools[0]["lease"];
        assert_eq!(lease["repo"], json!("owner/repo-c"));
        assert_eq!(lease["issue_number"], json!(3238));
        assert_eq!(lease["run_id"], json!("01M8H10ZN04TRCBRC9T767881D"));
        assert_eq!(lease["target_kind"], json!("issue"));
        assert_eq!(boxes[1]["host"], json!("10.10.0.56"));
        assert_eq!(boxes[1]["pools"].as_array().expect("pools").len(), 1);
    }

    /// A pool whose `box_host` is `null` groups under `"host": null`.
    #[test]
    fn a_null_host_groups_under_null() {
        let pools = json!([
            {"coder_pool": "coders-a", "drained": false, "lease": null, "box_host": "10.10.0.29"},
            {"coder_pool": "coders-x", "drained": false, "lease": null, "box_host": null},
        ]);
        let stub = Stub { pools: (200, pools.to_string()), ..Stub::ok() };
        let value = call_ok(&stub, 24);
        let boxes = value["boxes"].as_array().expect("boxes");
        assert_eq!(boxes.len(), 2);
        assert_eq!(boxes[0]["host"], json!("10.10.0.29"));
        assert_eq!(boxes[1]["host"], json!(null), "the null host sorts last");
        assert_eq!(boxes[1]["pools"][0]["pool"], json!("coders-x"));
    }

    /// The eight C10 box-health keys pass through; the route's `terra` does
    /// not. The default window is 24 hours.
    #[test]
    fn box_health_keeps_the_c10_keys() {
        let stub = Stub::ok();
        let value = call_ok(&stub, 24);
        assert_eq!(stub.hours.borrow().as_slice(), &[24]);
        let health = value["box_health"].as_object().expect("box_health");
        let mut keys: Vec<&str> = health.keys().map(String::as_str).collect();
        keys.sort_unstable();
        let mut expected = BOX_HEALTH_KEYS.to_vec();
        expected.sort_unstable();
        assert_eq!(keys, expected);
        assert_eq!(health["window"]["hours"], json!(24));
        assert_eq!(health["runs"], json!(6));
        assert_eq!(health["visits"], json!(92));
        assert_eq!(health["failover_rate"], json!(0.0));
        assert_eq!(health["miss_rate"], json!(0.0));
    }

    /// C10: the default window is 24 hours; the range ends are inclusive.
    #[test]
    fn hours_defaults_to_24_and_the_range_is_inclusive() {
        let none = json!({}).as_object().expect("object").clone();
        assert_eq!(parse_hours(&none).expect("the default"), 24);
        for (given, want) in [(1, 1), (24, 24), (168, 168)] {
            let args = json!({"hours": given}).as_object().expect("object").clone();
            assert_eq!(parse_hours(&args).expect("in range"), want);
        }
    }

    /// C6: `hours` outside 1–168 is `bad_argument` and reaches no upstream —
    /// with a dead scheduler URL the answer would be `upstream_unavailable`
    /// if the call ever left the process.
    #[test]
    fn hours_outside_the_range_is_bad_argument() {
        let config = Config {
            token: "t".to_string(),
            fabro_token: "f".to_string(),
            github_token: "g".to_string(),
            port: 0,
            read_only: false,
            fabro_url: "http://127.0.0.1:1/api/v1".to_string(),
            scheduler_url: "http://127.0.0.1:1".to_string(),
        };
        let runtime = tokio::runtime::Runtime::new().expect("runtime");
        for hours in [0, 169] {
            let args = json!({"hours": hours}).as_object().expect("object").clone();
            let error = runtime
                .block_on(call(&config, &args))
                .expect_err("{hours} is out of range");
            assert_eq!(error.code.as_str(), "bad_argument", "{hours}");
            assert!(error.message.contains("hours"), "{}", error.message);
        }
    }

    /// Task 07 step 3: a failing box-health call fails the whole tool — the
    /// pools alone would be half a picture.
    #[test]
    fn a_box_health_failure_fails_the_whole_tool() {
        let stub = Stub {
            box_health: (500, r#"{"detail":"store is gone"}"#.to_string()),
            ..Stub::ok()
        };
        let error = run(&stub, 24).expect_err("box-health is half the answer");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("GET /api/box-health"), "{}", error.message);
        assert!(error.message.contains("store is gone"), "{}", error.message);
    }

    #[test]
    fn a_box_health_missing_a_kept_key_names_it() {
        let mut health: Value = serde_json::from_str(BOX_HEALTH).expect("fixture");
        health.as_object_mut().expect("object").remove("miss_rate");
        let stub = Stub { box_health: (200, health.to_string()), ..Stub::ok() };
        let error = run(&stub, 24).expect_err("miss_rate is read");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("miss_rate"), "{}", error.message);
        assert!(error.message.contains("GET /api/box-health"), "{}", error.message);
    }

    #[test]
    fn a_pool_row_missing_a_required_field_names_it() {
        let stub = Stub {
            pools: (200, r#"[{"coder_pool": "coders-a", "drained": false}]"#.to_string()),
            ..Stub::ok()
        };
        let error = run(&stub, 24).expect_err("lease and box_host are required keys");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("GET /api/pools"), "{}", error.message);
        assert!(error.message.contains("lease"), "{}", error.message);
    }
}
