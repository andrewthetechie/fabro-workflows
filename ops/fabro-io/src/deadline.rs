//! The `deadline` hook: a soft time limit on a stage's tool calls (#97).
//!
//! A box-served reviewer sometimes reasons for an hour without calling `submit`, hits the
//! node's wall-clock timeout, and loses everything it found. This `pre_tool_use` hook gives
//! the model a last chance. Once a listed stage has been running for its limit, every tool
//! call except `submit` and `inputs` is refused with a reason that tells the model to submit
//! now, so the findings it already has become the result instead of nothing.
//!
//! Each argument is a SPEC, `NODE=MIN` or `NODE=MIN/RERUN_MIN`, in positive whole minutes
//! with `RERUN_MIN` no larger than `MIN`. A stage that the `stage-end` hook runs again gets
//! a shorter limit, `RERUN_MIN`, because a re-run follows a session that already spent its
//! time. The re-run is recognized by the `stage-end` hook's own counter file (see
//! [`stageend::state_path`]), so the two hooks share one definition of "a re-run".
//!
//! `stage` writes `.io/stage.json` on every `stage_start`, and fabro fires `stage_start` on
//! every retry attempt, so its `started` is always the current attempt's start.
//!
//! The hook line carries the minutes, so there is no manifest field and no `min_binary`
//! bump. An image older than this command runs `fabro-io deadline` as an unknown command,
//! which exits 64 with nothing on stdout, and the hook's shell wrapper turns that into 0.
//!
//! Exit codes: 0 proceeds, 2 blocks and prints the decision on stdout (fabro reads the
//! decision there), 64 is a usage error. Every error proceeds with a warning on stderr, so
//! a broken hook never stops a stage (ADR 0016 D8).

// Rust guideline compliant 2026-07-21

use std::process::ExitCode;

use chrono::{DateTime, TimeDelta, Utc};
use serde_json::Value;

use crate::{common, stageend};

/// The exit code that tells fabro to refuse the tool call.
const EXIT_BLOCK: u8 = 2;

/// The usage error code the whole crate uses.
const EXIT_USAGE: u8 = 64;

/// One stage's limit, parsed from a `NODE=MIN[/RERUN_MIN]` argument.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Spec {
    /// The stage the limit applies to.
    pub node: String,
    /// Minutes a first run may use before tool calls are refused.
    pub minutes: u32,
    /// Minutes a `stage-end` re-run may use; equals `minutes` when the SPEC gives none.
    pub rerun_minutes: u32,
}

impl Spec {
    /// Parses one `NODE=MIN` or `NODE=MIN/RERUN_MIN` argument.
    ///
    /// # Errors
    ///
    /// Returns a sentence when the node is empty, a number is not a positive integer, or
    /// `RERUN_MIN` is larger than `MIN`.
    pub fn parse(arg: &str) -> Result<Self, String> {
        let (node, limits) = arg
            .split_once('=')
            .ok_or_else(|| format!("'{arg}' is not NODE=MIN or NODE=MIN/RERUN_MIN"))?;
        if node.is_empty() {
            return Err(format!("'{arg}' names no node"));
        }
        let (min, rerun) = match limits.split_once('/') {
            Some((min, rerun)) => (min, Some(rerun)),
            None => (limits, None),
        };
        let minutes = positive(min, arg)?;
        let rerun_minutes = match rerun {
            Some(r) => positive(r, arg)?,
            None => minutes,
        };
        if rerun_minutes > minutes {
            return Err(format!("'{arg}': RERUN_MIN is larger than MIN"));
        }
        Ok(Self { node: node.to_string(), minutes, rerun_minutes })
    }
}

/// A positive whole number of minutes, written in digits only.
fn positive(text: &str, arg: &str) -> Result<u32, String> {
    if !text.bytes().all(|b| b.is_ascii_digit()) {
        return Err(format!("'{arg}': '{text}' is not a positive integer"));
    }
    match text.parse::<u32>() {
        Ok(n) if n >= 1 => Ok(n),
        _ => Err(format!("'{arg}': '{text}' is not a positive integer")),
    }
}

/// Splits arguments into the good SPECs and one warning per malformed argument.
#[must_use]
pub fn parse_specs(args: &[String]) -> (Vec<Spec>, Vec<String>) {
    let mut specs = Vec::new();
    let mut warnings = Vec::new();
    for arg in args {
        match Spec::parse(arg) {
            Ok(spec) => specs.push(spec),
            Err(e) => warnings.push(e),
        }
    }
    (specs, warnings)
}

/// What the hook tells fabro about one tool call.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Decision {
    /// Let the tool call run.
    Proceed,
    /// Refuse the tool call; the model receives `reason` as the tool's result.
    Block {
        /// The text the model reads.
        reason: String,
    },
}

