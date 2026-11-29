//! The one blocking HTTP client (C4): a `ureq` agent with a 10 s timeout, whose
//! rustls carries the embedded webpki roots so the image needs no CA bundle.
//! Every call runs in `tokio::task::spawn_blocking` — the tools do that.
//!
//! Errors carry the route (`"GET /api/history"`) and, for a shape error, the
//! field the response lacked. They never carry a URL with its query, a header
//! or a body (C5), so they are safe in the one tool-call log line and in a tool
//! result.

use std::time::Duration;

use serde::Deserialize;
use serde_json::Value;

use crate::result::ToolError;

pub mod fabro;
pub mod github;
pub mod scheduler;

/// Deserialize a required-but-nullable field. The `deserialize_with` (with no
/// `default`) is what makes a *missing* key the serde "missing field" error
/// while a `null` value still parses to `None` — serde would otherwise default
/// a missing `Option` silently, and C9's shape rule would die.
pub(crate) fn nullable<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: Deserialize<'de>,
{
    Option::deserialize(deserializer)
}

/// C9: each upstream call times out after 10 s. (A tool that pages also has a
/// 60 s total deadline, which that tool enforces.)
pub const CALL_TIMEOUT: Duration = Duration::from_secs(10);

/// The largest body the client reads. ureq's own default is 10 MB, and one
/// 1000-event fabro page measured up to 7.9 MB on 2026-11-29 (a run's events
/// are 5–25 MB, F9), so the default would fail `get_run_routing` on the next
/// heavier run. Nothing a tool reads comes near this bound.
pub const MAX_BODY_BYTES: u64 = 64 * 1024 * 1024;

/// The blocking client. Cheap to construct; the tools build one per call inside
/// `spawn_blocking`.
pub struct Upstream {
    agent: ureq::Agent,
}

#[derive(Debug)]
pub struct UpstreamError {
    /// The route, e.g. `GET /api/history`. Never a URL with its query.
    pub route: String,
    pub kind: UpstreamErrorKind,
}

#[derive(Debug)]
pub enum UpstreamErrorKind {
    /// A transport failure or a timeout.
    Transport(String),
    /// The route answered a status the tool does not map. The string is the
    /// route's own `detail`, when it sent one, else empty.
    Status(u16, String),
    /// The response lacks a field the tool reads (C9, *Upstream shape*).
    MissingField(String),
    /// The body was not JSON.
    InvalidJson,
}

impl UpstreamError {
    fn new(route: &str, kind: UpstreamErrorKind) -> Self {
        Self { route: route.to_string(), kind }
    }

    /// The C9 shape error for one field, for a tool that checks a loose
    /// `Value` itself rather than through a serde struct.
    pub fn missing_field(route: &str, field: &str) -> Self {
        Self::new(route, UpstreamErrorKind::MissingField(field.to_string()))
    }

    fn transport(route: &str, error: &ureq::Error) -> Self {
        // Several variants' Display can name the request URI. Keep only details
        // that cannot (C5).
        let detail = match error {
            ureq::Error::Timeout(_) => format!("timed out after {} s", CALL_TIMEOUT.as_secs()),
            ureq::Error::HostNotFound => "host not found".to_string(),
            ureq::Error::ConnectionFailed => "connection failed".to_string(),
            // A TLS handshake failure arrives here too (ureq wraps the
            // rustls error in `Io`); the rustls message names no URI (C5).
            ureq::Error::Io(io) => format!("io error ({io})"),
            _ => "request failed".to_string(),
        };
        Self::new(route, UpstreamErrorKind::Transport(detail))
    }

