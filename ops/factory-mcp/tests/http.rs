//! Task 02 step 8: integration tests over HTTP against the real router on
//! 127.0.0.1:0 — auth (C5), `/health`, the eleven tools, one `bad_argument` per
//! C6 rule through `tools/call`, the `healthcheck` subcommand's probe (C4) and
//! the no-token-in-logs rule (C5).

use std::io::Read;
use std::net::TcpStream;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use factory_mcp::config::Config;
use serde_json::{Value, json};

const TOKEN: &str = "test-token-0123456789abcdef";
const FABRO_TOKEN: &str = "test-fabro-token";

/// A valid run_id (26 Crockford base32 characters).
const RUN_ID: &str = "0123456789ABCDEFGHJKMNPQTV";

const TOOLS: [&str; 11] = [
    "get_factory_map",
    "list_runs",
    "get_run",
    "get_run_routing",
    "get_scorecard",
    "get_queue",
    "get_pools",
    "get_scheduler",
    "get_precheck",
    "cancel_run",
    "set_pool_drain",
];

fn test_config() -> Config {
    Config {
        token: TOKEN.to_string(),
        fabro_token: FABRO_TOKEN.to_string(),
        port: 0,
        read_only: false,
        fabro_url: "http://127.0.0.1:1/api/v1".to_string(),
        scheduler_url: "http://127.0.0.1:1".to_string(),
    }
}

/// Serve the real router on an ephemeral port in a background thread.
fn spawn_server() -> String {
    spawn_server_with(test_config())
}

/// [`spawn_server`] with a caller-chosen config (the read-only test flips
/// `FACTORY_MCP_READONLY`'s parsed value).
fn spawn_server_with(config: Config) -> String {
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let runtime = tokio::runtime::Runtime::new().expect("runtime");
        runtime.block_on(async move {
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.expect("bind");
            tx.send(listener.local_addr().expect("local addr")).expect("send addr");
            axum::serve(listener, factory_mcp::build_router(config)).await.expect("serve");
        });
    });
    format!("http://{}", rx.recv().expect("addr"))
}

/// One HTTP answer, with the headers the tests read.
struct Reply {
    status: u16,
    session: Option<String>,
    www_authenticate: Option<String>,
    body: String,
}

impl Reply {
    /// The JSON-RPC messages in the body: plain JSON, or the `data:` lines of an
    /// SSE stream.
    fn messages(&self) -> Vec<Value> {
        let text = self.body.trim();
        if text.is_empty() {
            return Vec::new();
        }
        if text.starts_with('{') {
            return vec![serde_json::from_str(text).expect("json body")];
        }
        text.lines()
            .filter_map(|line| line.strip_prefix("data:"))
            .filter_map(|data| serde_json::from_str(data.trim()).ok())
            .collect()
    }
}

/// A minimal streamable-HTTP MCP client.
struct Mcp {
    agent: ureq::Agent,
    base: String,
    token: Option<String>,
    session: Option<String>,
    protocol: String,
    next_id: i64,
}

impl Mcp {
    fn new(base: &str, token: Option<&str>) -> Self {
        let config = ureq::Agent::config_builder().http_status_as_error(false).build();
        Self {
            agent: config.into(),
            base: base.to_string(),
            token: token.map(str::to_string),
            session: None,
            protocol: "2025-06-18".to_string(),
            next_id: 0,
        }
    }

    fn post(&mut self, body: &Value) -> Reply {
        let mut request = self
            .agent
            .post(&format!("{}/mcp", self.base))
            .header("Content-Type", "application/json")
            .header("Accept", "application/json, text/event-stream");
        if let Some(token) = &self.token {
            request = request.header("Authorization", &format!("Bearer {token}"));
        }
        if let Some(session) = &self.session {
            request = request
                .header("mcp-session-id", session)
                .header("MCP-Protocol-Version", &self.protocol);
        }
        let response = request.send_json(body).expect("send");
        let status = response.status().as_u16();
        let header = |name: &str| {
            response.headers().get(name).and_then(|v| v.to_str().ok()).map(str::to_string)
        };
        let session = header("mcp-session-id");
        let www_authenticate = header("www-authenticate");
        let body = response.into_body().read_to_string().unwrap_or_default();
        Reply { status, session, www_authenticate, body }
    }

