//! `factory-mcp`: the Factory MCP server (ADR 0035, `docs/plans/factory-mcp/`).
//! It answers an operator's agent questions about the factory in one compact
//! tool result each, over streamable-HTTP MCP with a bearer token (C5).
//!
//! The router and the rmcp handler live here, not in `main.rs`, so the
//! integration tests drive the real server on `127.0.0.1:0`.

pub mod auth;
pub mod catalogue;
pub mod config;
pub mod inputs;
pub mod result;
pub mod tools;
pub mod upstream;

use std::sync::Arc;
use std::time::{Duration, Instant};

use axum::Json;
use axum::routing::get;
use axum::{Router, middleware};
use rmcp::handler::server::ServerHandler;
use rmcp::model::{
    CallToolRequestParams, CallToolResponse, CallToolResult, ContentBlock, Implementation,
    ListToolsResult, PaginatedRequestParams, ServerCapabilities, ServerConfig, Tool,
};
use rmcp::service::RequestContext;
use rmcp::transport::streamable_http_server::session::local::LocalSessionManager;
use rmcp::transport::streamable_http_server::{StreamableHttpServerConfig, StreamableHttpService};
use rmcp::{ErrorData, RoleServer};
use serde_json::{Value, json};

use crate::config::Config;

/// The rmcp handler. It holds the parsed configuration for the tools.
#[derive(Clone)]
struct FactoryHandler {
    config: Arc<Config>,
}

impl ServerHandler for FactoryHandler {
    fn get_info(&self) -> ServerConfig {
        // Without `tools` here, clients skip tools/list: the server connects and
        // contributes no tools.
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(Implementation::new("factory-mcp", env!("CARGO_PKG_VERSION")))
    }

    async fn list_tools(
        &self,
        _request: Option<PaginatedRequestParams>,
        _context: RequestContext<RoleServer>,
    ) -> Result<ListToolsResult, ErrorData> {
        Ok(ListToolsResult { tools: tools::all(), ..Default::default() })
    }

    fn get_tool(&self, name: &str) -> Option<Tool> {
        tools::get(name)
    }

    async fn call_tool(
        &self,
        request: CallToolRequestParams,
        _ctx: RequestContext<RoleServer>,
    ) -> Result<CallToolResponse, ErrorData> {
        let started = Instant::now();
        let name = request.name.to_string();
        let args = request.arguments.unwrap_or_default();
        // C9: a tool call never answers with a JSON-RPC error (a protocol error
        // ends the client's session); every failure is an is_error result.
        let (text, code, is_error) = match tools::call(&self.config, &name, &args).await {
            Ok(text) => (text, "ok", false),
            Err(error) => (error.text(), error.code.as_str(), true),
        };
        // C5: one line per call — tool, outcome code, result bytes, ms. Never
        // headers, bodies or upstream URLs with their query. The name is the
        // client's raw string, so only one of the eleven is logged as sent: an
        // unknown one could carry a newline and forge a second log line.
        let logged = if tools::get(&name).is_some() { name.as_str() } else { "<unknown>" };
        eprintln!(
            "factory-mcp: tool={logged} outcome={code} bytes={} ms={}",
            text.len(),
            started.elapsed().as_millis()
        );
        let content = vec![ContentBlock::text(text)];
        let result = if is_error {
            CallToolResult::error(content)
        } else {
            CallToolResult::success(content)
        };
        Ok(CallToolResponse::Complete(result))
    }
}

/// The one router (C4): `/health` open, `/mcp` behind the bearer layer (C5),
/// every other path 404.
pub fn build_router(config: Config) -> Router {
    let digest = auth::TokenDigest::new(&config.token);
    let config = Arc::new(config);
    let service = StreamableHttpService::new(
        move || Ok(FactoryHandler { config: config.clone() }),
        Arc::new(LocalSessionManager::default()),
        // The rmcp default accepts loopback Host headers only; the container is
        // reached by its LAN address. The bearer token is the gate, not Host.
        StreamableHttpServerConfig::default().disable_allowed_hosts(),
    );
    let mcp = Router::new()
        .route_service("/", service)
        .layer(middleware::from_fn_with_state(digest, auth::require_token));
    Router::new().route("/health", get(health)).nest("/mcp", mcp)
}

/// C5: no token, and exactly `{"status":"ok","version":"<crate version>"}`.
async fn health() -> Json<Value> {
    Json(json!({"status": "ok", "version": env!("CARGO_PKG_VERSION")}))
}

/// `serve` (C4): bind `0.0.0.0:<port>` and run until the process ends.
pub async fn serve(config: Config) -> std::io::Result<()> {
    // C11: the embedded catalogue is parsed once, at startup, so a corrupt
    // embed fails here rather than in the first get_factory_map call.
    if let Err(error) = catalogue::init() {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidData, error));
    }
    let port = config.port;
    let listener = tokio::net::TcpListener::bind((std::net::Ipv4Addr::UNSPECIFIED, port)).await?;
    eprintln!("factory-mcp: listening on 0.0.0.0:{port} (MCP at /mcp, health at /health)");
    axum::serve(listener, build_router(config)).await
}

/// `healthcheck` (C4): GET `http://127.0.0.1:<port>/health` with a 3 s timeout;
/// true on a 200 whose body has `status == "ok"`.
pub fn healthcheck(port: u16) -> bool {
    let config = ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(3)))
        .http_status_as_error(false)
        .build();
    let agent: ureq::Agent = config.into();
    let Ok(response) = agent.get(&format!("http://127.0.0.1:{port}/health")).call() else {
        return false;
    };
    if response.status().as_u16() != 200 {
        return false;
    }
    let Ok(body) = response.into_body().read_to_string() else {
        return false;
    };
    serde_json::from_str::<Value>(&body)
        .ok()
        .and_then(|value| value.get("status").and_then(Value::as_str).map(|s| s == "ok"))
        .unwrap_or(false)
}
