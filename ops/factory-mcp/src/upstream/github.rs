//! The GitHub client (task 08): the routes `list_issues` and `get_precheck`
//! read (C10) — the issues list, one issue, its comments and the search
//! count. TLS comes from `ureq`'s rustls with the embedded webpki roots (C4),
//! so the scratch image needs no CA bundle. Every call carries the token and
//! the three headers GitHub asks for (task 08 step 1).
//!
//! The shapes below were recorded live on 2026-11-29 (C13, `gh api`, GET
//! only) and are kept, anonymized, in `tests/fixtures/github/`. Two fixture
//! adaptations were forced by the upstream world and are recorded in the
//! relay ledger: no real `agent-remainder` issue exists anywhere, so one
//! recorded `agent-held` item carries the swapped label, and no issue has two
//! precheck marker comments, so `comments-precheck.json` composes three real
//! recorded comments (the blocked marker of one issue, an ordinary comment of
//! another, the ready marker of a third).
//!
//! - `GET /repos/{repo}/issues`: an array of issue objects, pull requests
//!   included — a pull request is an item with a `pull_request` key, which
//!   `list_issues` drops. The tool reads `number`, `title`, `labels[].name`
//!   and the presence of `pull_request`.
//! - `GET /repos/{repo}/issues/{issue}`: one such object.
//! - `GET /repos/{repo}/issues/{issue}/comments?per_page=100&page=N`: an
//!   array of comment objects, oldest first; the tool reads `body`.
//! - `GET /search/issues?q=`: `{total_count, …}`; the tool reads only
//!   `total_count` (C10's `held_count`).

use serde::Deserialize;
use serde_json::Value;

use super::{Upstream, UpstreamError, encode_segment, shape_error};

pub const GITHUB_API: &str = "https://api.github.com";
pub const ROUTE_ISSUES: &str = "GET /repos/{repo}/issues";
pub const ROUTE_ISSUE: &str = "GET /repos/{repo}/issues/{issue}";
pub const ROUTE_COMMENTS: &str = "GET /repos/{repo}/issues/{issue}/comments";
pub const ROUTE_SEARCH: &str = "GET /search/issues";

/// One issue (or pull request) of the issues list. Every field the tool
/// reads is required (C9); everything else the route sends is ignored.
#[derive(Clone, Debug, Deserialize)]
pub struct IssueRow {
    pub number: i64,
    pub title: String,
    pub labels: Vec<IssueLabel>,
    /// An object exactly when the item is a pull request (the issues
    /// endpoint lists both); `list_issues` drops those items.
    #[serde(default)]
    pub pull_request: Option<Value>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct IssueLabel {
    pub name: String,
}

/// One issue's labels, from `GET /repos/{repo}/issues/{issue}` —
/// `get_precheck`'s `label` is the current `precheck-*` one (C10).
#[derive(Clone, Debug, Deserialize)]
pub struct IssueDetail {
    pub labels: Vec<IssueLabel>,
}

/// One comment of the comments list. GitHub lists comments oldest first, so
/// the newest precheck marker is the last one whose body parses.
#[derive(Clone, Debug, Deserialize)]
pub struct CommentRow {
    pub body: String,
}

/// The search answer, reduced to the one field `held_count` reads (C10).
#[derive(Clone, Debug, Deserialize)]
pub struct SearchCount {
    pub total_count: i64,
}

pub fn parse_issue_rows(body: &str) -> Result<Vec<IssueRow>, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_ISSUES, &error))
}

pub fn parse_issue_detail(body: &str) -> Result<IssueDetail, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_ISSUE, &error))
}

pub fn parse_comments(body: &str) -> Result<Vec<CommentRow>, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_COMMENTS, &error))
}

pub fn parse_search_count(body: &str) -> Result<SearchCount, UpstreamError> {
    serde_json::from_str(body).map_err(|error| shape_error(ROUTE_SEARCH, &error))
}

