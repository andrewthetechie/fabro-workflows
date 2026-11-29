//! `get_precheck` (C10): the issue precheck's verdict on one issue, read from
//! its `fabro:precheck` marker comment (F10), or — with neither argument —
//! the calibration view: how past verdicts matched the runs' outcomes.
//!
//! The marker parser accepts the same fields as the scheduler's
//! `fs/precheck.py` (`MARKER`): `verdict`, `body`, `main`, `at`, `run` and an
//! optional `blocker` that is written only for a `blocked` verdict, matched
//! against the comment's first line. GitHub lists comments oldest first, so
//! the newest marker is the last one that parses. `label` is the issue's
//! current `precheck-*` label, read from the issue itself; `evidence` is the
//! comment body after the marker line, cut to fit the cap.

use std::sync::LazyLock;
use std::time::{Duration, Instant};

use regex::Regex;
use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};
use crate::upstream::github::{
    Github, GithubApi, ROUTE_COMMENTS, ROUTE_ISSUE, parse_comments, parse_issue_detail,
};
use crate::upstream::scheduler::{self, Scheduler, SchedulerApi};
use crate::upstream::{UpstreamError, field, parse_json, unexpected_status};

pub const NAME: &str = "get_precheck";

/// The C8 `see` for a result the cap cut: the skill's raw recipe for reading
/// the comments (or the calibration route) directly — no next call can
/// continue either. Task 10 names the heading.
const SEE: &str = "the raw precheck recipe";

/// Task 08 step 4: comments are paged 100 at a time, up to 10 pages.
const COMMENTS_PAGE_SIZE: usize = 100;
const MAX_COMMENT_PAGES: u32 = 10;

/// C9: a tool that pages also has a 60 s total deadline.
const COMMENTS_DEADLINE: Duration = Duration::from_secs(60);

/// F10, `fs/precheck.py`'s `MARKER`: the same fields, matched (start-anchored,
/// like Python's `.match`) against the comment's first line.
static MARKER: LazyLock<Regex> = LazyLock::new(|| {
    // One line: a raw string would keep a `\`-newline continuation verbatim.
    Regex::new(r"^<!-- fabro:precheck verdict=(?P<verdict>\S+) body=(?P<body>\S+) main=(?P<main>\S+) at=(?P<at>\S+) run=(?P<run>\S+)(?: blocker=(?P<blocker>\d+))? -->")
        .expect("the static marker regex compiles")
});

/// One parsed marker. `blocker` is the issue a `blocked` verdict waits for,
/// present only when the marker carries it (F10).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Marker {
    pub verdict: String,
    pub body_hash: String,
    pub main: String,
    pub at: String,
    pub run: String,
    pub blocker: Option<i64>,
}

/// The marker on a comment's first line, or `None` — the same fields
/// `fs/precheck.py`'s `parse_marker` accepts.
fn parse_marker(body: &str) -> Option<Marker> {
    let first = body.split('\n').next()?;
    let caps = MARKER.captures(first)?;
    Some(Marker {
        verdict: caps["verdict"].to_string(),
        body_hash: caps["body"].to_string(),
        main: caps["main"].to_string(),
        at: caps["at"].to_string(),
        run: caps["run"].to_string(),
        blocker: caps.name("blocker").and_then(|m| m.as_str().parse().ok()),
    })
}

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "The repository, owner/name. Pass with issue, or neither."},
            "issue": {"type": "integer", "minimum": 1, "maximum": 1000000000, "description": "The issue number. Pass with repo, or neither."}
        },
        "additionalProperties": false
    }))
    .expect("static get_precheck schema");
    Tool::new(
        NAME,
        "The issue precheck's verdict on one issue (from its fabro:precheck marker \
         comment, with the evidence), or — with no arguments — the calibration \
         view: how past verdicts matched the runs' outcomes.",
        schema,
    )
}

pub async fn call(config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    // C6: every input is checked before any URL is built.
    let repo = inputs::repo_arg(args, "repo")?;
    let issue = inputs::issue_arg(args, "issue")?;
    match (repo, issue) {
        (Some(repo), Some(issue)) => {
            let api = Github::new(&config.github_token);
            // C4: every upstream call runs in spawn_blocking.
            tokio::task::spawn_blocking(move || run_issue(&api, &repo, issue, COMMENTS_DEADLINE))
                .await
                .expect("the get_precheck blocking task")
        }
        (None, None) => {
            let api = Scheduler::new(&config.scheduler_url);
            tokio::task::spawn_blocking(move || run_calibration(&api))
                .await
                .expect("the get_precheck blocking task")
        }
        _ => Err(inputs::bad("repo", "pass repo and issue together, or neither")),
    }
}

