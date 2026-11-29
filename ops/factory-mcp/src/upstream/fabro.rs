//! The fabro client (task 06): the run projection, the stage list and the
//! event pager `get_run` and `get_run_routing` read (C10). Every route needs
//! the bearer token, unlike the scheduler's (F7).
//!
//! The shapes below were recorded live on fabro 0.362.0-nightly.0 on
//! 2026-11-28 (C13) and are kept, anonymized, in `tests/fixtures/fabro/`:
//!
//! - `GET /runs/{id}`: `lifecycle.status.{kind, reason}`, `lifecycle.error`,
//!   `lifecycle.pending_control`, `timestamps.last_event_at`,
//!   `workflow.graph_name` and `repository.name` (F9). `error`,
//!   `pending_control`, `last_event_at`, `graph_name` and `name` are all
//!   nullable in the recording, so they parse as required-but-nullable keys:
//!   a missing key is the C9 shape error, a `null` stays `null` (C8).
//!   `status.reason` is the exception: a live run's status has no `reason`
//!   key at all (`{"kind":"running"}`), so that one key is optional (see
//!   [`Status`]).
//! - `GET /runs/{id}/stages`: `data[]` of `{node_id, visit, status,
//!   started_at, …}` (F9).
//! - `GET /runs/{id}/events?limit=&since_seq=`: `data[]` of `{seq, ts, event,
//!   properties, …}` plus `meta.has_more`. The discriminator is `event`, and
//!   `since_seq` is inclusive, so the next page starts at the last seq plus
//!   one (`fs/fabro.py`, verified on 0.362).
//! - A run fabro does not have is a `404` with
//!   `{"errors":[{"detail":"Run not found.",…}],…}`.

use std::collections::VecDeque;
use std::time::{Duration, Instant};

use serde::Deserialize;
use serde_json::Value;

use super::{Upstream, UpstreamError, encode_segment, nullable, shape_error, unexpected_status};
use crate::result::ToolError;

pub const ROUTE_RUN: &str = "GET /runs/{id}";
pub const ROUTE_STAGES: &str = "GET /runs/{id}/stages";
pub const ROUTE_EVENTS: &str = "GET /runs/{id}/events";

/// The run projection, reduced to the fields `get_run` step 2 reads (C10).
#[derive(Clone, Debug, Deserialize)]
pub struct RunRecord {
    pub lifecycle: Lifecycle,
    pub timestamps: Timestamps,
    pub workflow: Workflow,
    pub repository: Repository,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Lifecycle {
    pub status: Status,
    #[serde(deserialize_with = "nullable")]
    pub error: Option<Value>,
    #[serde(deserialize_with = "nullable")]
    pub pending_control: Option<Value>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Status {
    pub kind: String,
    /// Absent on a live run (the recording's `{"kind":"running"}` has no
    /// `reason` key), a string on a terminal one — so this one key is
    /// optional, not required-but-nullable.
    #[serde(default)]
    pub reason: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Timestamps {
    #[serde(deserialize_with = "nullable")]
    pub last_event_at: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Workflow {
    #[serde(deserialize_with = "nullable")]
    pub graph_name: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Repository {
    #[serde(deserialize_with = "nullable")]
    pub name: Option<String>,
}

/// One stage visit of `GET /runs/{id}/stages`.
#[derive(Clone, Debug, Deserialize)]
pub struct Stage {
    pub node_id: String,
    pub visit: i64,
    pub status: String,
    #[serde(deserialize_with = "nullable")]
    pub started_at: Option<String>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct StageList {
    pub data: Vec<Stage>,
}

/// One event of `GET /runs/{id}/events`. `properties` is read only for
/// `edge.selected`, so it stays a loose `Value` here and the routing tool
/// requires the keys it uses (`from_node`, `to_node`) itself.
#[derive(Clone, Debug, Deserialize)]
pub struct Event {
    pub seq: u64,
    #[serde(deserialize_with = "nullable")]
    pub ts: Option<String>,
    pub event: String,
    #[serde(default)]
    pub properties: Option<Value>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct EventsPage {
    pub data: Vec<Event>,
    pub meta: EventsMeta,
}

#[derive(Clone, Debug, Deserialize)]
pub struct EventsMeta {
    pub has_more: bool,
}

pub fn parse_run_record(body: &str) -> Result<RunRecord, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_RUN, &error))
}

pub fn parse_stages(body: &str) -> Result<StageList, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_STAGES, &error))
}

pub fn parse_events_page(body: &str) -> Result<EventsPage, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_EVENTS, &error))
}