/// The GitHub routes these tools read, as a trait so a test's stub can serve
/// the fixture files — no test reaches the network.
pub trait GithubApi {
    /// GET `/repos/{repo}/issues` with the tool's query pairs (`state`,
    /// `labels`, `per_page`).
    fn issues(&self, repo: &str, query: &[(&str, String)])
    -> Result<(u16, String), UpstreamError>;
    /// GET `/repos/{repo}/issues/{issue}`.
    fn issue(&self, repo: &str, issue: i64) -> Result<(u16, String), UpstreamError>;
    /// GET `/repos/{repo}/issues/{issue}/comments?per_page=100&page=N`.
    fn comments(&self, repo: &str, issue: i64, page: u32)
    -> Result<(u16, String), UpstreamError>;
    /// GET `/search/issues?q=`.
    fn search(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError>;
}

/// The real client. Holds the GitHub token; `Debug` is not derived, so no log
/// line can carry it (C5).
pub struct Github {
    upstream: Upstream,
    base: String,
    token: String,
}

impl Github {
    pub fn new(token: &str) -> Self {
        Self::with_base(GITHUB_API, token)
    }

    /// A client against another base — the TLS test's loopback stub.
    pub fn with_base(base: &str, token: &str) -> Self {
        Self {
            upstream: Upstream::new(),
            base: base.trim_end_matches('/').to_string(),
            token: token.to_string(),
        }
    }

    /// The headers every call carries (task 08 step 1).
    fn headers(&self) -> [(&'static str, String); 4] {
        [
            ("Authorization", format!("Bearer {}", self.token)),
            ("Accept", "application/vnd.github+json".to_string()),
            ("X-GitHub-Api-Version", "2022-11-28".to_string()),
            ("User-Agent", "factory-mcp".to_string()),
        ]
    }
}

/// `owner/name` as a URL path: each segment percent-encoded, the slash kept
/// (C6 — the repo was validated before any URL is built).
fn repo_path(repo: &str) -> String {
    let (owner, name) = repo.split_once('/').expect("a validated owner/name repo");
    format!("{}/{}", encode_segment(owner), encode_segment(name))
}

impl GithubApi for Github {
    fn issues(
        &self,
        repo: &str,
        query: &[(&str, String)],
    ) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/repos/{}/issues", self.base, repo_path(repo));
        self.upstream.get_with(ROUTE_ISSUES, &url, query, &self.headers())
    }

    fn issue(&self, repo: &str, issue: i64) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/repos/{}/issues/{issue}", self.base, repo_path(repo));
        self.upstream.get_with(ROUTE_ISSUE, &url, &[], &self.headers())
    }

    fn comments(
        &self,
        repo: &str,
        issue: i64,
        page: u32,
    ) -> Result<(u16, String), UpstreamError> {
        let url = format!("{}/repos/{}/issues/{issue}/comments", self.base, repo_path(repo));
        self.upstream.get_with(
            ROUTE_COMMENTS,
            &url,
            &[("per_page", "100".to_string()), ("page", page.to_string())],
            &self.headers(),
        )
    }