    /// C9: every upstream failure is `upstream_unavailable`, and the message
    /// names the route and, for a shape error, the field.
    pub fn tool_error(&self) -> ToolError {
        let message = match &self.kind {
            UpstreamErrorKind::Transport(detail) => {
                format!("{} failed: {detail}; check that the upstream is up", self.route)
            }
            UpstreamErrorKind::Status(status, detail) if detail.is_empty() => {
                format!("{} answered {status}; check the upstream", self.route)
            }
            UpstreamErrorKind::Status(status, detail) => {
                format!("{} answered {status}: {detail}", self.route)
            }
            UpstreamErrorKind::MissingField(field) => format!(
                "{} answered without the field '{field}'; the upstream's shape changed",
                self.route
            ),
            UpstreamErrorKind::InvalidJson => {
                format!("{} answered invalid JSON; the upstream's shape changed", self.route)
            }
        };
        ToolError::upstream_unavailable(message)
    }
}

impl Upstream {
    pub fn new() -> Self {
        let config = ureq::Agent::config_builder()
            .timeout_global(Some(CALL_TIMEOUT))
            .http_status_as_error(false)
            .build();
        Self { agent: config.into() }
    }

    /// GET `url` and read the body. Only a transport failure or timeout is the
    /// `Err`; every HTTP status is `Ok((status, body))` for the tool to map
    /// (C10). `url` is built by the caller from a configured base plus encoded
    /// path segments; it is never copied into an error.
    pub fn get(
        &self,
        route: &str,
        url: &str,
        bearer: Option<&str>,
    ) -> Result<(u16, String), UpstreamError> {
        let mut request = self.agent.get(url);
        if let Some(token) = bearer {
            request = request.header("Authorization", &format!("Bearer {token}"));
        }
        Self::finish(route, request.call())
    }

    /// GET `url` with query pairs the client itself encodes (task 05: query
    /// strings are built with the client's encoder, never with `format!`).
    /// Same status contract as `get`.
    pub fn get_query(
        &self,
        route: &str,
        url: &str,
        query: &[(&str, String)],
        bearer: Option<&str>,
    ) -> Result<(u16, String), UpstreamError> {
        let mut request = self.agent.get(url);
        if let Some(token) = bearer {
            request = request.header("Authorization", &format!("Bearer {token}"));
        }
        for (key, value) in query {
            request = request.query(key, value);
        }
        Self::finish(route, request.call())
    }

    /// GET `url` with query pairs and arbitrary headers (task 08: the GitHub
    /// client sends its Accept, API version, User-Agent and Authorization).
    /// Same status contract as `get`; a header value never reaches an error
    /// (C5).
    pub fn get_with(
        &self,
        route: &str,
        url: &str,
        query: &[(&str, String)],
        headers: &[(&str, String)],
    ) -> Result<(u16, String), UpstreamError> {
        let mut request = self.agent.get(url);
        for (name, value) in headers {
            request = request.header(*name, value);
        }
        for (key, value) in query {
            request = request.query(key, value);
        }
        Self::finish(route, request.call())
    }

    /// POST with an empty body (the scheduler's cancel and drain routes take
    /// none, F7), same contract as `get`.
    pub fn post_empty(
        &self,
        route: &str,
        url: &str,
        bearer: Option<&str>,
    ) -> Result<(u16, String), UpstreamError> {
        let mut request = self.agent.post(url);
        if let Some(token) = bearer {
            request = request.header("Authorization", &format!("Bearer {token}"));
        }
        Self::finish(route, request.send_empty())
    }

    fn finish(
        route: &str,
        response: Result<ureq::http::Response<ureq::Body>, ureq::Error>,
    ) -> Result<(u16, String), UpstreamError> {
        let response = response.map_err(|error| UpstreamError::transport(route, &error))?;
        let status = response.status().as_u16();
        let body = response
            .into_body()
            .with_config()
            .limit(MAX_BODY_BYTES)
            .read_to_string()
            .map_err(|error| UpstreamError::transport(route, &error))?;
        Ok((status, body))
    }
}

impl Default for Upstream {
    fn default() -> Self {
        Self::new()
    }
}