/// The issue form (C10): the newest marker's fields, the issue's current
/// `precheck-*` label and the marker comment's evidence.
fn run_issue<G: GithubApi>(
    api: &G,
    repo: &str,
    issue: i64,
    deadline: Duration,
) -> Result<String, ToolError> {
    let (status, body) = api.issue(repo, issue).map_err(|error| error.tool_error())?;
    if status == 404 {
        return Err(ToolError::not_found(format!(
            "{repo}#{issue} was not found on GitHub; check the repo and the issue number"
        )));
    }
    if status != 200 {
        return Err(unexpected_status(ROUTE_ISSUE, status, &body));
    }
    let detail = parse_issue_detail(&body).map_err(|error| error.tool_error())?;
    let label = detail
        .labels
        .iter()
        .map(|label| label.name.as_str())
        .find(|name| name.starts_with("precheck-"))
        .map(str::to_string);

    let Some((marker, evidence)) = newest_marker(api, repo, issue, deadline)? else {
        // A comment read that failed returned its own error above, so this is
        // only ever "the comments were read and none carries a marker".
        return Err(ToolError::not_found(format!(
            "{repo}#{issue} has no fabro:precheck marker comment; the precheck has not judged it"
        )));
    };

    let mut fields = vec![
        ("verdict".to_string(), json!(marker.verdict)),
        ("body_hash".to_string(), json!(marker.body_hash)),
        ("main".to_string(), json!(marker.main)),
        ("at".to_string(), json!(marker.at)),
        ("run".to_string(), json!(marker.run)),
    ];
    // C10: `blocker` is present only for a marker that carries it (a
    // `blocked` verdict) — never a null.
    if let Some(blocker) = marker.blocker {
        fields.push(("blocker".to_string(), json!(blocker)));
    }
    fields.push(("label".to_string(), json!(label)));
    Ok(Capped::object_cut_text(fields, "evidence", &evidence, SEE))
}