    fn rpc(&mut self, method: &str, params: Value) -> Value {
        self.next_id += 1;
        let reply =
            self.post(&json!({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params}));
        assert_eq!(reply.status, 200, "{method}: {}", reply.body);
        if let Some(session) = &reply.session {
            self.session = Some(session.clone());
        }
        reply
            .messages()
            .into_iter()
            .find(|message| message.get("id").is_some())
            .unwrap_or_else(|| panic!("{method}: a response message in {}", reply.body))
    }

    fn initialize(&mut self) -> Value {
        let response = self.rpc(
            "initialize",
            json!({
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "factory-mcp-test", "version": "0"}
            }),
        );
        if let Some(version) =
            response.pointer("/result/protocolVersion").and_then(Value::as_str)
        {
            self.protocol = version.to_string();
        }
        let reply = self.post(&json!({"jsonrpc": "2.0", "method": "notifications/initialized"}));
        assert!(
            reply.status == 202 || reply.status == 200,
            "initialized: {} {}",
            reply.status,
            reply.body
        );
        response
    }

    /// One `tools/call`, returning the result object.
    fn call(&mut self, tool: &str, arguments: Value) -> Value {
        let response = self.rpc("tools/call", json!({"name": tool, "arguments": arguments}));
        response.get("result").cloned().unwrap_or_else(|| panic!("{tool}: a result: {response}"))
    }
}

/// The `error` code of an `is_error` result.
fn error_code(result: &Value) -> String {
    assert_eq!(result["isError"].as_bool(), Some(true), "is_error: {result}");
    let text = result["content"][0]["text"].as_str().expect("text content");
    let body: Value = serde_json::from_str(text).expect("the C9 error object");
    body["error"].as_str().expect("an error code").to_string()
}

#[test]
fn a_request_without_a_token_is_401_with_www_authenticate_and_an_empty_body() {
    let base = spawn_server();
    let init = json!({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "t", "version": "0"}}
    });
    for token in [None, Some("the-wrong-token")] {
        let mut mcp = Mcp::new(&base, token);
        let reply = mcp.post(&init);
        assert_eq!(reply.status, 401, "token: {token:?}");
        assert_eq!(reply.www_authenticate.as_deref(), Some("Bearer"));
        assert!(reply.body.is_empty(), "an empty body, got: {}", reply.body);
    }
}

#[test]
fn the_right_token_initializes() {
    let base = spawn_server();
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    let response = mcp.initialize();
    assert_eq!(response["result"]["serverInfo"]["name"].as_str(), Some("factory-mcp"));
    assert!(response["result"]["protocolVersion"].is_string());
    // Claude Code skips tools/list for a server that does not declare `tools`:
    // it connects and contributes zero tools.
    assert!(
        response["result"]["capabilities"]["tools"].is_object(),
        "initialize must declare capabilities.tools: {response}"
    );
}

#[test]
fn health_needs_no_token_and_answers_exactly_status_and_version() {
    let base = spawn_server();
    let config = ureq::Agent::config_builder().http_status_as_error(false).build();
    let agent: ureq::Agent = config.into();
    let response = agent.get(&format!("{base}/health")).call().expect("GET /health");
    assert_eq!(response.status().as_u16(), 200);
    let body: Value =
        serde_json::from_str(&response.into_body().read_to_string().expect("body")).expect("json");
    let object = body.as_object().expect("an object");
    assert_eq!(object.len(), 2, "exactly two keys: {body}");
    assert_eq!(body["status"].as_str(), Some("ok"));
    assert_eq!(body["version"].as_str(), Some(env!("CARGO_PKG_VERSION")));
}

#[test]
fn every_other_path_is_404() {
    let base = spawn_server();
    let config = ureq::Agent::config_builder().http_status_as_error(false).build();
    let agent: ureq::Agent = config.into();
    for path in ["/", "/nope", "/mcp/extra"] {
        let response = agent.get(&format!("{base}{path}")).call().expect("GET");
        assert_eq!(response.status().as_u16(), 404, "{path}");
    }
}

