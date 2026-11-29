//! `get_queue` (C10): the dispatch queue in order, each item with its Rank tier
//! as the scheduler published it (C3). The tool never derives a tier: an item
//! without `rank_tier` means the scheduler predates factory-mcp task 01 (task
//! 12 deploys it), and the answer is `upstream_unavailable` saying exactly
//! that. Titles are cut to 80 characters on a character boundary. The queue
//! route takes no paging, so a byte-cap cut points at the skill's raw recipe
//! (`see`), never at a next call.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::result::{Capped, ToolError};
use crate::upstream::scheduler::{self, QueueItem, Scheduler, SchedulerApi};
use crate::upstream::unexpected_status;

pub const NAME: &str = "get_queue";

/// The C8 `see` for a page the cap cut: the skill's recipe for reading the
/// route directly (task 10 names the heading).
const SEE: &str = "the raw queue recipe";

/// C10: the title is cut to 80 characters.
const TITLE_CHARS: usize = 80;

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {},
        "additionalProperties": false
    }))
    .expect("static get_queue schema");
    Tool::new(
        NAME,
        "The dispatch queue in order: every Queue item with its labels, its Rank \
         tier (override, priority_label, past_ceiling or repo_priority), how long \
         it has waited and its repo's priority. Titles are cut to 80 characters.",
        schema,
    )
}

pub async fn call(config: &Config, _args: &Map<String, Value>) -> Result<String, ToolError> {
    let api = Scheduler::new(&config.scheduler_url);
    // C4: every upstream call runs in spawn_blocking.
    tokio::task::spawn_blocking(move || run(&api))
        .await
        .expect("the get_queue blocking task")
}

/// The tool's whole behaviour against any [`SchedulerApi`], so the tests drive
/// it with a stub serving the fixture files.
fn run<S: SchedulerApi>(api: &S) -> Result<String, ToolError> {
    let (status, body) = api.queue().map_err(|error| error.tool_error())?;
    if status != 200 {
        return Err(unexpected_status(scheduler::ROUTE_QUEUE, status, &body));
    }
    let items = scheduler::parse_queue_items(&body).map_err(|error| error.tool_error())?;
    let mut entries = Vec::with_capacity(items.len());
    for item in &items {
        entries.push(entry(item)?);
    }
    let total = entries.len();
    Ok(Capped::list("items", &entries, &[("count", json!(total))], Some(total), false, None, SEE))
}

