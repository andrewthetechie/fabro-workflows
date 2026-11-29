//! `deadline`: past its limit a stage may call only `submit` and `inputs` (#97).

mod common;

use std::path::Path;
use std::process::Command;

use chrono::{DateTime, Utc};
use fabro_io::deadline::{self, Decision, Spec};

const VISIT: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const STARTED: &str = "2026-11-25T11:45:49Z";

/// The exact text the model reads, for a limit of `minutes`.
fn reason(minutes: u32) -> String {
    format!(
        "Time is up: this stage has used its {minutes} minutes. Call submit now with what you have already shown. \
         Every other tool call is refused from here on, and what you did not get to check is not part of the result."
    )
}

fn block(minutes: u32) -> Decision {
    Decision::Block { reason: reason(minutes) }
}

fn at(time: &str) -> DateTime<Utc> {
    DateTime::parse_from_rfc3339(time).unwrap().with_timezone(&Utc)
}

fn specs(args: &[&str]) -> Vec<Spec> {
    let args: Vec<String> = args.iter().map(ToString::to_string).collect();
    deadline::parse_specs(&args).0
}

fn set_ctx(ctx: &serde_json::Value) {
    // SAFETY: callers run inside `common::with_manifest`, which holds the lock every test
    // that touches the environment takes.
    unsafe {
        std::env::set_var("FABRO_HOOK_CONTEXT", ctx.to_string());
    }
}

fn pre_tool_use(node: &str, tool: &str) -> serde_json::Value {
    serde_json::json!({
        "event": "pre_tool_use", "run_id": "r", "workflow_name": "wf",
        "node_id": node, "tool_name": tool, "tool_input": {},
    })
}

fn write_stage(root: &Path, node: &str, started: &str) {
    let json = serde_json::json!({"workflow": "wf", "node": node, "visit": VISIT, "started": started});
    std::fs::write(root.join(".io/stage.json"), json.to_string()).unwrap();
}

fn write_tries(root: &Path, node: &str, text: &str) {
    let dir = root.join(".io/stage-end");
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join(format!("{node}.tries")), text).unwrap();
}

/// A stage `mystage` started at [`STARTED`], and the decision for `tool` at `now`.
fn judge(spec: &[&str], tool: &str, now: &str) -> Result<Decision, String> {
    set_ctx(&pre_tool_use("mystage", tool));
    deadline::decide(&specs(spec), at(now))
}