#[test]
fn tools_list_is_exactly_the_eleven_names() {
    let base = spawn_server();
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    mcp.initialize();
    let response = mcp.rpc("tools/list", json!({}));
    let mut names: Vec<&str> = response["result"]["tools"]
        .as_array()
        .expect("tools")
        .iter()
        .map(|tool| tool["name"].as_str().expect("a name"))
        .collect();
    names.sort_unstable();
    let mut expected = TOOLS.to_vec();
    expected.sort_unstable();
    assert_eq!(names, expected);
    for tool in response["result"]["tools"].as_array().expect("tools") {
        assert!(tool["description"].is_string(), "{} has a description", tool["name"]);
        assert!(tool["inputSchema"].is_object(), "{} has an input schema", tool["name"]);
    }
}

/// Step 8: one `bad_argument` per C6 rule, through `tools/call` — plus the C10
/// cross-field rules.
#[test]
fn one_bad_argument_per_input_rule() {
    let base = spawn_server();
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    mcp.initialize();
    let since = "2026-11-01";
    let cases: Vec<(&str, Value, &str)> = vec![
        // C6 run_id
        ("get_run", json!({"run_id": "not-a-run-id"}), "run_id"),
        ("get_run", json!({"run_id": format!("{RUN_ID}x")}), "run_id"),
        ("cancel_run", json!({"run_id": "0123456789ABCDEFGHJKMNPQTI"}), "run_id"),
        // C6 repo
        ("list_runs", json!({"since": since, "repo": "no-slash"}), "repo"),
        ("list_runs", json!({"since": since, "repo": "owner/.."}), "repo"),
        ("get_scorecard", json!({"repo": "owner/.."}), "repo"),
        // C6 issue, pr
        ("list_runs", json!({"since": since, "issue": 0}), "issue"),
        ("list_runs", json!({"since": since, "pr": 1000000001_i64}), "pr"),
        ("list_runs", json!({"since": since, "issue": "12"}), "issue"),
        // C6 since, until, from, to
        ("list_runs", json!({"since": "last Tuesday"}), "since"),
        ("list_runs", json!({}), "since"),
        ("list_runs", json!({"since": since, "until": "2026-13-01"}), "until"),
        ("get_scorecard", json!({"from": "yesterday"}), "from"),
        // C6 workflow
        ("list_runs", json!({"since": since, "workflow": "Backlog!"}), "workflow"),
        // C6 outcome
        ("list_runs", json!({"since": since, "outcome": "ok"}), "outcome"),
        // C6 cursor
        ("list_runs", json!({"since": since, "cursor": "yesterday"}), "cursor"),
        // C6 pool
        ("set_pool_drain", json!({"pool": "", "drained": true}), "pool"),
        ("set_pool_drain", json!({"pool": "coders-a"}), "drained"),
        // C6 section
        ("get_factory_map", json!({"section": "everything"}), "section"),
        // C6 limit, hours
        ("list_runs", json!({"since": since, "limit": 51}), "limit"),
        ("get_run_routing", json!({"run_id": RUN_ID, "limit": 0}), "limit"),
        ("get_pools", json!({"hours": 169}), "hours"),
        // C10 cross-field rules
        ("get_factory_map", json!({"term": "Run"}), "term"),
        // An argument the schema does not name (task 12's review)
        ("get_precheck", json!({"repo": "owner/repo-a", "issue": 5}), "no arguments"),
        ("list_runs", json!({"since": since, "kind": "failed"}), "outcome"),
        ("get_scorecard", json!({"repo": "owner/repo-a", "by_workflow": true}), "by_workflow"),
    ];
    for (tool, arguments, names) in cases {
        let result = mcp.call(tool, arguments.clone());
        assert_eq!(error_code(&result), "bad_argument", "{tool} {arguments}");
        let text = result["content"][0]["text"].as_str().expect("text");
        assert!(text.contains(names), "{tool} {arguments}: the message names {names}: {text}");
    }
}