/// The three fabro routes these tools read, as a trait so a test's stub can
/// serve the fixture files — no test reaches the network.
pub trait FabroApi {
    /// GET `/runs/{run_id}`.
    fn run(&self, run_id: &str) -> Result<(u16, String), UpstreamError>;
    /// GET `/runs/{run_id}/stages`.
    fn stages(&self, run_id: &str) -> Result<(u16, String), UpstreamError>;
    /// GET `/runs/{run_id}/events?limit=&since_seq=`.
    fn events(&self, run_id: &str, since_seq: u64, limit: u32)
    -> Result<(u16, String), UpstreamError>;
}

/// The real client. Holds the API token; `Debug` is not derived, so no log
/// line can carry it (C5).
pub struct Fabro {
    upstream: Upstream,
    base: String,
    token: String,
}

impl Fabro {
    pub fn new(base: &str, token: &str) -> Self {
        Self {
            upstream: Upstream::new(),
            base: base.trim_end_matches('/').to_string(),
            token: token.to_string(),
        }
    }
}

impl FabroApi for Fabro {
    fn run(&self, run_id: &str) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/runs/{}", self.base, encode_segment(run_id));
        self.upstream.get(ROUTE_RUN, &url, Some(&self.token))
    }

    fn stages(&self, run_id: &str) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/runs/{}/stages", self.base, encode_segment(run_id));
        self.upstream.get(ROUTE_STAGES, &url, Some(&self.token))
    }

    fn events(
        &self,
        run_id: &str,
        since_seq: u64,
        limit: u32,
    ) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/runs/{}/events", self.base, encode_segment(run_id));
        self.upstream.get_query(
            ROUTE_EVENTS,
            &url,
            &[("limit", limit.to_string()), ("since_seq", since_seq.to_string())],
            Some(&self.token),
        )
    }
}

/// `GET /runs/{id}/events` caps `limit` at 1000 (F9).
pub const EVENTS_PAGE_LIMIT: u32 = 1000;
/// The page cap, as in `fs/fabro.py`: a run is a few thousand events, so 200
/// pages only ever guards a server that answers `has_more` forever.
pub const MAX_EVENT_PAGES: u32 = 200;
/// C9: a tool that pages also has a 60 s total deadline.
pub const EVENTS_DEADLINE: Duration = Duration::from_secs(60);

/// Why the pager could not yield the rest of the log.
#[derive(Debug)]
pub enum PageError {
    /// fabro answered 404 for the run — the caller's cue to fall back.
    NotFound,
    /// Any other failure, already C9-shaped.
    Upstream(ToolError),
}

/// The event pager (task 06 step 2): yields one run's events oldest first,
/// one page in memory at a time — a run's events are 5–25 MB, so the whole
/// log is never held. It ends at `meta.has_more == false` and fails with
/// `upstream_unavailable`, naming the last seq reached, past the 60 s total
/// deadline or the 200-page cap (C9).
pub struct EventPager<'a, A: FabroApi> {
    api: &'a A,
    run_id: String,
    since: u64,
    pages: u32,
    started: Instant,
    deadline: Duration,
    buffer: VecDeque<Event>,
    last_seq: Option<u64>,
    done: bool,
}

impl<'a, A: FabroApi> EventPager<'a, A> {
    pub fn new(api: &'a A, run_id: &str) -> Self {
        Self::with_deadline(api, run_id, EVENTS_DEADLINE)
    }

    /// A pager with an explicit deadline, so a test can pass `Duration::ZERO`.
    pub fn with_deadline(api: &'a A, run_id: &str, deadline: Duration) -> Self {
        Self {
            api,
            run_id: run_id.to_string(),
            since: 1,
            pages: 0,
            started: Instant::now(),
            deadline,
            buffer: VecDeque::new(),
            last_seq: None,
            done: false,
        }
    }