fn with_stage(tag: &str, f: impl FnOnce(&Path)) {
    let root = common::temp_root(tag);
    let m = common::manifest(&root);
    common::with_manifest(&root, &m, "mystage", || {
        write_stage(&root, "mystage", STARTED);
        f(&root);
    });
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn under_the_limit_proceeds() {
    with_stage("dl-under", |_| {
        assert_eq!(judge(&["mystage=30"], "shell", "2026-11-25T12:15:48Z"), Ok(Decision::Proceed));
    });
}

#[test]
fn at_the_limit_blocks() {
    with_stage("dl-at", |_| {
        assert_eq!(judge(&["mystage=30"], "shell", "2026-11-25T12:15:49Z"), Ok(block(30)));
    });
}

#[test]
fn past_the_limit_a_shell_call_blocks_with_the_exact_json() {
    with_stage("dl-block", |_| {
        let d = judge(&["mystage=30"], "shell", "2026-11-25T13:00:00Z").unwrap();
        assert_eq!(d, block(30));
        let expected =
            r#"{"decision":"block","reason":"Time is up: this stage has used its 30 minutes. Call submit now with what you have already shown. Every other tool call is refused from here on, and what you did not get to check is not part of the result."}"#;
        assert_eq!(d.stdout().as_deref(), Some(expected));
        assert_eq!(Decision::Proceed.stdout(), None);
    });
}

#[test]
fn past_the_limit_submit_and_inputs_proceed() {
    with_stage("dl-submit", |_| {
        for tool in ["submit", "inputs", "mcp__io__submit", "mcp__io__inputs"] {
            assert_eq!(judge(&["mystage=30"], tool, "2026-11-25T13:00:00Z"), Ok(Decision::Proceed), "{tool}");
        }
        for tool in ["resubmit", "mcp__io__submit_all", "mcp__io__uninputs", "mcp__io__"] {
            assert_eq!(judge(&["mystage=30"], tool, "2026-11-25T13:00:00Z"), Ok(block(30)), "{tool}");
        }
    });
}

#[test]
fn a_node_that_is_not_listed_proceeds() {
    with_stage("dl-unlisted", |_| {
        assert_eq!(judge(&["other=30"], "shell", "2026-11-25T13:00:00Z"), Ok(Decision::Proceed));
    });
}

#[test]
fn a_missing_stage_json_proceeds() {
    with_stage("dl-nostage", |root| {
        std::fs::remove_file(root.join(".io/stage.json")).unwrap();
        // `run` maps this error to a warning and exit 0.
        assert!(judge(&["mystage=30"], "shell", "2026-11-25T13:00:00Z").is_err());
    });
}

#[test]
fn an_unparseable_started_proceeds() {
    with_stage("dl-badstarted", |root| {
        write_stage(root, "mystage", "yesterday");
        assert!(judge(&["mystage=30"], "shell", "2026-11-25T13:00:00Z").is_err());
        write_stage(root, "mystage", "");
        assert!(judge(&["mystage=30"], "shell", "2026-11-25T13:00:00Z").is_err());
    });
}

#[test]
fn a_node_id_that_differs_from_stage_json_proceeds() {
    with_stage("dl-mismatch", |_| {
        set_ctx(&pre_tool_use("someone_else", "shell"));
        assert_eq!(deadline::decide(&specs(&["mystage=30"]), at("2026-11-25T13:00:00Z")), Ok(Decision::Proceed));
    });
}

#[test]
fn a_context_without_a_node_id_is_judged_by_stage_json() {
    with_stage("dl-nonode", |_| {
        set_ctx(&serde_json::json!({"event": "pre_tool_use", "tool_name": "shell"}));
        assert_eq!(deadline::decide(&specs(&["mystage=30"]), at("2026-11-25T13:00:00Z")), Ok(block(30)));
    });
}

#[test]
fn a_missing_hook_context_proceeds() {
    with_stage("dl-noctx", |_| {
        // SAFETY: `with_stage` holds the environment lock.
        unsafe {
            std::env::remove_var("FABRO_HOOK_CONTEXT");
        }
        assert!(deadline::decide(&specs(&["mystage=30"]), at("2026-11-25T13:00:00Z")).is_err());
    });
}

#[test]
fn a_rerun_uses_the_rerun_limit() {
    with_stage("dl-rerun", |root| {
        let spec = ["mystage=30/15"];
        let now = "2026-11-25T12:01:00Z"; // 15m11s after the start
        assert_eq!(judge(&spec, "shell", now), Ok(Decision::Proceed), "a first run has 30 minutes");
        write_tries(root, "mystage", "1\n");
        assert_eq!(judge(&spec, "shell", now), Ok(block(15)), "a re-run has 15");
        write_tries(root, "mystage", "2");
        assert_eq!(judge(&spec, "shell", now), Ok(block(15)), "the second re-run too");
    });
}

#[test]
fn a_missing_zero_or_garbage_tries_file_uses_the_first_limit() {
    with_stage("dl-tries", |root| {
        let spec = ["mystage=30/15"];
        let now = "2026-11-25T12:01:00Z";
        assert_eq!(judge(&spec, "shell", now), Ok(Decision::Proceed), "no file");
        for text in ["0", "", "abc", "-1", "1.5"] {
            write_tries(root, "mystage", text);
            assert_eq!(judge(&spec, "shell", now), Ok(Decision::Proceed), "tries file {text:?}");
        }
    });
}

#[test]
fn a_spec_with_no_rerun_limit_uses_its_limit_for_a_rerun_too() {
    with_stage("dl-norerun", |root| {
        write_tries(root, "mystage", "1");
        assert_eq!(judge(&["mystage=30"], "shell", "2026-11-25T12:01:00Z"), Ok(Decision::Proceed));
        assert_eq!(judge(&["mystage=30"], "shell", "2026-11-25T12:16:00Z"), Ok(block(30)));
    });
}

#[test]
fn a_malformed_spec_is_ignored_and_a_good_one_still_applies() {
    let args: Vec<String> = ["bad", "x=0", "x=1/2", "x=1/0", "=5", "x=a", "x=-3", "x=5m", "mystage=30"]
        .iter()
        .map(ToString::to_string)
        .collect();
    let (good, warnings) = deadline::parse_specs(&args);
    assert_eq!(good, vec![Spec { node: "mystage".into(), minutes: 30, rerun_minutes: 30 }]);
    assert_eq!(warnings.len(), 8);
    with_stage("dl-malformed", |_| {
        set_ctx(&pre_tool_use("mystage", "shell"));
        assert_eq!(deadline::decide(&good, at("2026-11-25T13:00:00Z")), Ok(block(30)));
    });
}

#[test]
fn a_spec_parses_both_forms() {
    assert_eq!(Spec::parse("a.b=45"), Ok(Spec { node: "a.b".into(), minutes: 45, rerun_minutes: 45 }));
    assert_eq!(Spec::parse("a=30/15"), Ok(Spec { node: "a".into(), minutes: 30, rerun_minutes: 15 }));
    assert_eq!(Spec::parse("a=30/30"), Ok(Spec { node: "a".into(), minutes: 30, rerun_minutes: 30 }));
}

/// Run 01M889QHYF6H6PQY8G4P0EK07R (issue #97): `local_standards` ran again after its first
/// visit ended on a malformed call printed as text. The re-run made 75 tool calls and 150,901
/// reasoning tokens, then timed out at 60 minutes without submitting.
#[test]
fn run_01m889qhyf6h6pqy8g4p0ek07r_local_standards_rerun_is_stopped_at_fifteen_minutes() {
    with_stage("dl-run-97", |root| {
        write_stage(root, "local_standards", "2026-11-25T11:45:49Z");
        write_tries(root, "local_standards", "1");
        let spec = ["local_standards=30/15"];
        let ctx = |tool: &str| set_ctx(&pre_tool_use("local_standards", tool));

        ctx("read_file");
        assert_eq!(deadline::decide(&specs(&spec), at("2026-11-25T11:55:00Z")), Ok(Decision::Proceed));
        ctx("read_file");
        assert_eq!(deadline::decide(&specs(&spec), at("2026-11-25T12:01:00Z")), Ok(block(15)));
        ctx("mcp__io__submit");
        assert_eq!(deadline::decide(&specs(&spec), at("2026-11-25T12:01:00Z")), Ok(Decision::Proceed));
    });
}

/// The binary, as fabro runs it: stdout and the exit code are what the engine reads.
fn run_binary(root: &Path, args: &[&str], tool: &str) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_fabro-io"))
        .arg("deadline")
        .args(args)
        .env("FABRO_IO_ROOT", root)
        .env("FABRO_HOOK_CONTEXT", pre_tool_use("mystage", tool).to_string())
        .output()
        .unwrap()
}

