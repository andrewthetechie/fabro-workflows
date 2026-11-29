//! `factory-mcp` (ADR 0035): the subcommands (C4) — `serve` (the default) and
//! `healthcheck`.

use std::process::ExitCode;

use factory_mcp::config::{Config, DEFAULT_PORT};

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [] => serve(),
        [command] if command == "serve" => serve(),
        [command] if command == "healthcheck" => healthcheck(),
        _ => {
            eprintln!("factory-mcp: usage: factory-mcp [serve|healthcheck]");
            ExitCode::from(64)
        }
    }
}

fn serve() -> ExitCode {
    let config = match Config::from_env() {
        Ok(config) => config,
        // C5: a missing secret fails startup with exit 2, naming the variable,
        // never its value. The same exit covers every C7 configuration error.
        Err(error) => {
            eprintln!("factory-mcp: {error}");
            return ExitCode::from(2);
        }
    };
    let runtime = match tokio::runtime::Runtime::new() {
        Ok(runtime) => runtime,
        Err(error) => {
            eprintln!("factory-mcp: could not start the tokio runtime: {error}");
            return ExitCode::FAILURE;
        }
    };
    match runtime.block_on(factory_mcp::serve(config)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("factory-mcp: serve: {error}");
            ExitCode::FAILURE
        }
    }
}

/// C4: exit 0 on a 200 from the local `/health` with `status == "ok"`, else 1.
/// Only the port is read; the healthcheck needs no secrets.
fn healthcheck() -> ExitCode {
    let port = match std::env::var("FACTORY_MCP_PORT") {
        Err(_) => DEFAULT_PORT,
        Ok(value) => match value.parse::<u16>() {
            Ok(port) => port,
            Err(_) => {
                eprintln!("factory-mcp: FACTORY_MCP_PORT must be a port number");
                return ExitCode::FAILURE;
            }
        },
    };
    if factory_mcp::healthcheck(port) { ExitCode::SUCCESS } else { ExitCode::FAILURE }
}
