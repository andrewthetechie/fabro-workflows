//! `get_scorecard` (C10): the scheduler's weekly scorecard — merges, held
//! reasons, rework, failovers, tokens and cost — or its per-workflow split.
//! Built in task 07.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_scorecard";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "from": {"type": "string", "description": "First day: YYYY-MM-DD or RFC 3339."},
            "to": {"type": "string", "description": "Last day: YYYY-MM-DD or RFC 3339."},
            "repo": {"type": "string", "description": "One repository, owner/name. Not with by_workflow."},
            "by_workflow": {"type": "boolean", "description": "Split by workflow instead (takes no repo)."}
        },
        "additionalProperties": false
    }))
    .expect("static get_scorecard schema");
    Tool::new(
        NAME,
        "The factory scorecard for a window: merge rate, held-by-reason, rework, \
         provider failovers, minutes and hosted-against-local tokens and cost.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    inputs::date_arg(args, "from")?;
    inputs::date_arg(args, "to")?;
    let repo = inputs::repo_arg(args, "repo")?;
    let by_workflow = inputs::bool_arg(args, "by_workflow")?.unwrap_or(false);
    if by_workflow && repo.is_some() {
        return Err(inputs::bad("by_workflow", "takes no repo (the workflows route has none)"));
    }
    Err(not_built(NAME, "task 07"))
}