/// A serde failure as an `UpstreamError` (C9, *Upstream shape*): a missing
/// required field names the route and the field; anything else is
/// `InvalidJson`.
pub fn shape_error(route: &str, error: &serde_json::Error) -> UpstreamError {
    let message = error.to_string();
    if let Some(rest) = message.strip_prefix("missing field `")
        && let Some((name, _)) = rest.split_once('`')
    {
        return UpstreamError::new(route, UpstreamErrorKind::MissingField(name.to_string()));
    }
    UpstreamError::new(route, UpstreamErrorKind::InvalidJson)
}

/// The `detail` string of a JSON error body (FastAPI's `HTTPException`
/// shape), when the body carries one. The detail is the upstream's own
/// sentence, never a URL, header or request body (C5).
pub fn detail_of(body: &str) -> Option<String> {
    serde_json::from_str::<Value>(body)
        .ok()
        .and_then(|value| value.get("detail").and_then(Value::as_str).map(str::to_string))
}

/// A status the tool does not map (C9): `upstream_unavailable`, quoting the
/// route's own `detail` when it sent one.
pub fn unexpected_status(route: &str, status: u16, body: &str) -> ToolError {
    let detail = detail_of(body).unwrap_or_default();
    UpstreamError::new(route, UpstreamErrorKind::Status(status, detail)).tool_error()
}

/// Parse one response body as JSON, or `InvalidJson` naming the route.
pub fn parse_json(route: &str, body: &str) -> Result<Value, UpstreamError> {
    serde_json::from_str(body)
        .map_err(|_| UpstreamError::new(route, UpstreamErrorKind::InvalidJson))
}

/// The field a tool reads, or `MissingField` naming the route and the field
/// (C9, *Upstream shape*: a response that lacks a field the tool reads is
/// `upstream_unavailable`).
pub fn field<'a>(route: &str, value: &'a Value, name: &str) -> Result<&'a Value, UpstreamError> {
    value
        .get(name)
        .ok_or_else(|| UpstreamError::new(route, UpstreamErrorKind::MissingField(name.to_string())))
}