impl Decision {
    /// The line the hook prints on stdout, or `None` when it prints nothing.
    #[must_use]
    pub fn stdout(&self) -> Option<String> {
        match self {
            Self::Proceed => None,
            Self::Block { reason } => Some(serde_json::json!({"decision": "block", "reason": reason}).to_string()),
        }
    }
}

/// Runs the `deadline` subcommand.
///
/// Exits 0 to proceed, 2 to block, and 64 when no SPEC is given. A malformed SPEC is
/// ignored with a warning, and any error proceeds with a warning.
pub fn run(args: &[String]) -> ExitCode {
    if args.is_empty() {
        eprintln!("usage: fabro-io deadline NODE=MIN[/RERUN_MIN]...");
        return ExitCode::from(EXIT_USAGE);
    }
    let (specs, warnings) = parse_specs(args);
    for w in &warnings {
        eprintln!("deadline: warning: ignoring SPEC {w}");
    }
    match decide(&specs, Utc::now()) {
        Ok(decision) => match decision.stdout() {
            Some(line) => {
                println!("{line}");
                ExitCode::from(EXIT_BLOCK)
            }
            None => ExitCode::SUCCESS,
        },
        Err(e) => {
            eprintln!("deadline: warning: {e}; proceeding");
            ExitCode::SUCCESS
        }
    }
}

/// Judges one `pre_tool_use` firing at time `now`.
///
/// A call whose context carries no `tool_name` proceeds: it cannot be told from a `submit`.
///
/// # Errors
///
/// Returns a sentence when the hook context or `stage.json` is missing or unreadable, or
/// when `started` is not an RFC 3339 time. The caller proceeds on an error.
pub fn decide(specs: &[Spec], now: DateTime<Utc>) -> Result<Decision, String> {
    let ctx = common::hook_context()?;
    let stage = read_stage()?;
    if field(&ctx, "node_id").is_some_and(|n| n != stage.node) {
        return Ok(Decision::Proceed);
    }
    let Some(spec) = specs.iter().find(|s| s.node == stage.node) else {
        return Ok(Decision::Proceed);
    };
    let minutes = if is_rerun(&stage.node) { spec.rerun_minutes } else { spec.minutes };
    let Some(limit) = TimeDelta::try_minutes(i64::from(minutes)) else {
        return Ok(Decision::Proceed);
    };
    if now - stage.started < limit {
        return Ok(Decision::Proceed);
    }
    match field(&ctx, "tool_name") {
        None => Ok(Decision::Proceed),
        Some(tool) if may_submit(tool) => Ok(Decision::Proceed),
        Some(_) => Ok(Decision::Block { reason: reason(minutes) }),
    }
}

/// The text the model reads when a tool call is refused.
fn reason(minutes: u32) -> String {
    format!(
        "Time is up: this stage has used its {minutes} minutes. Call submit now with what you have already shown. \
         Every other tool call is refused from here on, and what you did not get to check is not part of the result."
    )
}

/// Whether the tool is `submit` or `inputs`, bare or under an MCP server prefix.
fn may_submit(tool: &str) -> bool {
    ["submit", "inputs"]
        .iter()
        .any(|name| tool == *name || tool.strip_suffix(name).is_some_and(|head| head.ends_with("__")))
}

/// Whether the stage's current session is a `stage-end` re-run.
///
/// The `stage-end` hook counts re-runs in `.io/stage-end/<node>.tries`; a count of 1 or more
/// means this session is one of them.
fn is_rerun(node: &str) -> bool {
    std::fs::read_to_string(stageend::state_path(node, "tries"))
        .ok()
        .and_then(|s| s.trim().parse::<u64>().ok())
        .is_some_and(|tries| tries >= 1)
}

/// The fields of `stage.json` that the deadline reads.
struct StageFile {
    node: String,
    started: DateTime<Utc>,
}

fn read_stage() -> Result<StageFile, String> {
    let path = common::io_dir().join("stage.json");
    let raw = std::fs::read_to_string(&path).map_err(|e| format!("cannot read {}: {e}", path.display()))?;
    let v: Value = serde_json::from_str(&raw).map_err(|e| format!("{} is not valid JSON: {e}", path.display()))?;
    let (Some(node), Some(_visit), Some(started)) = (field(&v, "node"), field(&v, "visit"), field(&v, "started"))
    else {
        return Err(format!("{} lacks node, visit or started", path.display()));
    };
    let started = DateTime::parse_from_rfc3339(started)
        .map_err(|e| format!("started '{started}' is not an RFC 3339 time: {e}"))?
        .with_timezone(&Utc);
    Ok(StageFile { node: node.to_string(), started })
}

fn field<'a>(v: &'a Value, key: &str) -> Option<&'a str> {
    v.get(key).and_then(Value::as_str)
}
