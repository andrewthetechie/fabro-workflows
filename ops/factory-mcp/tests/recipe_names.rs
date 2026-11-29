//! Task 10 — the crate's `see` values and the skill's raw-recipe headings are
//! one list. Every `const SEE: &str = "…"` in `src/tools/` is a C8 fallback
//! that names a recipe in `skills/factory-ops/SKILL.md`, and the task requires
//! the heading text to match the value exactly, so a `truncated.see` always
//! points at a recipe the skill actually has.

use std::path::PathBuf;

/// Every `const SEE: &str = "…";` line in `src/tools/*.rs`.
fn see_values() -> Vec<String> {
    let tools = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src/tools");
    let mut values = Vec::new();
    for entry in std::fs::read_dir(&tools).expect("read src/tools") {
        let path = entry.expect("dir entry").path();
        if path.extension().and_then(|ext| ext.to_str()) != Some("rs") {
            continue;
        }
        let text = std::fs::read_to_string(&path).expect("read tool source");
        for line in text.lines() {
            if let Some(rest) = line.trim().strip_prefix("const SEE: &str = \"") {
                let value = rest
                    .strip_suffix("\";")
                    .unwrap_or_else(|| panic!("{}: malformed SEE line: {line}", path.display()));
                values.push(value.to_string());
            }
        }
    }
    values.sort();
    values.dedup();
    values
}

/// The text of every Markdown heading in the skill, `#`s and padding stripped.
fn skill_headings() -> Vec<String> {
    let skill = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../skills/factory-ops/SKILL.md");
    let text = std::fs::read_to_string(&skill).expect("read skills/factory-ops/SKILL.md");
    text.lines()
        .filter(|line| line.starts_with('#'))
        .map(|line| line.trim_start_matches('#').trim().to_string())
        .collect()
}

#[test]
fn every_see_value_is_a_skill_heading() {
    let values = see_values();
    assert!(!values.is_empty(), "the crate has SEE constants");
    let headings = skill_headings();
    for value in &values {
        assert!(
            headings.contains(value),
            "see value {value:?} is not a heading of skills/factory-ops/SKILL.md"
        );
    }
}