/// Percent-encode one URL path segment (C6): every byte outside RFC 3986's
/// unreserved set becomes `%XX`.
pub fn encode_segment(segment: &str) -> String {
    let mut out = String::with_capacity(segment.len());
    for byte in segment.bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => {
                out.push(byte as char);
            }
            _ => {
                out.push('%');
                out.push(char::from_digit(u32::from(byte >> 4), 16).expect("hex").to_ascii_uppercase());
                out.push(char::from_digit(u32::from(byte & 0xf), 16).expect("hex").to_ascii_uppercase());
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn encode_segment_escapes_everything_but_the_unreserved() {
        assert_eq!(encode_segment("coders-a"), "coders-a");
        assert_eq!(encode_segment("a b/c?d#e"), "a%20b%2Fc%3Fd%23e");
        assert_eq!(encode_segment("100%"), "100%25");
        assert_eq!(encode_segment("é"), "%C3%A9");
    }

    #[test]
    fn a_missing_field_names_the_route_and_the_field() {
        let body = json!({"runs": []});
        let error = field("GET /api/history", &body, "coverage").expect_err("missing");
        assert!(matches!(error.kind, UpstreamErrorKind::MissingField(_)));
        let tool_error = error.tool_error();
        assert_eq!(tool_error.code, crate::result::Code::UpstreamUnavailable);
        assert!(tool_error.message.contains("GET /api/history"), "{}", tool_error.message);
        assert!(tool_error.message.contains("coverage"), "{}", tool_error.message);
        assert!(field("GET /api/history", &body, "runs").is_ok());
    }

    #[test]
    fn a_transport_error_names_the_route_never_the_query() {
        let upstream = Upstream::new();
        // 127.0.0.1:1 refuses connections.
        let error = upstream
            .get("GET /api/history", "http://127.0.0.1:1/api/history?repo=owner/repo-a", None)
            .expect_err("refused");
        let message = error.tool_error().message;
        assert!(message.contains("GET /api/history"), "{message}");
        assert!(!message.contains("repo=owner"), "no query: {message}");
        assert!(!message.contains("127.0.0.1:1/api"), "no URL: {message}");
    }

    /// The encoder is the client's (task 05: never `format!`), so the tricky
    /// bytes of a real query — the comma and `+` of a cursor, the `/` of a
    /// repo, the colons of a timestamp — reach the wire percent-encoded, and
    /// the upstream's own decoding hands them back verbatim. The trait stubs
    /// the tools are tested with see the pairs before encoding; this is the
    /// one test that watches the request line.
    #[test]
    fn get_query_percent_encodes_the_values() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("addr").port();
        let server = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().expect("accept");
            let mut reader = BufReader::new(conn.try_clone().expect("clone"));
            let mut request_line = String::new();
            reader.read_line(&mut request_line).expect("request line");
            loop {
                let mut line = String::new();
                reader.read_line(&mut line).expect("header");
                if line.trim().is_empty() {
                    break;
                }
            }
            let body = "[]";
            conn.write_all(
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\
                     Content-Type: application/json\r\n\r\n{body}",
                    body.len()
                )
                .as_bytes(),
            )
            .expect("write");
            request_line
        });
        let upstream = Upstream::new();
        let query = vec![
            ("since", "2026-11-01".to_string()),
            ("until", "2026-11-28T00:00:00+00:00".to_string()),
            ("repo", "owner/repo-a".to_string()),
            (
                "cursor",
                "2026-11-27T14:05:11.172570+00:00,01J9Z8Y7X6W5V4T3S2R1Q0P9N0".to_string(),
            ),
            ("limit", "21".to_string()),
        ];
        let (status, body) = upstream
            .get_query(
                "GET /api/history",
                &format!("http://127.0.0.1:{port}/api/history"),
                &query,
                None,
            )
            .expect("the stub answers");
        assert_eq!(status, 200);
        assert_eq!(body, "[]");
        let request_line = server.join().expect("the stub read one request");
        assert!(
            request_line.starts_with(
                "GET /api/history?since=2026-11-01\
                 &until=2026-11-28T00%3A00%3A00%2B00%3A00\
                 &repo=owner%2Frepo-a\
                 &cursor=2026-11-27T14%3A05%3A11.172570%2B00%3A00%2C01J9Z8Y7X6W5V4T3S2R1Q0P9N0\
                 &limit=21 HTTP/1.1"
            ),
            "the client's encoder built the query: {request_line}"
        );
    }

    /// ureq's default 10 MB body limit would fail a heavy fabro event page;
    /// an 11 MB body must come back whole.
    #[test]
    fn a_body_over_ureqs_10_mb_default_is_read_whole() {
        use std::io::{BufRead, BufReader, Write};
        use std::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().expect("addr").port();
        let size = 11 * 1024 * 1024;
        let server = std::thread::spawn(move || {
            let (mut conn, _) = listener.accept().expect("accept");
            let mut reader = BufReader::new(conn.try_clone().expect("clone"));
            loop {
                let mut line = String::new();
                reader.read_line(&mut line).expect("header");
                if line.trim().is_empty() {
                    break;
                }
            }
            let body = format!("\"{}\"", "a".repeat(size - 2));
            conn.write_all(
                format!(
                    "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\
                     Content-Type: application/json\r\n\r\n",
                    body.len()
                )
                .as_bytes(),
            )
            .expect("write head");
            conn.write_all(body.as_bytes()).expect("write body");
        });
        let (status, body) = Upstream::new()
            .get("GET /runs/{id}/events", &format!("http://127.0.0.1:{port}/events"), None)
            .expect("an 11 MB body is under the limit");
        server.join().expect("the stub answered");
        assert_eq!(status, 200);
        assert_eq!(body.len(), size);
    }

    #[test]
    fn a_status_is_returned_for_the_tool_to_map() {
        let upstream = Upstream::new();
        let error = upstream
            .get("GET /api/history", "http://127.0.0.1:1/api/history", None)
            .expect_err("refused");
        assert!(matches!(error.kind, UpstreamErrorKind::Transport(_)));
    }
}