#[test]
fn the_binary_blocks_with_exit_2_and_the_json_on_stdout() {
    let root = common::temp_root("dl-bin");
    write_stage(&root, "mystage", "2020-01-01T00:00:00Z");
    let out = run_binary(&root, &["mystage=30"], "shell");
    assert_eq!(out.status.code(), Some(2));
    let line = String::from_utf8(out.stdout).unwrap();
    let v: serde_json::Value = serde_json::from_str(line.trim_end()).unwrap();
    assert_eq!(v, serde_json::json!({"decision": "block", "reason": reason(30)}));
    assert_eq!(line.lines().count(), 1);

    let out = run_binary(&root, &["mystage=30"], "mcp__io__submit");
    assert_eq!(out.status.code(), Some(0));
    assert!(out.stdout.is_empty());

    // Started just now, so the stage is far below its limit.
    write_stage(&root, "mystage", &Utc::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, true));
    let out = run_binary(&root, &["mystage=30"], "shell");
    assert_eq!(out.status.code(), Some(0));
    assert!(out.stdout.is_empty());

    // A broken stage.json proceeds with a warning, and a malformed SPEC alone proceeds too.
    std::fs::write(root.join(".io/stage.json"), "{not json").unwrap();
    let out = run_binary(&root, &["mystage=30"], "shell");
    assert_eq!(out.status.code(), Some(0));
    assert!(out.stdout.is_empty());
    assert!(!out.stderr.is_empty());
    let out = run_binary(&root, &["junk"], "shell");
    assert_eq!(out.status.code(), Some(0));
    let _ = std::fs::remove_dir_all(&root);
}

#[test]
fn no_spec_is_a_usage_error() {
    let root = common::temp_root("dl-usage");
    let out = run_binary(&root, &[], "shell");
    assert_eq!(out.status.code(), Some(64));
    assert!(out.stdout.is_empty());
    let _ = std::fs::remove_dir_all(&root);
}