    /// The C9 failure for a pager that cannot continue, naming the last seq
    /// it reached (task 06 step 4's test pins this).
    fn stopped(&self, why: &str) -> PageError {
        let reached =
            self.last_seq.map(|seq| seq.to_string()).unwrap_or_else(|| "none".to_string());
        PageError::Upstream(ToolError::upstream_unavailable(format!(
            "{ROUTE_EVENTS} {why}; the last seq reached was {reached}"
        )))
    }
}

impl<A: FabroApi> Iterator for EventPager<'_, A> {
    type Item = Result<Event, PageError>;

    fn next(&mut self) -> Option<Self::Item> {
        loop {
            if let Some(event) = self.buffer.pop_front() {
                return Some(Ok(event));
            }
            if self.done {
                return None;
            }
            // The deadline and the page cap are checked before every fetch
            // after the first, so the events of the page in hand are yielded
            // before the failure is reported.
            if self.pages > 0 && self.started.elapsed() >= self.deadline {
                self.done = true;
                return Some(Err(self.stopped("exceeded the 60 s total deadline")));
            }
            if self.pages >= MAX_EVENT_PAGES {
                self.done = true;
                return Some(Err(self.stopped("answered more than 200 pages")));
            }
            let page = match self.api.events(&self.run_id, self.since, EVENTS_PAGE_LIMIT) {
                Err(error) => {
                    self.done = true;
                    return Some(Err(PageError::Upstream(error.tool_error())));
                }
                Ok((404, _)) => {
                    self.done = true;
                    return Some(Err(PageError::NotFound));
                }
                Ok((status, body)) if status != 200 => {
                    self.done = true;
                    return Some(Err(PageError::Upstream(unexpected_status(
                        ROUTE_EVENTS,
                        status,
                        &body,
                    ))));
                }
                Ok((_, body)) => match parse_events_page(&body) {
                    Ok(page) => page,
                    Err(error) => {
                        self.done = true;
                        return Some(Err(PageError::Upstream(error.tool_error())));
                    }
                },
            };
            self.pages += 1;
            let mut last: Option<u64> = None;
            for event in page.data {
                if last.is_none_or(|seen| event.seq > seen) {
                    last = Some(event.seq);
                }
                self.buffer.push_back(event);
            }
            // As in `fs/fabro.py`: a page whose seqs do not move the cursor
            // cannot be continued — stop rather than ask for it again.
            if !page.meta.has_more || last.is_none_or(|seq| seq < self.since) {
                self.done = true;
            } else if let Some(seq) = last {
                self.since = seq + 1;
            }
            self.last_seq = last.or(self.last_seq);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::upstream::UpstreamErrorKind;

    const PAGE_ONE: &str = include_str!("../../tests/fixtures/fabro/events-page-one.json");
    const PAGE_TWO: &str = include_str!("../../tests/fixtures/fabro/events-page-two.json");
    const RUN_NOT_FOUND: &str = include_str!("../../tests/fixtures/fabro/run-not-found.json");
    const RUN_ID: &str = "01M8H5S0Q5BWVJAX23Q24J4QTD";

    /// A stub that serves page one for `since_seq=1` and page two (with
    /// `has_more` flipped off) for `since_seq=30`, recording every request.
    struct PagedStub {
        calls: std::cell::RefCell<Vec<(u64, u32)>>,
    }

    impl PagedStub {
        fn new() -> Self {
            Self { calls: std::cell::RefCell::new(Vec::new()) }
        }
    }

    impl FabroApi for PagedStub {
        fn run(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("the pager never reads the run record")
        }

        fn stages(&self, _run_id: &str) -> Result<(u16, String), UpstreamError> {
            unreachable!("the pager never reads the stage list")
        }

        fn events(
            &self,
            _run_id: &str,
            since_seq: u64,
            limit: u32,
        ) -> Result<(u16, String), UpstreamError> {
            self.calls.borrow_mut().push((since_seq, limit));
            match since_seq {
                1 => Ok((200, PAGE_ONE.to_string())),
                30 => {
                    let mut page: Value = serde_json::from_str(PAGE_TWO).expect("fixture");
                    page["meta"]["has_more"] = Value::Bool(false);
                    Ok((200, page.to_string()))
                }
                other => panic!("unexpected since_seq {other}"),
            }
        }
    }

    #[test]
    fn the_pager_pages_with_since_seq_last_plus_one() {
        let stub = PagedStub::new();
        let mut events = Vec::new();
        for item in EventPager::new(&stub, RUN_ID) {
            events.push(item.expect("no pager error"));
        }
        assert_eq!(
            events.iter().map(|event| event.seq).collect::<Vec<_>>(),
            [16, 22, 29, 236, 243, 250]
        );
        assert_eq!(
            *stub.calls.borrow(),
            [(1, EVENTS_PAGE_LIMIT), (30, EVENTS_PAGE_LIMIT)],
            "since_seq is the last seq plus one, limit is the page size"
        );
    }

    #[test]
    fn a_404_is_not_found_for_the_caller_to_fall_back() {
        struct Gone;
        impl FabroApi for Gone {
            fn run(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn stages(&self, _: &str) -> Result<(u16, String), UpstreamError> {
                unreachable!()
            }
            fn events(&self, _: &str, _: u64, _: u32) -> Result<(u16, String), UpstreamError> {
                Ok((404, RUN_NOT_FOUND.to_string()))
            }
        }
        let mut pager = EventPager::new(&Gone, RUN_ID);
        assert!(matches!(pager.next(), Some(Err(PageError::NotFound))));
        assert!(pager.next().is_none(), "the pager is done");
    }

    #[test]
    fn the_deadline_failure_names_the_last_seq_reached() {
        let stub = PagedStub::new();
        // A zero deadline: page one is fetched and drained, then the pager
        // refuses the second fetch.
        let items: Vec<_> = EventPager::with_deadline(&stub, RUN_ID, Duration::ZERO).collect();
        let (ok, err) = items.split_at(3);
        assert!(ok.iter().all(|item| item.is_ok()), "page one drains first");
        let Some(Err(PageError::Upstream(error))) = err.first() else {
            panic!("a deadline failure after page one: {err:?}");
        };
        assert_eq!(error.code, crate::result::Code::UpstreamUnavailable);
        assert!(error.message.contains("60 s"), "{}", error.message);
        assert!(error.message.contains("29"), "the last seq reached: {}", error.message);
        assert_eq!(stub.calls.borrow().len(), 1, "no second fetch after the deadline");
    }

    #[test]
    fn a_page_without_the_meta_field_is_a_shape_error() {
        let mut page: Value = serde_json::from_str(PAGE_ONE).expect("fixture");
        page.as_object_mut().expect("object").remove("meta");
        let error = parse_events_page(&page.to_string()).expect_err("meta is required");
        assert!(matches!(error.kind, UpstreamErrorKind::MissingField(ref f) if f == "meta"));
        assert!(error.tool_error().message.contains("GET /runs/{id}/events"));
    }

    #[test]
    fn the_recorded_shapes_parse() {
        let record = parse_run_record(include_str!(
            "../../tests/fixtures/fabro/run-live.json"
        ))
        .expect("the recorded run parses");
        assert_eq!(record.lifecycle.status.kind, "running");
        assert_eq!(record.lifecycle.status.reason, None);
        assert_eq!(record.lifecycle.pending_control, None);
        assert_eq!(record.workflow.graph_name.as_deref(), Some("Ralph"));
        assert_eq!(record.repository.name.as_deref(), Some("owner/repo-a"));
        let stages = parse_stages(include_str!("../../tests/fixtures/fabro/stages-live.json"))
            .expect("the recorded stages parse");
        assert_eq!(stages.data.len(), 3);
        assert_eq!(stages.data[2].status, "running");
        let finished = parse_run_record(include_str!(
            "../../tests/fixtures/fabro/run-finished.json"
        ))
        .expect("the finished run parses");
        assert_eq!(finished.lifecycle.status.kind, "succeeded");
        assert_eq!(finished.lifecycle.status.reason.as_deref(), Some("completed"));
    }
}
