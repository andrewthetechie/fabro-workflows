//! `get_factory_map` (C10): the factory's own vocabulary — packages, labels,
//! glossary terms, ADRs — from the catalogue the crate embeds (C11). No
//! upstream. Built in task 04.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::config::Config;
use crate::inputs;
use crate::result::ToolError;
use crate::tools::not_built;

pub const NAME: &str = "get_factory_map";

pub fn tool() -> Tool {
    let schema: Map<String, Value> = serde_json::from_value(json!({
        "type": "object",
        "properties": {
            "section": {
                "type": "string",
                "enum": ["packages", "labels", "terms", "adrs"],
                "description": "One catalogue section. Omit it for the list of sections."
            },
            "term": {
                "type": "string",
                "description": "One glossary term, matched case-insensitively. Only with section=terms."
            }
        },
        "additionalProperties": false
    }))
    .expect("static get_factory_map schema");
    Tool::new(
        NAME,
        "The factory's vocabulary: the workflow packages and what fires them, the \
         issue labels, the glossary terms of CONTEXT.md and the ADR list. With no \
         section, lists the sections; with term and section=terms, returns that one \
         term in full.",
        schema,
    )
}

pub async fn call(_config: &Config, args: &Map<String, Value>) -> Result<String, ToolError> {
    let section = inputs::section_arg(args)?;
    let term = inputs::str_arg(args, "term")?;
    if term.is_some() && section.as_deref() != Some("terms") {
        return Err(inputs::bad("term", "only with section=terms"));
    }
    Err(not_built(NAME, "task 04"))
}