/// One C10 queue item. A missing `rank_tier` is not a generic shape error: it
/// means the scheduler has not deployed task 01's C3, and the message says so.
fn entry(item: &QueueItem) -> Result<Value, ToolError> {
    let Some(tier) = &item.rank_tier else {
        return Err(ToolError::upstream_unavailable(format!(
            "{} answered an item without the field 'rank_tier'; a missing tier \
             means the scheduler predates factory-mcp task 01 — deploy the \
             scheduler so it publishes the Rank tier",
            scheduler::ROUTE_QUEUE
        )));
    };
    Ok(json!({
        "repo": item.repo,
        "number": item.number,
        "title": item.title.chars().take(TITLE_CHARS).collect::<String>(),
        "labels": item.labels,
        "rank_tier": tier,
        "waited_seconds": item.waited_seconds,
        "override_rank": item.override_rank,
        "repo_priority": item.repo_priority,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::RESULT_CAP;
    use crate::upstream::UpstreamError;
    use crate::upstream::scheduler::{
        ROUTE_BOX_HEALTH, ROUTE_CALIBRATION, ROUTE_HEALTH, ROUTE_HISTORY, ROUTE_HISTORY_RUN,
        ROUTE_POOLS, ROUTE_SCORECARD, ROUTE_SCORECARD_WORKFLOWS,
    };

    const QUEUE_TIERS: &str = include_str!("../../tests/fixtures/scheduler/queue-tiers.json");
    const QUEUE_LIVE: &str = include_str!("../../tests/fixtures/scheduler/queue-live.json");

    /// The stub the tool is tested against: it serves a canned `/api/queue`
    /// body. No test reaches the network.
    struct Stub {
        status: u16,
        body: String,
    }

    impl Stub {
        fn ok(body: &str) -> Self {
            Self { status: 200, body: body.to_string() }
        }
    }

    impl SchedulerApi for Stub {
        fn queue(&self) -> Result<(u16, String), UpstreamError> {
            Ok((self.status, self.body.clone()))
        }

        fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_HISTORY}")
        }

        fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_HISTORY_RUN}")
        }

        fn pools(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_POOLS}")
        }

        fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_BOX_HEALTH}")
        }

        fn health(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_HEALTH}")
        }

        fn calibration(&self) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_CALIBRATION}")
        }

        fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_SCORECARD}")
        }

        fn scorecard_workflows(
            &self,
            _: &[(&str, String)],
        ) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never calls {ROUTE_SCORECARD_WORKFLOWS}")
        }
        fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never POSTs")
        }

        fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never POSTs")
        }

        fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_queue never POSTs")
        }
    }

    fn call_ok(stub: &Stub) -> Value {
        let out = run(stub).expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// Task 01's fixture: one item per Rank tier, in dispatch order. The tool
    /// passes each tier through unchanged.
    #[test]
    fn the_four_tiers_pass_through_in_order() {
        let value = call_ok(&Stub::ok(QUEUE_TIERS));
        let items = value["items"].as_array().expect("items");
        let tiers: Vec<&str> =
            items.iter().map(|item| item["rank_tier"].as_str().expect("tier")).collect();
        assert_eq!(tiers, ["override", "priority_label", "past_ceiling", "repo_priority"]);
        assert_eq!(value["count"], json!(4));
        assert!(value.get("truncated").is_none(), "four items fit whole");
        assert_eq!(items[0]["override_rank"], json!(-1));
        assert_eq!(items[1]["override_rank"], json!(null), "null stays null");
        assert_eq!(items[1]["labels"], json!(["agent", "priority"]));
    }

    /// The live recording (the deployed scheduler, no `rank_tier` yet): the
    /// missing tier is `upstream_unavailable` naming the field and the
    /// undeployed scheduler, never a derived tier.
    #[test]
    fn a_missing_rank_tier_is_upstream_unavailable_naming_it() {
        let error = run(&Stub::ok(QUEUE_LIVE)).expect_err("no rank_tier in the old shape");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("rank_tier"), "{}", error.message);
        assert!(error.message.contains("GET /api/queue"), "{}", error.message);
        assert!(error.message.contains("deploy"), "it names the fix: {}", error.message);
    }

    /// One synthetic item, `title` long on purpose.
    fn item(n: usize, title: &str) -> Value {
        json!({
            "repo": "owner/repo-a",
            "number": n,
            "title": title,
            "labels": ["agent"],
            "rank_tier": "repo_priority",
            "waited_seconds": 1.5,
            "override_rank": null,
            "repo_priority": 10,
        })
    }

    #[test]
    fn a_title_is_cut_to_80_characters_on_a_boundary() {
        // The 80th character is multi-byte: the cut keeps it whole.
        let title = format!("{}é{}", "x".repeat(79), "y".repeat(100));
        let body = serde_json::to_string(&vec![item(1, &title)]).expect("body");
        let value = call_ok(&Stub::ok(&body));
        let cut = value["items"][0]["title"].as_str().expect("title");
        assert_eq!(cut.chars().count(), 80);
        assert!(cut.ends_with('é'), "the multi-byte character is whole: {cut}");
    }

    /// The C8 cap on a 300-item queue: whole items only, `count` is the
    /// queue's full length, and the cut points at the raw recipe because no
    /// next call can continue the queue route.
    #[test]
    fn a_300_item_queue_is_cut_by_the_byte_cap() {
        let items: Vec<Value> = (0..300).map(|n| item(n, "a queued issue")).collect();
        let body = serde_json::to_string(&items).expect("body");
        let value = call_ok(&Stub::ok(&body));
        assert_eq!(value["count"], json!(300), "the whole queue, not the page");
        let shown = value["truncated"]["shown"].as_u64().expect("shown") as usize;
        assert!(shown > 0 && shown < 300, "cut by the byte cap: {shown}");
        assert_eq!(value["items"].as_array().expect("items").len(), shown);
        assert_eq!(value["truncated"]["total"], json!(300));
        assert_eq!(value["truncated"]["see"], json!(SEE));
        assert!(value["truncated"].get("next").is_none(), "the queue has no cursor");
    }

    #[test]
    fn an_empty_queue_is_count_zero() {
        let value = call_ok(&Stub::ok("[]"));
        assert_eq!(value, json!({"count": 0, "items": []}));
    }

    #[test]
    fn an_item_missing_a_required_field_names_it() {
        let stub = Stub::ok(r#"[{"repo": "owner/repo-a", "rank_tier": "override"}]"#);
        let error = run(&stub).expect_err("number is required");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("number"), "{}", error.message);
        assert!(error.message.contains("GET /api/queue"), "{}", error.message);
    }

    #[test]
    fn a_non_200_is_upstream_unavailable_with_the_detail() {
        let stub = Stub { status: 500, body: r#"{"detail":"store is gone"}"#.to_string() };
        let error = run(&stub).expect_err("500");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("500"), "{}", error.message);
        assert!(error.message.contains("store is gone"), "{}", error.message);
    }

    /// #83 criterion 16: the scheduler unreachable is `upstream_unavailable`
    /// naming the route, never an empty queue.
    #[test]
    fn a_transport_failure_is_upstream_unavailable_naming_the_route() {
        struct Down;
        impl SchedulerApi for Down {
            fn queue(&self) -> Result<(u16, String), UpstreamError> {
                Err(UpstreamError {
                    route: scheduler::ROUTE_QUEUE.to_string(),
                    kind: crate::upstream::UpstreamErrorKind::Transport(
                        "connection failed".to_string(),
                    ),
                })
            }

            fn history(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_HISTORY}")
            }

            fn history_run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_HISTORY_RUN}")
            }

            fn pools(&self) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_POOLS}")
            }

            fn box_health(&self, _: u32) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_BOX_HEALTH}")
            }

            fn health(&self) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_HEALTH}")
            }

            fn calibration(&self) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_CALIBRATION}")
            }

            fn scorecard(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_SCORECARD}")
            }

            fn scorecard_workflows(
                &self,
                _: &[(&str, String)],
            ) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never calls {ROUTE_SCORECARD_WORKFLOWS}")
            }

            fn cancel(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never POSTs")
            }

            fn drain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never POSTs")
            }

            fn undrain(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!("get_queue never POSTs")
            }
        }
        let error = run(&Down).expect_err("the scheduler is down");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("GET /api/queue"), "{}", error.message);
    }
}