/// The newest precheck marker among the issue's comments, with its evidence
/// (the body after the marker line). Pages 100 comments at a time, up to 10
/// pages, inside the 60 s total deadline (C9, task 08 step 4); GitHub lists
/// comments oldest first, so the newest marker is the last one collected.
fn newest_marker<G: GithubApi>(
    api: &G,
    repo: &str,
    issue: i64,
    deadline: Duration,
) -> Result<Option<(Marker, String)>, ToolError> {
    let started = Instant::now();
    let mut newest: Option<(Marker, String)> = None;
    for page in 1..=MAX_COMMENT_PAGES {
        if page > 1 && started.elapsed() >= deadline {
            return Err(ToolError::upstream_unavailable(format!(
                "{ROUTE_COMMENTS} exceeded the 60 s total deadline; \
                 the issue's comments cannot be paged"
            )));
        }
        let (status, body) =
            api.comments(repo, issue, page).map_err(|error| error.tool_error())?;
        if status == 404 {
            return Err(ToolError::not_found(format!(
                "{repo}#{issue} was not found on GitHub; check the repo and the issue number"
            )));
        }
        if status != 200 {
            return Err(unexpected_status(ROUTE_COMMENTS, status, &body));
        }
        let comments = parse_comments(&body).map_err(|error| error.tool_error())?;
        let full_page = comments.len() == COMMENTS_PAGE_SIZE;
        for comment in &comments {
            if let Some(marker) = parse_marker(&comment.body) {
                let evidence = comment.body.split('\n').skip(1).collect::<Vec<_>>().join("\n");
                newest = Some((marker, evidence.trim().to_string()));
            }
        }
        if !full_page {
            break;
        }
    }
    Ok(newest)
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

    const COMMENTS: &str = include_str!("../../tests/fixtures/github/comments-precheck.json");
    const COMMENTS_NONE: &str = include_str!("../../tests/fixtures/github/comments-none.json");
    const CALIBRATION: &str = include_str!("../../tests/fixtures/scheduler/calibration.json");

    /// The recorded marker lines: the blocked one carries `blocker=`, the
    /// ready one does not — the same fields `fs/precheck.py` parses.
    #[test]
    fn the_marker_regex_accepts_the_scheduler_fields() {
        let comments: Vec<Value> = serde_json::from_str(COMMENTS).expect("fixture");
        let blocked =
            parse_marker(comments[0]["body"].as_str().expect("body")).expect("a marker");
        assert_eq!(blocked.verdict, "blocked");
        assert_eq!(blocked.body_hash, "68e56a8ec977");
        assert_eq!(blocked.main, "c9eba00b397f0c790d762799155fe13488174b47");
        assert_eq!(blocked.at, "2026-11-03T19:56:38Z");
        assert_eq!(blocked.run, "01M6HFMGVD675JQ0H0GX006NEF");
        assert_eq!(blocked.blocker, Some(35));

        let ready = parse_marker(comments[2]["body"].as_str().expect("body")).expect("a marker");
        assert_eq!(ready.verdict, "ready");
        assert_eq!(ready.blocker, None, "no blocker on a ready verdict");

        assert!(parse_marker(comments[1]["body"].as_str().expect("body")).is_none());
        assert!(parse_marker("").is_none());
        // Only the first line is matched, as in the scheduler.
        let second_line = format!("text first\n{}", comments[0]["body"].as_str().expect("body"));
        assert!(parse_marker(&second_line).is_none());
    }

    /// The stub for the issue form: one issue (with its labels) and scripted
    /// comment pages, recording the pages asked for.
    struct Stub {
        issue: (u16, String),
        pages: Vec<(u16, String)>,
        asked: std::cell::RefCell<Vec<u32>>,
    }

    impl Stub {
        fn ok(issue_labels: Value, pages: Vec<String>) -> Self {
            Self {
                issue: (200, json!({"labels": issue_labels}).to_string()),
                pages: pages.into_iter().map(|body| (200, body)).collect(),
                asked: std::cell::RefCell::new(Vec::new()),
            }
        }
    }

    impl GithubApi for Stub {
        fn issues(&self, _: &str, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never lists issues")
        }

        fn issue(&self, _: &str, _: i64) -> Result<(u16, String), UpstreamError> {
            Ok(self.issue.clone())
        }

        fn comments(
            &self,
            _: &str,
            _: i64,
            page: u32,
        ) -> Result<(u16, String), UpstreamError> {
            self.asked.borrow_mut().push(page);
            let index = (page - 1) as usize;
            Ok(self
                .pages
                .get(index)
                .cloned()
                .unwrap_or_else(|| (200, "[]".to_string())))
        }

        fn search(&self, _: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
            unreachable!("get_precheck never searches")
        }
    }

    fn call_issue_ok(stub: &Stub) -> Value {
        let out = run_issue(stub, "owner/repo-a", 36, COMMENTS_DEADLINE)
            .expect("a result, not an error");
        assert!(out.len() <= RESULT_CAP, "{} bytes", out.len());
        serde_json::from_str(&out).expect("valid JSON")
    }

    /// The newest marker wins: the fixture's last marker is the `ready` one,
    /// so its fields come back, `blocker` is absent (never null), the label
    /// is the issue's own and the evidence is the body after the marker line.
    #[test]
    fn the_newest_marker_wins() {
        let stub = Stub::ok(json!([{"name": "agent"}]), vec![COMMENTS.to_string()]);
        let value = call_issue_ok(&stub);
        assert_eq!(value["verdict"], json!("ready"));
        assert_eq!(value["body_hash"], json!("873d402f5e13"));
        assert_eq!(value["main"], json!("1e254baafcf36c0b3396430322b68234dc0dbf04"));
        assert_eq!(value["at"], json!("2026-11-16T05:48:47Z"));
        assert_eq!(value["run"], json!("01M7HEAWPQNWQPR9HE0RZDF4P1"));
        assert!(value.get("blocker").is_none(), "no blocker key for a ready verdict");
        assert_eq!(value["label"], json!(null), "no precheck-* label on the issue");
        assert_eq!(value["evidence"], json!("Body C"));
    }

    /// `blocker` is present only for `blocked`: the fixture's blocked marker,
    /// served alone, comes back with its blocker; the issue's current
    /// `precheck-*` label rides along.
    #[test]
    fn blocker_is_present_only_for_blocked() {
        let comments: Vec<Value> = serde_json::from_str(COMMENTS).expect("fixture");
        let only_blocked = json!([comments[0].clone()]).to_string();
        let stub = Stub::ok(
            json!([{"name": "agent"}, {"name": "precheck-blocked"}]),
            vec![only_blocked],
        );
        let value = call_issue_ok(&stub);
        assert_eq!(value["verdict"], json!("blocked"));
        assert_eq!(value["blocker"], json!(35));
        assert_eq!(value["label"], json!("precheck-blocked"));
        assert_eq!(value["evidence"], json!("Body A"));
    }

    /// No marker on any comment: `not_found`.
    #[test]
    fn no_marker_is_not_found() {
        let stub = Stub::ok(json!([]), vec![COMMENTS_NONE.to_string()]);
        let error = run_issue(&stub, "owner/repo-a", 179, COMMENTS_DEADLINE)
            .expect_err("no marker");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(error.message.contains("owner/repo-a#179"), "{}", error.message);
    }

    #[test]
    fn a_404_issue_is_not_found() {
        let stub = Stub {
            issue: (404, r#"{"message":"Not Found"}"#.to_string()),
            pages: Vec::new(),
            asked: std::cell::RefCell::new(Vec::new()),
        };
        let error = run_issue(&stub, "owner/repo-a", 999, COMMENTS_DEADLINE)
            .expect_err("a 404");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(stub.asked.borrow().is_empty(), "the comments are never asked for");
    }

    /// Task 08 step 4: comments page 100 at a time until a short page, up to
    /// 10 pages; a marker on a later page is still found.
    #[test]
    fn comments_page_until_a_short_page() {
        let comments: Vec<Value> = serde_json::from_str(COMMENTS).expect("fixture");
        let filler: Vec<Value> = (0..100)
            .map(|n| json!({"body": format!("Body {n}")}))
            .collect();
        let stub = Stub::ok(
            json!([]),
            vec![json!(filler).to_string(), json!([comments[0].clone()]).to_string()],
        );
        let value = call_issue_ok(&stub);
        assert_eq!(value["verdict"], json!("blocked"), "the marker on page 2 is found");
        assert_eq!(*stub.asked.borrow(), [1, 2]);

        // Ten full pages: the paging stops at the cap, marker or not.
        let stub = Stub::ok(json!([]), vec![json!(filler).to_string(); 12]);
        let error = run_issue(&stub, "owner/repo-a", 36, COMMENTS_DEADLINE)
            .expect_err("no marker in ten pages");
        assert_eq!(error.code.as_str(), "not_found");
        assert_eq!(stub.asked.borrow().len(), 10, "the page cap holds");
    }

    /// C9: past the 60 s total deadline the paging stops with
    /// `upstream_unavailable`.
    #[test]
    fn the_deadline_stops_the_paging() {
        let filler: Vec<Value> = (0..100)
            .map(|n| json!({"body": format!("Body {n}")}))
            .collect();
        let comments: Vec<Value> = serde_json::from_str(COMMENTS).expect("fixture");
        let stub = Stub::ok(
            json!([]),
            vec![json!(filler).to_string(), json!([comments[0].clone()]).to_string()],
        );
        let error = run_issue(&stub, "owner/repo-a", 36, Duration::ZERO)
            .expect_err("the deadline");
        assert_eq!(error.code.as_str(), "upstream_unavailable");
        assert!(error.message.contains("60 s"), "{}", error.message);
        assert!(error.message.contains("comments"), "{}", error.message);
        assert_eq!(*stub.asked.borrow(), [1], "no second page past the deadline");
    }

    /// C8: an evidence that does not fit is cut — a prefix of the body after
    /// the marker line, with the truncated block naming the bytes.
    #[test]
    fn the_evidence_is_cut_by_the_cap() {
        let comments: Vec<Value> = serde_json::from_str(COMMENTS).expect("fixture");
        let mut big = comments[2].clone();
        let marker_line = big["body"].as_str().expect("body").split('\n').next().expect("line");
        big["body"] = json!(format!("{marker_line}\n\n{}", "x".repeat(20000)));
        let stub = Stub::ok(json!([]), vec![json!([big]).to_string()]);
        let value = call_issue_ok(&stub);
        assert_eq!(value["verdict"], json!("ready"), "the marker fields survive");
        let kept = value["evidence"].as_str().expect("evidence");
        assert!(!kept.is_empty() && "x".repeat(20000).starts_with(kept), "a prefix");
        assert_eq!(value["truncated"]["shown"], json!(kept.len()));
        assert_eq!(value["truncated"]["total"], json!(20000));
        assert_eq!(value["truncated"]["see"], json!(SEE));
    }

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
