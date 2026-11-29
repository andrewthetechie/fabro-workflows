//! `list_runs` (C10): finished runs from the scheduler's Run history
//! (`/api/history`, C1). Built in task 05.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::{COVERAGE, not_built};

pub const NAME: &str = "list_runs";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "since": {
                "type": "string",
                "description": "First finished_at to include: YYYY-MM-DD or RFC 3339, UTC when no zone."
            },
            "until": {
                "type": "string",
                "description": "Last finished_at, exclusive: YYYY-MM-DD or RFC 3339."
            },
            "repo": {"type": "string", "description": "One repository, owner/name."},
            "workflow": {"type": "string", "description": "One workflow package name, e.g. backlog."},
            "outcome": {
                "type": "string",
                "enum": ["succeeded", "failed", "dead", "lost"],
                "description": "The Run outcome."
            },
            "issue": {"type": "integer", "minimum": 1, "maximum": 1000000000, "description": "One issue number."},
            "pr": {"type": "integer", "minimum": 1, "maximum": 1000000000, "description": "One PR number."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "Rows to return (default 20)."},
            "cursor": {"type": "string", "description": "The cursor from a previous call's truncated.next."}
        },
        "required": ["since"],
        "additionalProperties": false
    }))
    .expect("static list_runs schema");
    Tool::new(
        NAME,
        format!(
            "List finished runs from Run history, newest first: outcome, reason, \
             tokens, cost, precheck verdict and more, one compact row each. {COVERAGE}"
        ),
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::req_date_arg(args, "since")?;
    inputs::date_arg(args, "until")?;
    inputs::repo_arg(args, "repo")?;
    inputs::workflow_arg(args)?;
    inputs::outcome_arg(args)?;
    inputs::issue_arg(args, "issue")?;
    inputs::issue_arg(args, "pr")?;
    inputs::range_arg(args, "limit", 1, 50)?;
    inputs::cursor_arg(args)?;
    Err(not_built(NAME, "task 05"))
}