    fn search(&self, query: &[(&str, String)]) -> Result<(u16, String), UpstreamError> {
        self.upstream.get_with(
            ROUTE_SEARCH,
            &format!("{}/search/issues", self.base),
            query,
            &self.headers(),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::upstream::UpstreamErrorKind;
    use std::io::{BufRead, BufReader, Read, Write};
    use std::net::TcpListener;

    /// A one-request plain-HTTP stub: it records the request's head and
    /// answers `body`.
    fn head_stub(body: &'static str) -> (String, std::thread::JoinHandle<String>) {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("addr").port();
        let handle = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().expect("accept");
            let mut head = String::new();
            let mut reader = BufReader::new(conn.try_clone().expect("clone"));
            loop {
                let mut line = String::new();
                reader.read_line(&mut line).expect("a header line");
                let done = line.trim().is_empty();
                head.push_str(&line);
                if done {
                    break;
                }
            }
            conn.write_all(
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\
                     Content-Type: application/json\r\n\r\n{body}",
                    body.len()
                )
                .as_bytes(),
            )
            .expect("write");
            head
        });
        (format!("http://127.0.0.1:{port}"), handle)
    }

    /// Task 08 step 1: every call carries the token, the GitHub Accept and
    /// API-version headers and the generic User-Agent — watched on the wire,
    /// since the trait stubs see none of them.
    #[test]
    fn every_call_carries_the_four_headers() {
        let (base, handle) = head_stub("[]");
        let github = Github::with_base(&base, "the-github-token");
        let (status, _) = github
            .issues("owner/repo-a", &[("state", "open".to_string())])
            .expect("the stub answers");
        assert_eq!(status, 200);
        let head = handle.join().expect("the stub read one request");
        assert!(
            head.starts_with("GET /repos/owner/repo-a/issues?state=open HTTP/1.1"),
            "{head}"
        );
        let lower = head.to_lowercase();
        assert!(lower.contains("authorization: bearer the-github-token"), "{head}");
        assert!(lower.contains("accept: application/vnd.github+json"), "{head}");
        assert!(lower.contains("x-github-api-version: 2022-11-28"), "{head}");
        assert!(lower.contains("user-agent: factory-mcp"), "{head}");
    }

    /// Task 08 step 1: the agent speaks TLS. A plain-TCP loopback stub
    /// answers the ClientHello with junk, and rustls itself rejects it —
    /// which only a build with the rustls feature can reach. (Without it,
    /// ureq refuses the `https` request without any TLS bytes and the detail
    /// would not be rustls's.) Nothing here leaves the loopback interface.
    #[test]
    fn the_agent_is_built_with_tls() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("addr").port();
        let stub = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().expect("accept");
            let mut hello = [0u8; 1024];
            let _ = conn.read(&mut hello).expect("the ClientHello");
            conn.write_all(b"not a tls server at all, plain text bytes")
                .expect("write junk");
        });
        let github = Github::with_base(&format!("https://127.0.0.1:{port}"), "t");
        let error = github.issue("owner/repo-a", 1).expect_err("the handshake fails");
        stub.join().expect("the stub read the hello");
        let message = error.tool_error().message;
        assert!(
            message.contains("received corrupt message"),
            "rustls itself rejected the junk — only a TLS build gets this far: {message}"
        );
        // A refused TCP connection fails before any TLS byte, with a
        // different detail — so the assertion above cannot pass vacuously.
        let refused = Github::with_base("https://127.0.0.1:1", "t")
            .issue("owner/repo-a", 1)
            .expect_err("refused");
        let message = refused.tool_error().message;
        assert!(!message.contains("corrupt message"), "no TLS bytes were exchanged: {message}");
    }

    /// The recorded shapes (task 08 step 2) parse, with the pull request
    /// told apart by its `pull_request` key.
    #[test]
    fn the_recorded_shapes_parse() {
        let rows = parse_issue_rows(include_str!("../../tests/fixtures/github/issues-list.json"))
            .expect("the recorded shape parses");
        assert_eq!(rows.len(), 5);
        assert_eq!(rows[0].number, 306);
        assert!(rows[0].pull_request.is_some(), "the pull request carries the key");
        for row in &rows[1..] {
            assert!(row.pull_request.is_none(), "issue {} has no pull_request key", row.number);
        }
        let held = rows.iter().find(|row| row.number == 304).expect("the held issue");
        assert!(held.labels.iter().any(|label| label.name == "agent-held"));
        let remainder = rows.iter().find(|row| row.number == 301).expect("the remainder issue");
        assert!(remainder.labels.iter().any(|label| label.name == "agent-remainder"));

        let comments =
            parse_comments(include_str!("../../tests/fixtures/github/comments-precheck.json"))
                .expect("the recorded shape parses");
        assert_eq!(comments.len(), 3);
        assert!(comments[0].body.starts_with("<!-- fabro:precheck "));

        let none = parse_comments(include_str!("../../tests/fixtures/github/comments-none.json"))
            .expect("the recorded shape parses");
        assert_eq!(none.len(), 2);

        let search =
            parse_search_count(include_str!("../../tests/fixtures/github/search-count.json"))
                .expect("the recorded shape parses");
        assert_eq!(search.total_count, 16);
    }

    #[test]
    fn a_row_missing_a_read_field_names_it() {
        let error = parse_issue_rows(r#"[{"number": 1, "title": "t"}]"#)
            .expect_err("labels is required");
        assert!(matches!(error.kind, UpstreamErrorKind::MissingField(ref f) if f == "labels"));
        let message = error.tool_error().message;
        assert!(message.contains("GET /repos/{repo}/issues"), "{message}");
        assert!(message.contains("labels"), "{message}");
        let error = parse_search_count(r#"{"items": []}"#).expect_err("total_count is required");
        assert!(matches!(error.kind, UpstreamErrorKind::MissingField(ref f) if f == "total_count"));
    }
}