/// get_factory_map (task 04) through the rmcp router: a real result, never
/// the placeholder, for the section list and one term in full.
#[test]
fn get_factory_map_answers_over_http() {
    let base = spawn_server();
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    mcp.initialize();

    let result = mcp.call("get_factory_map", json!({}));
    assert_eq!(result["isError"].as_bool(), Some(false), "{result}");
    let text = result["content"][0]["text"].as_str().expect("text");
    let body: Value = serde_json::from_str(text).expect("compact JSON");
    let names: Vec<&str> = body["sections"]
        .as_array()
        .expect("sections")
        .iter()
        .map(|item| item["name"].as_str().expect("name"))
        .collect();
    assert_eq!(names, ["packages", "labels", "terms", "adrs"]);

    let result = mcp.call("get_factory_map", json!({"section": "terms", "term": "run"}));
    assert_eq!(result["isError"].as_bool(), Some(false), "{result}");
    let text = result["content"][0]["text"].as_str().expect("text");
    let body: Value = serde_json::from_str(text).expect("compact JSON");
    assert_eq!(body["name"].as_str(), Some("Run"), "case-insensitive");

    let result = mcp.call("get_factory_map", json!({"section": "terms", "term": "No Such Term"}));
    assert_eq!(error_code(&result), "not_found");
}

/// list_runs and get_run (tasks 05 and 06) through the rmcp router: wired to
/// the upstream clients, so with nothing at the configured URLs they answer
/// `upstream_unavailable`, never the not-built placeholder. `get_run`'s
/// scheduler failure is a transport one, so C9's degradation hands it to
/// fabro — which is down too, and is the route the error names. The four
/// scheduler tools (task 07) answer the same way, each naming its first
/// route, as does `get_precheck`'s calibration form (task 08) and the two
/// writes (task 09): `cancel_run` names the pool lookup, `set_pool_drain`
/// the membership read of `/health`.
#[test]
fn the_built_tools_are_wired_to_their_upstreams() {
    let base = spawn_server();
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    mcp.initialize();
    for (tool, arguments, route) in [
        ("list_runs", json!({"since": "2026-11-01"}), "GET /api/history"),
        ("get_run", json!({"run_id": RUN_ID}), "GET /runs/{id}"),
        ("get_run_routing", json!({"run_id": RUN_ID}), "GET /runs/{id}/events"),
        ("get_queue", json!({}), "GET /api/queue"),
        ("get_pools", json!({"hours": 24}), "GET /api/pools"),
        ("get_scheduler", json!({}), "GET /health"),
        ("get_scorecard", json!({"from": "2026-11-01"}), "GET /api/scorecard"),
        (
            "get_scorecard",
            json!({"from": "2026-11-01", "by_workflow": true}),
            "GET /api/scorecard/workflows",
        ),
        ("get_precheck", json!({}), "GET /api/background/calibration"),
        ("cancel_run", json!({"run_id": RUN_ID}), "GET /api/pools"),
        ("set_pool_drain", json!({"pool": "coders-a", "drained": true}), "GET /health"),
    ] {
        let result = mcp.call(tool, arguments.clone());
        let text = result["content"][0]["text"].as_str().expect("text");
        assert_eq!(error_code(&result), "upstream_unavailable", "{tool}: {text}");
        assert!(!text.contains("not built yet"), "{tool} is built: {text}");
        assert!(text.contains(route), "{tool} names the route {route}: {text}");
    }
}

/// Task 09 (C10 step 1 of each write, C7): with the read-only switch on,
/// both writes answer `read_only` before any upstream request — the
/// scheduler URL is dead, so an answer that reached the upstream would be
/// `upstream_unavailable`, which is exactly what a broken plumbing of
/// `Config::read_only` would produce. The switch gates the writes only: a
/// read still tries its upstream.
#[test]
fn the_read_only_switch_stops_the_writes_before_any_upstream() {
    let base = spawn_server_with(Config { read_only: true, ..test_config() });
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    mcp.initialize();
    for (tool, arguments) in [
        ("cancel_run", json!({"run_id": RUN_ID})),
        ("set_pool_drain", json!({"pool": "coders-a", "drained": true})),
    ] {
        let result = mcp.call(tool, arguments.clone());
        let text = result["content"][0]["text"].as_str().expect("text");
        assert_eq!(error_code(&result), "read_only", "{tool} {arguments}: {text}");
        assert!(text.contains("FACTORY_MCP_READONLY"), "{tool}: {text}");
    }
    let result = mcp.call("get_queue", json!({}));
    assert_eq!(
        error_code(&result),
        "upstream_unavailable",
        "the switch gates the writes only"
    );
}

