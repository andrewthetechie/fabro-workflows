//! `get_factory_map` (C10): the factory's own vocabulary — packages, labels,
//! glossary terms, ADRs — from the catalogue the crate embeds (C11). No
//! upstream: every answer comes from `catalogue.json`, which `make check`
//! keeps in step with its sources, and each section is test-pinned to fit the
//! C8 cap whole.

use rmcp::model::Tool;
use serde_json::{Map, Value, json};

use crate::catalogue::{self, Catalogue};
use crate::config::Config;
use crate::inputs;
use crate::result::{Capped, ToolError};

pub const NAME: &str = "get_factory_map";

/// The C8 `see` for a result that somehow did not fit. Unreachable in
/// practice: the tests below pin every section — and every term in full —
/// under the cap, so the gate fails before a cut result can ship.
const SEE: &str = "the catalogue";

/// The four sections, with the one line the no-section answer lists (C10).
const SECTIONS: [(&str, &str); 4] = [
    ("packages", "the workflow packages and what fires them"),
    ("labels", "the factory's issue labels"),
    ("terms", "the CONTEXT.md glossary; term=<name> with section=terms returns one in full"),
    ("adrs", "the architecture decision records"),
];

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
    render(args)
}

/// The tool's whole behaviour, synchronous: it reads only the embedded
/// catalogue, so the tests drive this directly.
fn render(args: &Map<String, Value>) -> Result<String, ToolError> {
    let section = inputs::section_arg(args)?;
    let term = inputs::str_arg(args, "term")?;
    if term.is_some() && section.as_deref() != Some("terms") {
        return Err(inputs::bad("term", "only with section=terms"));
    }
    let catalogue = catalogue::get().map_err(ToolError::upstream_unavailable)?;
    match (section.as_deref(), term) {
        (None, None) => Ok(sections()),
        (Some("packages"), None) => Ok(Capped::list("packages", &catalogue.packages, &[], None, false, None, SEE)),
        (Some("labels"), None) => Ok(Capped::list("labels", &catalogue.labels, &[], None, false, None, SEE)),
        (Some("terms"), None) => Ok(term_names(catalogue)),
        (Some("terms"), Some(term)) => term_entry(catalogue, term),
        (Some("adrs"), None) => Ok(Capped::list("adrs", &catalogue.adrs, &[], None, false, None, SEE)),
        // `section_arg` has already restricted the value to the four names.
        (Some(other), _) => Err(inputs::bad("section", &format!("must be packages, labels, terms or adrs (got '{other}')"))),
        (None, Some(_)) => unreachable!("term without section=terms returned above"),
    }
}

fn sections() -> String {
    let items: Vec<Value> = SECTIONS
        .iter()
        .map(|(name, about)| json!({"name": name, "about": about}))
        .collect();
    Capped::list("sections", &items, &[], None, false, None, SEE)
}

/// C10: the terms section is the names only, retired terms marked.
fn term_names(catalogue: &Catalogue) -> String {
    let names: Vec<String> = catalogue
        .terms
        .iter()
        .map(|term| {
            if term.retired { format!("{} (retired)", term.name) } else { term.name.clone() }
        })
        .collect();
    Capped::list("terms", &names, &[], None, false, None, SEE)
}

/// One term in full, matched case-insensitively; an unknown term is not_found.
fn term_entry(catalogue: &Catalogue, wanted: &str) -> Result<String, ToolError> {
    let Some(term) = catalogue
        .terms
        .iter()
        .find(|term| term.name.eq_ignore_ascii_case(wanted))
    else {
        return Err(ToolError::not_found(format!(
            "no glossary term named '{wanted}'; section=terms without term lists them all"
        )));
    };
    let fields = vec![
        ("name".to_string(), json!(term.name)),
        ("retired".to_string(), json!(term.retired)),
        ("text".to_string(), json!(term.text)),
    ];
    Ok(Capped::object(fields, &["name", "retired"], SEE))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::result::RESULT_CAP;

    fn args(value: Value) -> Map<String, Value> {
        value.as_object().expect("object").clone()
    }

    fn render_ok(value: Value) -> String {
        render(&args(value)).expect("a result, not an error")
    }

    #[test]
    fn every_section_fits_the_cap_whole() {
        for section in ["packages", "labels", "terms", "adrs"] {
            let out = render_ok(json!({"section": section}));
            assert!(
                out.len() <= RESULT_CAP,
                "section {section} is {} bytes, over the {RESULT_CAP} cap",
                out.len()
            );
            assert!(!out.contains("\"truncated\""), "section {section} is cut");
        }
        let out = render_ok(json!({}));
        assert!(out.len() <= RESULT_CAP, "the section list fits");
        assert!(!out.contains("\"truncated\""));
    }

    #[test]
    fn every_term_in_full_fits_the_cap() {
        for term in &catalogue::get().expect("catalogue").terms {
            let out = render_ok(json!({"section": "terms", "term": term.name}));
            assert!(
                out.len() <= RESULT_CAP,
                "term {} is {} bytes, over the {RESULT_CAP} cap",
                term.name,
                out.len()
            );
            assert!(!out.contains("\"truncated\""), "term {} is cut", term.name);
        }
    }

    #[test]
    fn no_section_lists_the_four_sections() {
        let out = render_ok(json!({}));
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let names: Vec<&str> = value["sections"]
            .as_array()
            .expect("sections array")
            .iter()
            .map(|item| item["name"].as_str().expect("name"))
            .collect();
        assert_eq!(names, ["packages", "labels", "terms", "adrs"]);
        for item in value["sections"].as_array().expect("sections array") {
            let about = item["about"].as_str().expect("about");
            assert!(!about.is_empty(), "one line each");
        }
    }

    #[test]
    fn term_lookup_is_case_insensitive() {
        for wanted in ["Run", "run", "RUN"] {
            let out = render_ok(json!({"section": "terms", "term": wanted}));
            let value: Value = serde_json::from_str(&out).expect("valid JSON");
            assert_eq!(value["name"], json!("Run"));
            assert_eq!(value["retired"], json!(false));
            assert!(value["text"].as_str().expect("text").contains("_Avoid_:"));
        }
    }

    #[test]
    fn a_retired_term_says_so() {
        let out = render_ok(json!({"section": "terms", "term": "quiet-exit"}));
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        assert_eq!(value["name"], json!("Quiet-exit"));
        assert_eq!(value["retired"], json!(true));
    }

    #[test]
    fn an_unknown_term_is_not_found() {
        let error = render(&args(json!({"section": "terms", "term": "No Such Term"})))
            .expect_err("unknown term");
        assert_eq!(error.code.as_str(), "not_found");
        assert!(error.message.contains("No Such Term"), "{}", error.message);
    }

    #[test]
    fn term_without_section_terms_is_bad_argument() {
        for value in [json!({"term": "Run"}), json!({"section": "packages", "term": "Run"})] {
            let error = render(&args(value)).expect_err("bad_argument");
            assert_eq!(error.code.as_str(), "bad_argument");
        }
    }

    #[test]
    fn the_terms_section_marks_the_retired_names() {
        let out = render_ok(json!({"section": "terms"}));
        let value: Value = serde_json::from_str(&out).expect("valid JSON");
        let names: Vec<&str> = value["terms"]
            .as_array()
            .expect("terms array")
            .iter()
            .map(|item| item.as_str().expect("a name"))
            .collect();
        assert!(names.contains(&"Run"));
        assert!(names.contains(&"Quiet-exit (retired)"), "retired terms are marked");
    }
}