/// Step 6: the healthcheck probe against a server bound to an ephemeral port.
#[test]
fn healthcheck_probes_the_local_health_route() {
    let base = spawn_server();
    let port: u16 = base.rsplit(':').next().expect("port").parse().expect("port");
    assert!(factory_mcp::healthcheck(port));
    // A port nothing listens on.
    let closed = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
    let closed_port = closed.local_addr().expect("addr").port();
    drop(closed);
    assert!(!factory_mcp::healthcheck(closed_port));
}

/// Step 6: the `healthcheck` subcommand itself — C4's exit codes, and the port
/// from `FACTORY_MCP_PORT` — needs no secrets, as the compose healthcheck runs it.
#[test]
fn the_healthcheck_subcommand_exits_zero_only_on_a_live_server() {
    let healthcheck = |port: u16| {
        Command::new(env!("CARGO_BIN_EXE_factory-mcp"))
            .arg("healthcheck")
            .env("FACTORY_MCP_PORT", port.to_string())
            .env_remove("FACTORY_MCP_TOKEN")
            .env_remove("FABRO_API_TOKEN")
            .status()
            .expect("run factory-mcp healthcheck")
    };
    let base = spawn_server();
    let port: u16 = base.rsplit(':').next().expect("port").parse().expect("port");
    assert!(healthcheck(port).success(), "a live server: exit 0");
    let closed = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
    let closed_port = closed.local_addr().expect("addr").port();
    drop(closed);
    assert_eq!(healthcheck(closed_port).code(), Some(1), "nothing listens: exit 1");
}

/// Step 8: after calls made with the token, no captured log line contains it
/// (C5). This one drives the real binary, because the log goes to its stderr.
#[test]
fn no_log_line_contains_a_token() {
    let probe = std::net::TcpListener::bind("127.0.0.1:0").expect("bind");
    let port = probe.local_addr().expect("addr").port();
    drop(probe);
    // The upstreams are a dead loopback port, never the defaults: those are the
    // live host's LAN addresses (M10), and a test that reaches them passes or
    // fails on what the factory is doing today.
    let child = Command::new(env!("CARGO_BIN_EXE_factory-mcp"))
        .arg("serve")
        .env("FACTORY_MCP_TOKEN", TOKEN)
        .env("FABRO_API_TOKEN", FABRO_TOKEN)
        .env("FACTORY_MCP_PORT", port.to_string())
        .env("FACTORY_MCP_FABRO_URL", "http://127.0.0.1:1/api/v1")
        .env("FACTORY_MCP_SCHEDULER_URL", "http://127.0.0.1:1")
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .expect("spawn factory-mcp serve");
    // Killed on every exit, a failed assertion's too: an orphaned server holds
    // the test runner's output open and `cargo test` never returns.
    let mut child = KillOnDrop(child);
    let deadline = Instant::now() + Duration::from_secs(10);
    while TcpStream::connect(("127.0.0.1", port)).is_err() {
        assert!(Instant::now() < deadline, "the server did not start");
        std::thread::sleep(Duration::from_millis(50));
    }
    let base = format!("http://127.0.0.1:{port}");
    let mut mcp = Mcp::new(&base, Some(TOKEN));
    mcp.initialize();
    let result = mcp.call("get_queue", json!({}));
    assert_eq!(error_code(&result), "upstream_unavailable");
    // An unauthorized call with a wrong token must not leak that one either.
    let mut wrong = Mcp::new(&base, Some("a-wrong-token-sent-by-a-client"));
    let reply = wrong.post(&json!({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}));
    assert_eq!(reply.status, 401);
    child.0.kill().expect("kill");
    let mut stderr = String::new();
    child
        .0
        .stderr
        .take()
        .expect("stderr")
        .read_to_string(&mut stderr)
        .expect("read stderr");
    let _ = child.0.wait();
    assert!(stderr.contains("tool=get_queue"), "the call was logged: {stderr}");
    assert!(stderr.contains("outcome=upstream_unavailable"), "{stderr}");
    for secret in [TOKEN, FABRO_TOKEN, "a-wrong-token-sent-by-a-client"] {
        assert!(!stderr.contains(secret), "a log line contains a token: {stderr}");
    }
}

/// A child process killed when the guard drops.
struct KillOnDrop(std::process::Child);

impl Drop for KillOnDrop {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}
