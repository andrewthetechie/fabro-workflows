#!/usr/bin/env python3.11
"""check-graph-invariants.py — the mechanical invariants of the fabro graphs (ADR 0019, #12).

Usage:
  check-graph-invariants.py [--root DIR]        check every package and phase under DIR/.fabro/workflows/
  check-graph-invariants.py --dump FILE.fabro   print the reader's statements in fabro parse's shape
  check-graph-invariants.py --normalize         normalize a `fabro parse` JSON read from stdin

A package is a directory with a workflow.toml. Every package's root graph gets R1-R9 and R11-R21;
every `_shared/*/*.fabro` phase gets the file rules (the reader, R6, R8, R9 and R12). Each violation prints as
`<package> <rule> <node or hook> <why>`, then `VIOLATIONS: N`. Exit status is min(N, 125).

R13-R16 are the background-lane rules (more-local-inference C1, C2, C4, C5, C10): every agent
stage's `box` value in the Stage manifest agrees with the stylesheet that decides where it runs,
no `-bg` model is a fallback key or target, the four coder loops carry the `box-claim` hook and
write the run's box file while no other package does, and a box-only package names no model but
the run's `-bg` pool, guards itself with `box-guard`, and has no run branch. R17 is the leased box
run, R18 the `stage-end` hooks, R19 `ralph-v2`'s per-Task review loop (ADR 0034), R20 the
soft deadline's `fabro-io deadline` hook (#97), and R21 the refusal of fabro's model question
tools on every agent stage (#106).

Standard library only (Python 3.11+, tomllib). It reads the graphs itself, so it runs offline
in `make check`. `make check-host` proves the reader agrees with `fabro parse` on the eighteen
files (sixteen packages and the two shared phases; --dump and --normalize, the parity step in
ops/check-host.sh).

Each rule's docstring names its row in docs/agents/invariants-*.md. Exceptions live here, each
with its reason and source; no exception is written in a graph (ADR 0019, D3).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# The breaker floor (AGENTS.md, invariants-graph.md: loop_restart_signature_limit). D4.
BREAKER_FLOOR = 20

# R7 exceptions. Each names the operator decision it comes from.
R7_EXCEPTIONS = {
    ("pr-review", "report_blocked"): "pr-review omits it: operator decision 13 in pr-review/workflow.toml",
    ("pr-review", "mark_needs_human"): "pr-review omits it: operator decision 13 in pr-review/workflow.toml",
}
# The review-merge report nodes a checkpoint_saved hook must cover (invariants-merge.md, Reporting).
REPORT_NODES = ("report_merged", "report_blocked", "mark_needs_human", "report_queued")

# R2 exemptions: an agent emits an event per stream delta, and the watchdog parks during a
# human wait. Only command nodes are compared against stall_timeout.
STALL_EXEMPT = "agent and human nodes"

# R21: fabro's model question tools are refused on every agent stage (#106). fabro registers
# `request_user_input` on the OpenAI profile and `AskUserQuestion` on the Anthropic one on
# every root agent session it gives a HumanInputProvider, which is every workflow agent
# stage. A run's `[run.execution] approval` is `prompt` and no package overrides it, so a
# question the model asks blocks the stage on the web interviewer; fabro suspends the stage
# timeout while an interview is open, and the stall watchdog parks on a human wait, so
# nothing bounds the wait. Three runs waited 32-41 h, outlived the sandbox sweep's
# stale-running limit, lost their container and failed. `approval = "auto"` would answer the
# question, but it also answers the deliberate `human_rescue` gate, so the tool is refused.
NO_HUMAN_HOOK = "no-human-question"
# The names pebble's `make_question_tool` gives the tool for the two profiles.
NO_HUMAN_TOOLS = ("request_user_input", "AskUserQuestion")

IDENT = re.compile(r"[A-Za-z0-9_.\-]+")
PUNCT = "{}[]=;,"
DURATION = re.compile(r"(\d+)([smh])")


class ReaderError(Exception):
    """A construct the reader does not model. It fails closed: a violation, never a guess."""


# ---------------------------------------------------------------------------
# Tokenizer and reader (the shape of `fabro parse`, every value a string)
# ---------------------------------------------------------------------------


def read_string(text: str, i: int, line: int) -> tuple[str, int]:
    """The value of the quoted string at text[i], and the index after its closing quote.

    The only escapes are `\\"` and `\\n` (a newline, as fabro's parser makes it). A backslash at the
    end of a line is kept with its newline, as fabro keeps it. Any other backslash is kept too, and
    R6 rejects it.
    """
    out: list[str] = []
    j = i + 1
    while True:
        if j >= len(text):
            raise ReaderError(f"line {line}: unterminated string")
        c = text[j]
        if c == '"':
            return "".join(out), j + 1
        if c == "\\" and j + 1 < len(text):
            nxt = text[j + 1]
            if nxt == '"':
                out.append('"')
            elif nxt == "n":
                out.append("\n")
            elif nxt == "\n":
                out.append("\\\n")  # kept, as fabro's parser keeps it
            else:
                out.append("\\" + nxt)
            j += 2
            continue
        out.append(c)
        j += 1


def tokenize(text: str) -> list[tuple[str, str, int]]:
    """(kind, value, line). kind is 'S' (string), 'I' (identifier) or the punctuation itself."""
    toks: list[tuple[str, str, int]] = []
    i, n, line = 0, len(text), 1
    while i < n:
        c = text[i]
        if c == "\n":
            line += 1
            i += 1
        elif c.isspace():
            i += 1
        elif text.startswith("//", i) or c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise ReaderError(f"line {line}: unterminated comment")
            line += text.count("\n", i, j)
            i = j + 2
        elif c == '"':
            value, j = read_string(text, i, line)
            toks.append(("S", value, line))
            line += text.count("\n", i, j)
            i = j
        elif text.startswith("->", i):
            toks.append(("->", "->", line))
            i += 2
        elif c in PUNCT:
            toks.append((c, c, line))
            i += 1
        elif (m := IDENT.match(text, i)):
            toks.append(("I", m.group(), line))
            i = m.end()
        elif c == ":":
            raise ReaderError(f"line {line}: ports (node:port) are not supported")
        elif c == "<":
            raise ReaderError(f"line {line}: HTML strings are not supported")
        else:
            raise ReaderError(f"line {line}: unexpected character {c!r}")
    return toks


class Reader:
    """Parses one `digraph` into fabro parse's statement shape. Values are plain strings."""

    def __init__(self, text: str) -> None:
        self.toks = tokenize(text)
        self.p = 0

    def peek(self, k: int = 0) -> str | None:
        return self.toks[self.p + k][0] if self.p + k < len(self.toks) else None

    def take(self, kinds: tuple[str, ...] = ()) -> tuple[str, str, int]:
        if self.p >= len(self.toks):
            raise ReaderError("unexpected end of file")
        tok = self.toks[self.p]
        if kinds and tok[0] not in kinds:
            raise ReaderError(f"line {tok[2]}: expected {' or '.join(kinds)}, found {tok[1]!r}")
        self.p += 1
        return tok

    def graph(self) -> dict:
        head = self.take(("I",))
        if head[1] == "strict":
            raise ReaderError(f"line {head[2]}: strict graphs are not supported")
        if head[1] != "digraph":
            raise ReaderError(f"line {head[2]}: only digraph is supported, found {head[1]!r}")
        name = self.take(("I", "S"))[1] if self.peek() in ("I", "S") else ""
        self.take(("{",))
        statements: list[dict] = []
        while self.peek() != "}":
            stmt = self.statement()
            if stmt is not None:
                statements.append(stmt)
        self.take(("}",))
        if self.p != len(self.toks):
            raise ReaderError("text after the closing brace of the graph")
        return {"name": name, "statements": statements}

    def statement(self) -> dict | None:
        kind = self.peek()
        if kind in (";", ","):
            self.take()
            return None
        if kind == "{":
            raise ReaderError("subgraph blocks are not supported")
        tok = self.take(("I", "S"))
        word = tok[1]
        if kind == "I" and word == "subgraph":
            raise ReaderError(f"line {tok[2]}: subgraph is not supported")
        if kind == "I" and word in ("graph", "node", "edge") and self.peek() == "[":
            if word != "graph":
                raise ReaderError(f"line {tok[2]}: {word} [...] defaults are not supported")
            return {"GraphAttr": self.attr_lists()}
        if self.peek() == "=":
            self.take(("=",))
            value = self.take(("I", "S"))[1]
            return {"GraphAttrDecl": [word, value]}
        ids = [word]
        while self.peek() == "->":
            self.take(("->",))
            ids.append(self.take(("I", "S"))[1])
        attrs = self.attr_lists()
        if len(ids) == 1:
            return {"Node": {"id": ids[0], "attrs": attrs}}
        return {"Edge": {"nodes": ids, "attrs": attrs or None}}

    def attr_lists(self) -> list[list[str]]:
        """Every `[k=v, ...]` group after a statement, in order."""
        out: list[list[str]] = []
        while self.peek() == "[":
            self.take(("[",))
            while self.peek() != "]":
                key = self.take(("I", "S"))[1]
                self.take(("=",))
                out.append([key, self.take(("I", "S"))[1]])
                if self.peek() in (",", ";"):
                    self.take()
            self.take(("]",))
        return out


def read_graph(text: str) -> dict:
    return Reader(text).graph()


def normalize(ast: dict) -> dict:
    """`fabro parse` JSON with each {"Str"|"Ident"|"Int"...: v} value reduced to its string."""

    def val(v):
        if isinstance(v, dict) and len(v) == 1:
            kind, inner = next(iter(v.items()))
            if kind == "Bool":
                return "true" if inner else "false"
            return str(inner)
        return str(v)

    out = {"name": ast["name"], "statements": []}
    for stmt in ast["statements"]:
        (kind, body), = stmt.items()
        if kind == "GraphAttr":
            body = [[k, val(v)] for k, v in body]
        elif kind == "GraphAttrDecl":
            body = [body[0], val(body[1])]
        elif kind == "Node":
            body = {"id": body["id"], "attrs": [[k, val(v)] for k, v in (body.get("attrs") or [])]}
        elif kind == "Edge":
            attrs = body.get("attrs")
            body = {"nodes": body["nodes"], "attrs": [[k, val(v)] for k, v in attrs] if attrs else None}
        out["statements"].append({kind: body})
    return out


def dumps(obj: object) -> str:
    return json.dumps(obj, indent=1) + "\n"


# ---------------------------------------------------------------------------
# The splice: the running graph of a root package, with each import expanded
# ---------------------------------------------------------------------------


class Graph:
    """A parsed graph with its nodes and edges as dicts, in statement order."""

    def __init__(self, ast: dict) -> None:
        self.name = ast["name"]
        self.graph_attrs: dict[str, str] = {}
        self.nodes: dict[str, dict[str, str]] = {}
        self.edges: list[tuple[str, str, dict[str, str]]] = []
        for stmt in ast["statements"]:
            (kind, body), = stmt.items()
            if kind == "GraphAttr":
                self.graph_attrs.update(dict(body))
            elif kind == "GraphAttrDecl":
                self.graph_attrs[body[0]] = body[1]
            elif kind == "Node":
                self.nodes.setdefault(body["id"], {}).update(dict(body["attrs"]))
            elif kind == "Edge":
                attrs = dict(body["attrs"] or [])
                for a, b in zip(body["nodes"], body["nodes"][1:]):
                    self.nodes.setdefault(a, {})
                    self.nodes.setdefault(b, {})
                    self.edges.append((a, b, attrs))


def is_start(attrs: dict) -> bool:
    return attrs.get("shape") == "Mdiamond"


def is_exit(attrs: dict) -> bool:
    return attrs.get("shape") == "Msquare"


def is_command(attrs: dict) -> bool:
    return "script" in attrs


def is_human(attrs: dict) -> bool:
    return attrs.get("shape") == "hexagon"


def imports_of(graph: Graph) -> list[tuple[str, str]]:
    """(import node id, the import path as written) for every node with an import attribute."""
    return [(nid, attrs["import"]) for nid, attrs in graph.nodes.items() if "import" in attrs]


def splice(root: Graph, phases: dict[str, Graph]) -> tuple[dict[str, dict[str, str]], list[tuple[str, str, dict]]]:
    """The running nodes and edges: each import node X is replaced by X.<id> for every phase node
    except its start and exit, and the edges into X and out of X run to the phase's start and exit
    successors. `phases` is keyed by the import path as written.
    """
    nodes = {k: dict(v) for k, v in root.nodes.items()}
    edges = list(root.edges)
    for x, path in imports_of(root):
        phase = phases[path]
        inner = {k: v for k, v in phase.nodes.items() if not (is_start(v) or is_exit(v))}
        starts = [b for a, b, _ in phase.edges if is_start(phase.nodes.get(a, {}))]
        exits = [a for a, b, _ in phase.edges if is_exit(phase.nodes.get(b, {}))]
        inner_edges = [(a, b, at) for a, b, at in phase.edges
                       if not (is_start(phase.nodes.get(a, {})) or is_exit(phase.nodes.get(b, {})))]
        del nodes[x]
        for k, v in inner.items():
            nodes[f"{x}.{k}"] = dict(v)
        rewired: list[tuple[str, str, dict]] = []
        for a, b, at in edges:
            if b == x and a != x:
                rewired += [(a, f"{x}.{s}", at) for s in starts]
            elif a == x and b != x:
                rewired += [(f"{x}.{e}", b, at) for e in exits]
            elif a != x and b != x:
                rewired.append((a, b, at))
        edges = rewired + [(f"{x}.{a}", f"{x}.{b}", at) for a, b, at in inner_edges]
    return nodes, edges


# ---------------------------------------------------------------------------
# Rules. Each returns violations as (rule, node or hook, why).
# ---------------------------------------------------------------------------


def dur(value: str | None) -> int | None:
    """Seconds for Ns, Nm or Nh, else None. Any other unit fails closed (R2)."""
    m = DURATION.fullmatch(value or "")
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)] if m else None


def r1_breaker(root: Graph, nodes: dict, edges: list, imports: list) -> list[tuple]:
    """R1: a root graph that imports a phase, or has a cycle through a command node, sets
    loop_restart_signature_limit to at least 20 (invariants-graph.md, the breaker row; D4).
    """
    cyclic = [] if imports else cycles_through_commands(nodes, edges)
    if not imports and not cyclic:
        return []
    limit = root.graph_attrs.get("loop_restart_signature_limit", "")
    if not limit.isdigit() or int(limit) < BREAKER_FLOOR:
        why = (f"imports a phase" if imports else f"cycle through {cyclic[0]}")
        return [("R1", "graph", f"loop_restart_signature_limit {limit or 'unset'} < {BREAKER_FLOOR} ({why})")]
    return []


def cycles_through_commands(nodes: dict, edges: list) -> list[str]:
    """Command nodes that reach themselves over the spliced edges."""
    succ: dict[str, list[str]] = {}
    for a, b, _ in edges:
        succ.setdefault(a, []).append(b)
    found = []
    for start in nodes:
        if not is_command(nodes[start]):
            continue
        seen: set[str] = set()
        stack = list(succ.get(start, []))
        while stack:
            n = stack.pop()
            if n == start:
                found.append(start)
                break
            if n in seen:
                continue
            seen.add(n)
            stack.extend(succ.get(n, []))
    return found


def r2_stall(root: Graph, nodes: dict) -> list[tuple]:
    """R2: the root's stall_timeout is greater than the timeout of every command node, spliced
    nodes included (invariants-graph.md, the timeouts row). Agent and human nodes are exempt
    (D3). Only Ns, Nm and Nh are durations, and any other timeout or stall_timeout is a violation.
    """
    out = []
    stall = root.graph_attrs.get("stall_timeout")
    stall_s = dur(stall)
    if stall_s is None:
        out.append(("R2", "graph", f"stall_timeout {stall or 'unset'} is not Ns, Nm or Nh"))
    for nid, attrs in nodes.items():
        if "timeout" not in attrs:
            continue
        t = dur(attrs["timeout"])
        if t is None:
            out.append(("R2", nid, f"timeout {attrs['timeout']} is not Ns, Nm or Nh"))
        elif stall_s is not None and is_command(attrs) and t >= stall_s:
            out.append(("R2", nid, f"timeout {attrs['timeout']} is not less than stall_timeout {stall}"))
    return out


def stylesheet_classes(stylesheet: str) -> list[str]:
    """The selector names of a model_stylesheet, without the leading dot."""
    return re.findall(r"\.([^\s{}]+)\s*\{", stylesheet)


def r3_phase_classes(root: Graph, phases: list[Graph]) -> list[tuple]:
    """R3: every class a node of an imported phase uses has its own rule in the root's
    model_stylesheet (invariants-graph.md, the stylesheet row). A class without one inherits `*`.
    """
    have = set(stylesheet_classes(root.graph_attrs.get("model_stylesheet", "")))
    out = []
    for phase in phases:
        for nid, attrs in phase.nodes.items():
            for c in (attrs.get("class") or "").split(","):
                c = c.strip()
                if c and c not in have:
                    out.append(("R3", f"{phase.name}.{nid}", f"class {c} has no rule in model_stylesheet"))
    return out


INPUT_DEFAULT = re.compile(r"\{\{\s*inputs\.(\w+)\s*\|\s*default\((.)")


def r4_stylesheet_and_inputs(root: Graph, run_inputs: set[str], phases: list[Graph]) -> list[tuple]:
    """R4: stylesheet class selectors match [a-z0-9-]+; every `{{ inputs.X | default(...) }}`
    quotes its default with ', and X is not a key of the package's [run.inputs] (invariants-
    graph.md, the stylesheet and the per-run model rows). An imported phase renders with the
    importing package's inputs, so its nodes are checked against them too.
    """
    out = []
    for c in stylesheet_classes(root.graph_attrs.get("model_stylesheet", "")):
        if not re.fullmatch(r"[a-z0-9-]+", c):
            out.append(("R4", "model_stylesheet", f"class selector .{c} does not match [a-z0-9-]+"))
    values = list(root.graph_attrs.items())
    for nid, attrs in root.nodes.items():
        values += [(f"{nid}.{k}", v) for k, v in attrs.items()]
    for phase in phases:
        for nid, attrs in phase.nodes.items():
            values += [(f"{phase.name}.{nid}.{k}", v) for k, v in attrs.items()]
    for where, value in values:
        for m in INPUT_DEFAULT.finditer(value):
            name, quote = m.group(1), m.group(2)
            if quote != "'":
                out.append(("R4", where, f"inputs.{name} default is not single-quoted"))
            if name in run_inputs:
                out.append(("R4", where, f"inputs.{name} is bound in [run.inputs]"))
    return out


def r5_hooks(hooks: list[dict], running: set[str]) -> list[tuple]:
    """R5: every hook matcher starts with ^ or (^|[.]) and ends with $, compiles, and matches a
    running node id, a handler type (`^agent$`), or a tool name: `^shell$`, or one of the two
    model question tools R21 refuses (invariants-graph.md, the hooks rows; invariants-merge.md,
    Reporting).
    """
    out = []
    names = running | {"agent", "shell", *NO_HUMAN_TOOLS}
    for hook in hooks:
        matcher = hook.get("matcher")
        if matcher is None:
            continue
        label = f"{hook.get('event', '?')} {matcher}"
        if not (matcher.startswith("^") or matcher.startswith("(^|[.])")) or not matcher.endswith("$"):
            out.append(("R5", label, "matcher is not anchored with ^ or (^|[.]) and $"))
            continue
        try:
            rx = re.compile(matcher)
        except re.error as exc:
            out.append(("R5", label, f"matcher does not compile: {exc}"))
            continue
        if not any(rx.search(n) for n in names):
            out.append(("R5", label, "matcher matches no running node id"))
    return out


def r6_script_text(nodes_raw: dict[str, str], raw_lines: list[str]) -> list[tuple]:
    """R6: no line inside a script= attribute starts with `#` after its indentation, and no
    backslash other than \\" appears anywhere in the .fabro file, comments included (invariants-
    graph.md, the syntax rows: `#` is a DOT comment; `\\"` is the only backslash).
    """
    out = []
    for nid, script in nodes_raw.items():
        for line in script.splitlines():
            if line.lstrip().startswith("#"):
                out.append(("R6", nid, "a line of script starts with #"))
                break
    for lineno, line in enumerate(raw_lines, 1):
        if re.search(r'\\(?!")', line):
            out.append(("R6", f"line {lineno}", "a backslash other than \\\" in the .fabro file"))
    return out


def r7_checkpoint_hooks(package: str, root: Graph, phases: list[Graph], import_ids: dict[str, str],
                        hooks: list[dict]) -> list[tuple]:
    """R7: each graph that runs a review-merge report node, imported or its own copy (ralph's),
    has a checkpoint_saved hook for it (invariants-merge.md, Reporting). R7_EXCEPTIONS names the
    omitted ones.
    """
    out = []
    saved = [h for h in hooks if h.get("event") == "checkpoint_saved" and h.get("matcher")]
    targets = [(report, report) for report in REPORT_NODES if report in root.nodes]
    for x, phase in import_ids.items():
        graph = next(g for g in phases if g.name == phase)
        targets += [(report, f"{x}.{report}") for report in REPORT_NODES if report in graph.nodes]
    for report, target in targets:
        if (package, report) in R7_EXCEPTIONS:
            continue
        if not any(re.search(h["matcher"], target) for h in saved):
            out.append(("R7", report, f"no checkpoint_saved hook for {target}"))
    return out


def r11_io_hooks(package: str, toml: dict, import_ids: dict[str, str], manifest: dict | None,
                 hooks: list[dict]) -> list[tuple]:
    """R11: a package that declares the `io` MCP server has the `io-stage` hook (stage_start on
    ^agent$, `fabro-io stage`) and the `git-guard` hook (pre_tool_use on ^shell$, `fabro-io
    git-guard`), and every stage with Sealed paths in the Stage manifest is matched by a
    pre_tool_use hook that runs `fabro-io guard` (invariants-graph.md, Stage I/O). Without
    io-stage no stage has a visit, so every receipt gate reads every agent stage as a miss.
    """
    mcps = ((toml.get("run") or {}).get("agent") or {}).get("mcps") or {}
    if "io" not in mcps:
        return []
    out = []

    def has(event: str, target: str, script: str) -> bool:
        return any(h.get("event") == event and h.get("matcher") and re.search(h["matcher"], target)
                   and script in h.get("script", "") for h in hooks)

    if not has("stage_start", "agent", "fabro-io stage"):
        out.append(("R11", "io-stage", "no stage_start hook runs `fabro-io stage` on ^agent$"))
    if not has("pre_tool_use", "shell", "fabro-io git-guard"):
        out.append(("R11", "git-guard", "no pre_tool_use hook runs `fabro-io git-guard` on ^shell$"))
    if manifest is None:
        return out
    sealed = [sid for sid, st in ((manifest.get("workflows") or {}).get(package) or {}).get("stages", {}).items()
              if st.get("sealed")]
    for x, phase in import_ids.items():
        stages = (manifest.get("phases") or {}).get(phase) or {}
        sealed += [f"{x}.{sid}" for sid, st in stages.items() if isinstance(st, dict) and st.get("sealed")]
    for sid in sealed:
        if not has("pre_tool_use", sid, "fabro-io guard"):
            out.append(("R11", sid, "has Sealed paths but no pre_tool_use hook runs `fabro-io guard` on it"))
    return out


def r8_routing(nodes_raw: dict[str, dict[str, str]]) -> list[tuple]:
    """R8: a command node whose script contains context_updates declares output_schema="routing",
    and a node that declares it prints context_updates (invariants-graph.md, the routing row).
    The rule moved here from ops/check-routing-schemas.py (D6).
    """
    out = []
    for nid, attrs in nodes_raw.items():
        script = attrs.get("script")
        if script is None:
            continue
        declares = attrs.get("output_schema") == "routing"
        prints = "context_updates" in script
        if declares and not prints:
            out.append(("R8", nid, "declares output_schema routing but never prints context_updates"))
        elif prints and not declares:
            out.append(("R8", nid, "prints context_updates but declares no output_schema routing"))
    return out


def r9_needs_human_reason(graph: Graph) -> list[tuple]:
    """R9: every edge into mark_needs_human lands on a node that records a reason for the stage
    that failed into it. A failed agent node writes none, so the sink derives it from the
    engine's failure_signature (stdin_source) and writes both reason files (issue #19,
    invariants-merge.md). A sink that does not leaves the PR labelled with `unspecified`.
    """
    sinks = {b for _, b, _ in graph.edges if b.rsplit(".", 1)[-1] == "mark_needs_human"}
    out = []
    for nid in sorted(sinks):
        attrs = graph.nodes.get(nid, {})
        script = attrs.get("script", "")
        derives = (attrs.get("stdin_source") == "failure_signature"
                   and "$SIG" in script
                   and "> /tmp/fabro/needs_human_reason" in script
                   and "> /tmp/fabro/merge_block_reason" in script)
        if not derives:
            out.append(("R9", nid, "has edges into it but does not derive a reason from "
                                   'stdin_source="failure_signature" and write needs_human_reason '
                                   "and merge_block_reason"))
    return out


def r12_fallback_edge(graph: Graph) -> list[tuple]:
    """R12: every node with an outgoing edge has at least one edge without a condition.
    `fabro validate` rejects the graph otherwise (all_conditional_edges), and only
    `make check-host` runs it; ralph's `stop_reason` reached `main` that way. A labelled edge
    of a human gate has no condition, so it counts as the fallback.
    """
    conditional: dict[str, bool] = {}
    for a, _, attrs in graph.edges:
        conditional[a] = conditional.get(a, True) and bool(attrs.get("condition"))
    return [("R12", nid, "every outgoing edge has a condition; add an unconditional fallback edge")
            for nid, every in sorted(conditional.items()) if every]


# ---------------------------------------------------------------------------
# R13/R14: which stages run on a coder box, and no -bg fallback (more-local-inference)
# ---------------------------------------------------------------------------

# The box-plan trial's arm (docs/plan-box-trial/), written as the stylesheet renders it.
# `ops/fabro-io/src/boxclaim.rs` hard-codes the same arithmetic, so `"plan-arm"` stage's
# condition must be exactly this string.
ARM_RULE = "(inputs.issue_number | default(0) | int) // 2 % 2 == 1"

# `%` appears inside the arm rule's arithmetic (`// 2 % 2`), so the condition may hold one;
# the tempered run stops at the `%}` that closes the directive.
STYLE_DIRECTIVE = re.compile(r"\{%\s*(if\b(?:(?!%\}).)*|else|endif)\s*%\}")
STYLE_RULE = re.compile(r"([^\s{}]+)\s*\{([^}]*)\}")
STYLE_MODEL = re.compile(r"\bmodel\s*:\s*([^;]+)")
BOX_LITERAL = re.compile(r"coders-[a-z0-9]+")


def style_nodes(text: str) -> list[tuple]:
    """The stylesheet as ('text', s) and ('if', condition, then_nodes, else_nodes) nodes."""
    root: list[tuple] = []
    stack: list[tuple[str, list, list, bool]] = []
    pos = 0

    def target() -> list[tuple]:
        if not stack:
            return root
        _, then_nodes, else_nodes, in_else = stack[-1]
        return else_nodes if in_else else then_nodes

    for m in STYLE_DIRECTIVE.finditer(text):
        piece = text[pos:m.start()]
        if piece.strip():
            target().append(("text", piece))
        pos = m.end()
        kind = m.group(1)
        if kind.startswith("if"):
            stack.append((" ".join(kind[2:].split()), [], [], False))
        elif kind == "else":
            if not stack:
                raise ReaderError("{% else %} outside an {% if %} in model_stylesheet")
            condition, then_nodes, else_nodes, _ = stack.pop()
            stack.append((condition, then_nodes, else_nodes, True))
        else:
            if not stack:
                raise ReaderError("{% endif %} outside an {% if %} in model_stylesheet")
            condition, then_nodes, else_nodes, _ = stack.pop()
            target().append(("if", condition, then_nodes, else_nodes))
    piece = text[pos:]
    if piece.strip():
        target().append(("text", piece))
    if stack:
        raise ReaderError("unterminated {% if %} in model_stylesheet")
    return root


def stylesheet_variants(stylesheet: str) -> list[tuple[dict[str, bool], str]]:
    """(the `{% if %}` expressions that hold, the text they render) for every branch.

    A stylesheet renders per branch: `backlog`'s `.plan` rule resolves to the coder pool
    when the box-plan trial's arm holds and to glm-5.3 when it does not. Both renderings
    have to be known to tell a `"plan-arm"` stage from an unconditional one.
    """
    def walk(nodes: list[tuple], holds: dict[str, bool]) -> list[tuple[dict[str, bool], str]]:
        results: list[tuple[dict[str, bool], str]] = [(holds, "")]
        for node in nodes:
            if node[0] == "text":
                results = [(h, t + node[1]) for h, t in results]
                continue
            _, condition, then_nodes, else_nodes = node
            expanded: list[tuple[dict[str, bool], str]] = []
            for h, t in results:
                expanded += [(bh, t + bt) for bh, bt in walk(then_nodes, {**h, condition: True})]
                expanded += [(bh, t + bt) for bh, bt in walk(else_nodes, {**h, condition: False})]
            results = expanded
        return results

    return walk(style_nodes(stylesheet), {})


def style_rules(text: str) -> dict[str, str]:
    """{selector without its dot, or '*': model} for one rendering of a stylesheet."""
    out: dict[str, str] = {}
    for m in STYLE_RULE.finditer(text):
        model = STYLE_MODEL.search(m.group(2))
        if model is None:
            continue
        selector = m.group(1)
        out["*" if selector == "*" else selector.lstrip(".")] = model.group(1).strip()
    return out


def resolve_models(attrs: dict[str, str],
                   variants: list[tuple[dict[str, bool], dict[str, str]]]) -> list[tuple[dict[str, bool], str]]:
    """[(branch that holds, the model the node gets there)] for every branch.

    The last class listed with a rule wins, and a node with no class, or a class with no
    rule, inherits the stylesheet's `*` rule -- which is how fabro resolves it.
    """
    classes = [c.strip().lstrip(".") for c in (attrs.get("class") or "").split(",") if c.strip()]
    out: list[tuple[dict[str, bool], str]] = []
    for holds, rules in variants:
        model = None
        for name in classes:
            if name in rules:
                model = rules[name]
        if model is None:
            model = rules.get("*", "")
        out.append((holds, model))
    return out


def is_coder_pool(model: str) -> bool:
    """Does this model value come from the run's `coder_pool` input?"""
    return "inputs.coder_pool" in model or "inputs.model_pool" in model


def box_mode(resolved: list[tuple[dict[str, bool], str]]) -> tuple[str | None, str | None]:
    """The stage's box value from its per-branch models, or (None, why) when unsupported.

    `true`: the box in every branch. `false`: in none. `plan-arm`: in exactly the branch
    where `ARM_RULE` holds, which pins the arithmetic `box-claim` hard-codes.
    """
    on = [holds for holds, model in resolved if is_coder_pool(model)]
    if not on:
        return "false", None
    if len(on) == len(resolved):
        return "true", None
    conditions = {condition for holds in on for condition in holds}
    if len(conditions) != 1:
        return None, "resolves to the coder pool under more than one condition"
    condition = next(iter(conditions))
    if {holds[condition] for holds in on} != {True} or \
            {holds.get(condition, False) for holds, model in resolved if not is_coder_pool(model)} != {False}:
        return None, f"resolves to the coder pool on both sides of {condition!r}"
    if condition != ARM_RULE:
        return None, f"is on the box under {condition!r}, which is not the arm rule {ARM_RULE!r}"
    return "plan-arm", None


def manifest_boxes(package: str, manifest: dict | None,
                   import_ids: dict[str, str]) -> dict[str, object]:
    """{stage id: its `box` value flattened for this package}, from the source manifest.

    A phase stage carries a per-importer map: an imported phase renders with the importing
    workflow's stylesheet, so its box-ness depends on the importer.
    """
    if manifest is None:
        return {}
    out: dict[str, object] = {}

    def flatten(spec: dict) -> object:
        box = spec.get("box", MISSING_BOX)
        if isinstance(box, dict):
            return box.get(package, MISSING_BOX)
        return box

    own = ((manifest.get("workflows") or {}).get(package) or {}).get("stages", {})
    for sid, spec in own.items():
        out[sid] = flatten(spec)
    for import_id, phase in import_ids.items():
        for sid, spec in ((manifest.get("phases") or {}).get(phase) or {}).items():
            out[f"{import_id}.{sid}"] = flatten(spec)
    return out


# The `box` key is absent, rather than `false`, when nobody decided the stage.
MISSING_BOX = object()


def r13_box_stages(package: str, root: Graph, nodes: dict[str, dict[str, str]],
                   import_ids: dict[str, str], manifest: dict | None) -> list[tuple]:
    """R13: the Stage manifest's `box` values and the stylesheets agree (invariants-graph.md,
    the box-stage row; more-local-inference C1).

    The stylesheets decide where a stage runs; the manifest says it. This checks the two
    ways they can disagree -- a stage marked `true` that a class sends to a hosted model, and
    one marked `false` that a class sends to the box -- and that every agent node has a
    `box` at all. It also rejects a node that resolves to a literal `coders-*` model, because
    such a node runs on box-a whatever the run's lease and no claim can cover it.

    Without a Stage manifest there is nothing to keep in step, so the rule is silent: the
    fixtures of R1-R12 carry none.
    """
    if manifest is None:
        return []
    variants = [(holds, style_rules(text)) for holds, text in
                stylesheet_variants(root.graph_attrs.get("model_stylesheet", ""))]
    expected = manifest_boxes(package, manifest, import_ids)
    out: list[tuple] = []
    for nid, attrs in nodes.items():
        if not is_agent_stage(attrs):
            continue
        resolved = resolve_models(attrs, variants)
        literal = sorted({m for _, m in resolved if BOX_LITERAL.fullmatch(m)})
        if literal:
            out.append(("R13", nid, f"resolves to the literal box model {literal[0]}; "
                                     "it runs on that box whatever the lease, and no claim can cover it"))
        mode, why = box_mode(resolved)
        if mode is None:
            out.append(("R13", nid, why))
        want = expected.get(nid, MISSING_BOX)
        if want is MISSING_BOX:
            out.append(("R13", nid, "agent node has no `box` in the Stage manifest"))
        elif mode is not None and mode != box_name(want):
            out.append(("R13", nid, f"resolves to box={mode} but the Stage manifest says {want!r}"))
    # A manifest entry for a node the graph does not have is a stale `box`. An entry that
    # names a node which is not an agent is the manifest generator's rule 1, not this one.
    for nid in expected:
        if nid not in nodes:
            out.append(("R13", nid, "has a `box` in the Stage manifest but the graph has no node with that id"))
    return out


def box_name(value: object) -> str:
    """The manifest's `box` value in the vocabulary [`box_mode`] returns.

    The source manifest writes `false`, `true` or `"plan-arm"`; JSON gives the first two
    back as booleans, so they need naming before they can be compared with a mode.
    """
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def is_agent_stage(attrs: dict[str, str]) -> bool:
    """An agent node, by the same test ops/fabro-io-manifest.py generates a stage from."""
    return "prompt" in attrs and attrs.get("shape", "") in ("", "box")


# Box stages with an output contract that `stage-end` must not run again: a missing result is
# normal there, or the stage cannot start from what a lost session leaves. Each names its reason.
STAGE_END_EXEMPT = {
    ("backlog", "coder"): "submits only a block (coder.md.j2); the diff is its result",
    ("backlog", "rework_t1"): "submits only a block (rework.md.j2); the diff is its result",
    ("pr-review", "rebase_agent_t1"): "starts only from a clean tree with no rebase in progress; "
                                      "rebase_gate resets what a lost session leaves, and tier 2 runs",
}

# Box agent stages deliberately not named by their package's `io-deadline` SPECS: a soft
# deadline there would not save the stage. Each entry carries its reason and its source, and R20
# fails a box agent stage that is in neither its SPECS nor this table — a deliberate exclusion
# costs a line here, not a retro issue (#118; ADR 0019 D3, which puts the exceptions in this file).
DEADLINE_EXEMPT = {
    # A cut-off Iteration submits `progress`, which `record` counts as a miss, and two misses
    # move the Task to a hosted rung — a deadline would demote Tasks, not save them (#96, and
    # the comment above ralph's hook).
    ("ralph", "iterate_t1"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                             "two misses move the Task to a hosted rung (#96)",
    ("ralph", "iterate_t2"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                             "two misses move the Task to a hosted rung (#96)",
    ("ralph", "iterate_t3"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                             "two misses move the Task to a hosted rung (#96)",
    ("ralph", "iterate_t4"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                             "two misses move the Task to a hosted rung (#96)",
    ("ralph-v2", "iterate_t1"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                                "two misses move the Task to a hosted rung (#96)",
    ("ralph-v2", "iterate_t2"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                                "two misses move the Task to a hosted rung (#96)",
    ("ralph-v2", "iterate_t3"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                                "two misses move the Task to a hosted rung (#96)",
    ("ralph-v2", "iterate_t4"): "a cut-off Iteration submits `progress`, a miss in `record`'s accounting; "
                                "two misses move the Task to a hosted rung (#96)",
    # The coder family's result is the diff: a cut-off visit still leaves its block, the timeout
    # costs no miss, and the retry keeps the tree — the iterate accounting above (#118).
    ("backlog", "coder"): "submits only a block (coder.md.j2); the diff is its result and the retry "
                          "keeps the tree (#118)",
    ("backlog", "rework_t1"): "submits only a block (rework.md.j2); the diff is its result and the retry "
                              "keeps the tree (#118)",
    # A cut-off leaves the working tree mid-rebase or mid-conflict, which the next command node
    # reads as a broken tree — the tree is the result, so forcing a submit saves nothing (#118).
    ("backlog", "resolve_merge"): "a cut-off leaves the tree mid-conflict, which the next command "
                                  "node reads as a broken tree; the tree is the result (#118)",
    ("backlog", "review_merge.refute_fix"): "a cut-off leaves the tree mid-fix, which the next command "
                                            "node reads as a broken tree; the tree is the result (#118)",
    ("backlog", "review_merge.resolve_base"): "a cut-off leaves the tree mid-conflict, which the next "
                                              "command node reads as a broken tree; the tree is the "
                                              "result (#118)",
    ("pr-review", "rebase_agent_t1"): "a cut-off leaves the tree mid-rebase, which rebase_gate reads "
                                      "as a broken tree; the tree is the result (#118)",
    ("pr-review", "review_merge.refute_fix"): "a cut-off leaves the tree mid-fix, which the next command "
                                              "node reads as a broken tree; the tree is the result (#118)",
    ("pr-review", "review_merge.resolve_base"): "a cut-off leaves the tree mid-conflict, which the next "
                                                "command node reads as a broken tree; the tree is "
                                                "the result (#118)",
    ("ralph", "resolve_base"): "a cut-off leaves the tree mid-conflict, which the next command node "
                                "reads as a broken tree; the tree is the result (#118)",
    ("ralph-v2", "resolve_base"): "a cut-off leaves the tree mid-conflict, which the next command node "
                                   "reads as a broken tree; the tree is the result (#118)",
    ("ralph-v2", "resolve_merge"): "a cut-off leaves the tree mid-conflict, which the next command "
                                    "node reads as a broken tree; the tree is the result (#118)",
    # 15m with no retry: a deadline needs MIN + 10m inside 15m, leaving a minute-scale budget that
    # would refuse most visits — the node's own timeout is the bound (#118).
    ("ralph", "learn"): "15m with max_retries=0; a MIN + 10m margin leaves a minute-scale budget that "
                         "would refuse most visits, so the timeout is the bound (#118)",
    ("ralph-v2", "learn"): "15m with max_retries=0; a MIN + 10m margin leaves a minute-scale budget "
                            "that would refuse most visits, so the timeout is the bound (#118)",
    # A leased-box package whose stages run 15–40m: a lost visit fails the run closed and the
    # scheduler's sharpen queue re-leases the issue, and `preserve` refuses a partial rewrite by
    # contract — a forced submit saves no visit (#118; invariants-sharpen.md, D22's miss rule).
    ("issue-sharpen", "comprehend"): "a lost visit fails the run closed and the sharpen queue "
                                     "re-leases the issue; a forced submit saves no visit (#118)",
    ("issue-sharpen", "draft"): "a lost visit fails the run closed and the sharpen queue re-leases "
                                 "the issue; a forced submit saves no visit (#118)",
    ("issue-sharpen", "preserve"): "refuses a partial rewrite by contract, so a forced submit is "
                                    "refused anyway (#118; invariants-sharpen.md, D22)",
    ("issue-sharpen", "recheck"): "a lost visit fails the run closed and the sharpen queue "
                                   "re-leases the issue; a forced submit saves no visit (#118)",
    ("issue-sharpen", "verify"): "a lost visit fails the run closed and the sharpen queue "
                                  "re-leases the issue; a forced submit saves no visit (#118)",
    # A background-lane package (ADR 0031): its run fills a coder loop's gap, only a succeeded
    # run's outcome is consumed, and a lost visit costs the gap, not the issue — the lane fires
    # the next package in the next gap (#118).
    ("issue-precheck", "check"): "only a succeeded run's outcome is consumed; a lost visit costs "
                                 "the gap, not the issue (#118; ADR 0031)",
    ("context-pack", "gather"): "only a succeeded run's outcome is consumed; a lost visit costs "
                                 "the gap, not the issue (#118; ADR 0031)",
    ("box-noop", "work"): "only a succeeded run's outcome is consumed; a lost visit costs the gap, "
                           "not the issue (#118; ADR 0031)",
    ("precheck-calibration", "check"): "only a succeeded run's outcome is consumed; a lost visit "
                                       "costs the gap, not the issue (#118; ADR 0031)",
    ("flaky-investigation", "investigate"): "only a succeeded run's outcome is consumed; a lost "
                                            "visit costs the gap, not the issue (#118; ADR 0031)",
    ("repo-orientation", "map"): "only a succeeded run's outcome is consumed; a lost visit costs "
                                  "the gap, not the issue (#118; ADR 0031)",
}


def must_submit(package: str, manifest: dict | None, import_ids: dict[str, str]) -> list[str]:
    """The box stages of `package` that `stage-end` runs again without a result, sorted by id."""
    if manifest is None:
        return []
    specs = dict(((manifest.get("workflows") or {}).get(package) or {}).get("stages", {}))
    for import_id, phase in import_ids.items():
        for sid, spec in ((manifest.get("phases") or {}).get(phase) or {}).items():
            specs[f"{import_id}.{sid}"] = spec
    boxes = manifest_boxes(package, manifest, import_ids)
    return sorted(sid for sid, spec in specs.items()
                  if boxes.get(sid) in (True, "plan-arm") and spec.get("output")
                  and (package, sid) not in STAGE_END_EXEMPT)


def stage_end_hooks(stages: list[str]) -> list[dict]:
    """The two hooks R18 wants for these stages, as `[[run.hooks]]` tables."""
    matcher = "^(" + "|".join(s.replace(".", "[.]") for s in stages) + ")$"
    script = f"fabro-io stage-end {' '.join(stages)}; exit 0"
    return [
        {"id": "io-stage-complete", "event": "stage_complete", "matcher": matcher,
         "blocking": False, "sandbox": True, "timeout": "30s", "script": script},
        {"id": "io-stage-end", "event": "edge_selected", "matcher": matcher,
         "blocking": True, "sandbox": True, "timeout": "30s", "script": script},
    ]


def r18_stage_end_hooks(package: str, hooks: list[dict], import_ids: dict[str, str],
                        manifest: dict | None) -> list[tuple]:
    """R18: a package with box stages that must submit carries exactly the two `stage-end` hooks
    for exactly those stages, and no other package runs `fabro-io stage-end`
    (invariants-graph.md, the stage-end rows; #93).

    The box model sometimes ends a session on a malformed tool call printed as text, which fabro
    takes as the answer. `stage_complete` marks the visit and `edge_selected` sends a marked
    visit with no result back to the same node. `blocking` differs on purpose: fabro awaits both,
    ignores the first one's decision, and reads an override only from a blocking hook.
    """
    stages = must_submit(package, manifest, import_ids)
    want = stage_end_hooks(stages) if stages else []
    have = [h for h in hooks if "fabro-io stage-end" in (h.get("script") or "")]
    out: list[tuple] = []
    for hook in want:
        if hook not in have:
            out.append(("R18", hook["id"], f"missing or not exactly the hook for {' '.join(stages)}"))
    for hook in have:
        if hook not in want and hook.get("id") not in {h["id"] for h in want}:
            out.append(("R18", hook.get("id") or "hook",
                        "runs `fabro-io stage-end`, but is not one of the two hooks R18 allows"))
    if len(have) > len(want) and not out:
        out.append(("R18", "io-stage-end", "a stage-end hook appears more than once"))
    return out


# The soft deadline's hook line (#97): the script is the exit-code wrapper around
# `fabro-io deadline`, which exits 2 to block and must never fail a stage by any other code.
DEADLINE_SCRIPT = re.compile(r"fabro-io deadline ((?:\S+ )*\S+); \[ \$\? -eq 2 \] && exit 2; exit 0")
DEADLINE_SPEC = re.compile(r"([A-Za-z0-9_.\-]+)=([1-9][0-9]*)(?:/([1-9][0-9]*))?")
# Minutes the node's own timeout must exceed the soft deadline by: the model needs time after
# the refusal to read it, call `submit` and have the result validated.
DEADLINE_MARGIN_MIN = 10


def r20_soft_deadline(package: str, hooks: list[dict], root: Graph, manifest: dict | None,
                      import_ids: dict[str, str]) -> list[tuple]:
    """R20: a `fabro-io deadline` hook is the exact hook, names only box agent stages of the root
    graph, and leaves each one time to submit before its node timeout (invariants-graph.md, the

    The hook refuses every tool call but `submit` and `inputs` once a stage has run past its
    minutes, so the model submits what it has instead of reasoning into the node's wall-clock
    timeout and losing it. The hook's fields are fixed because a wrong one fails silently: a
    non-blocking hook cannot refuse anything, a hook outside the sandbox cannot see
    `stage.json`, and a script that does not turn exit 2 into exit 2 (or turns every other code
    into 0) stops the stage on a hook error. The matcher is the listed nodes and no others. A
    hosted stage may not be listed: no box is serving it, so the deadline is for a reason that
    does not apply. `MIN + 10` minutes must fit inside the node's `timeout`, so the refusal
    arrives while the node can still finish, and `RERUN_MIN` is at most `MIN` because a `stage-end`
    re-run follows a session that already spent its time. A package with no hook passes the
    hook-shape checks, but not the coverage rule: every box agent stage of the root graph must
    be named by its package's one hook or present in `DEADLINE_EXEMPT` with its reason and
    source, and R20 fails a stage in neither place (#118).
    """
    have = [h for h in hooks if re.search(r"fabro-io\s+deadline", h.get("script") or "")]
    out: list[tuple] = []
    specs: list[tuple[str, int, int]] = []
    if have:
        for extra in have[1:]:
            out.append(("R20", extra.get("id") or "hook", "is a second `fabro-io deadline` hook; a package has one"))
        hook = have[0]
        hid = hook.get("id") or "hook"
        for key, want in (("event", "pre_tool_use"), ("blocking", True), ("sandbox", True), ("timeout", "5s")):
            if hook.get(key) != want:
                out.append(("R20", hid, f"has {key}={hook.get(key)!r}, not {want!r}"))
        match = DEADLINE_SCRIPT.fullmatch((hook.get("script") or "").strip())
        if match is None:
            out.append(("R20", hid, "script is not `fabro-io deadline SPECS; [ $? -eq 2 ] && exit 2; exit 0`"))
        else:
            for arg in match.group(1).split(" "):
                spec = DEADLINE_SPEC.fullmatch(arg)
                if spec is None:
                    out.append(("R20", hid, f"SPEC {arg!r} is not NODE=MIN or NODE=MIN/RERUN_MIN in positive minutes"))
                    continue
                minutes = int(spec.group(2))
                specs.append((spec.group(1), minutes, int(spec.group(3) or minutes)))
            nodes = [node for node, _, _ in specs]
            if len(set(nodes)) != len(nodes):
                out.append(("R20", hid, "names a node more than once"))
            if nodes != sorted(nodes):
                out.append(("R20", hid, "SPECS are not sorted by node id"))
            if hook.get("matcher") != "^(" + "|".join(sorted(nodes)) + ")$":
                out.append(("R20", hid, f"matcher is not exactly the SPEC nodes: {'^(' + '|'.join(sorted(nodes)) + ')$'}"))
    boxes = manifest_boxes(package, manifest, import_ids)
    covered = {node for node, _, _ in specs}
    for nid, attrs in sorted(root.nodes.items()):
        if not is_agent_stage(attrs) or boxes.get(nid) is not True or nid in covered:
            continue
        if (package, nid) in DEADLINE_EXEMPT:
            continue
        out.append(("R20", nid, "is a box agent stage named by no `io-deadline` SPEC and no "
                                 "exception-table entry; guard it or record the decision (#118)"))
    for node, minutes, rerun in specs:
        attrs = root.nodes.get(node)
        if attrs is None or not is_agent_stage(attrs):
            out.append(("R20", node, "is not an agent node of the package's root graph"))
            continue
        if boxes.get(node) is not True:
            out.append(("R20", node, f"is not a box stage (manifest `box` is {box_name(boxes.get(node, False))}); "
                                     "a hosted or arm-split stage has no box to wait on"))
        if rerun > minutes:
            out.append(("R20", node, f"RERUN_MIN {rerun} is larger than MIN {minutes}"))
        timeout = dur(attrs.get("timeout"))
        if timeout is None:
            out.append(("R20", node, f"timeout {attrs.get('timeout') or 'unset'} is not Ns, Nm or Nh, "
                                     "so the deadline has no wall-clock limit to stay inside"))
        elif (minutes + DEADLINE_MARGIN_MIN) * 60 > timeout:
            out.append(("R20", node, f"{minutes} + {DEADLINE_MARGIN_MIN} minutes does not fit inside "
                                     f"timeout {attrs['timeout']}"))
    return out


def is_agent_node(attrs: dict[str, str]) -> bool:
    """Whether fabro runs this node as an agent, and so gives it the tool list the question
    tools live in: a manifest agent stage (the same test `is_agent_stage` gives, which R13,
    R16, R17 and R20 use), an explicit `box`, or a node with no shape and no `script` (fabro's
    inference). An import node is not a node of this graph."""
    if "import" in attrs:
        return False
    return (is_agent_stage(attrs) or attrs.get("shape") == "box"
            or (attrs.get("shape") in (None, "") and "script" not in attrs))


def is_question_matcher(matcher: str) -> bool:
    """Whether a matcher names both of fabro's model question tools."""
    try:
        rx = re.compile(matcher)
    except re.error:
        return False
    return all(rx.fullmatch(tool) for tool in NO_HUMAN_TOOLS)


def r21_no_human_question(nodes: dict[str, dict[str, str]], hooks: list[dict]) -> list[tuple]:
    """R21: a package with an agent node carries one `no-human-question` hook that blocks
    fabro's model question tools, and a package with no agent node carries none
    (invariants-graph.md, the no-human-question row).

    A hook that is missing, non-blocking, out of the sandbox, or whose matcher misses one of
    the two tool names leaves a stage able to park on a person who is not there; a matcher
    that also names a node blocks every tool call in that node. The script must exit 2 and
    print `{"decision":"block",...}` on stdout, which is the only way the reason reaches the
    model (any other non-zero exit also blocks, but as `hook exited with code N`). A hook with
    another id but the right matcher is treated as this hook: reported as misplaced when it is
    the only one, and as a second hook when the right id is also present.
    """
    agents = sorted(nid for nid, attrs in nodes.items() if is_agent_node(attrs))
    have = [h for h in hooks if h.get("id") == NO_HUMAN_HOOK]
    strays = [h for h in hooks if h not in have and is_question_matcher(h.get("matcher") or "")]
    if not agents:
        return [("R21", h.get("id") or "hook", "a package with no agent node carries the hook")
                for h in have + strays]
    if not have:
        if strays:
            return [("R21", h.get("id") or "hook",
                     f"is the question hook under another id; R21 wants `{NO_HUMAN_HOOK}`")
                    for h in strays]
        return [("R21", NO_HUMAN_HOOK,
                 f"missing; {len(agents)} agent node(s) can ask a human who is not there")]
    out: list[tuple] = []
    for extra in have[1:] + strays:
        out.append(("R21", extra.get("id") or "hook", "is a second `no-human-question` hook; a package has one"))
    hook = have[0]
    for key, want in (("event", "pre_tool_use"), ("blocking", True), ("sandbox", False), ("timeout", "5s")):
        if hook.get(key) != want:
            out.append(("R21", NO_HUMAN_HOOK, f"has {key}={hook.get(key)!r}, not {want!r}"))
    matcher = hook.get("matcher") or ""
    try:
        rx = re.compile(matcher)
    except re.error as e:
        out.append(("R21", NO_HUMAN_HOOK, f"matcher is not a regex: {e}"))
        return out
    missing = [tool for tool in NO_HUMAN_TOOLS if rx.fullmatch(tool) is None]
    if missing:
        out.append(("R21", NO_HUMAN_HOOK, f"matcher does not match the tool(s) {', '.join(missing)}"))
    for nid in nodes:
        if rx.fullmatch(nid):
            out.append(("R21", NO_HUMAN_HOOK, f"matcher also matches the node {nid}, so every tool call there is blocked"))
    script = hook.get("script") or ""
    if "exit 2" not in script:
        out.append(("R21", NO_HUMAN_HOOK, "script does not exit 2, so the call proceeds"))
    if '"decision":"block"' not in script.replace(" ", ""):
        out.append(("R21", NO_HUMAN_HOOK, 'script does not print {"decision":"block",...} on stdout'))
    return out

# The coder loops: the packages whose box stages a `box-claim` hook must precede
# (more-local-inference D1, C4). `ralph-v2` is the trial's second arm (ADR 0034, E2): it is
# a coder loop from the day it exists, though nothing dispatches it until task 10.
CODER_LOOP_PACKAGES = ["backlog", "ralph", "ralph-v2", "pr-review"]

# The leased box packages (issue-sharpening C9, ADR 0033): a run the scheduler leases a coder
# pool, like an issue run, that is not a coder loop and not a background run. R15 leaves them to
# R17, which holds the claim hook exactly and every other rule a leased box run needs.
LEASED_BOX_PACKAGES = ["issue-sharpen"]

# C4's hook, field by field. `timeout` is 60 s against a 45 s command deadline, inside the
# root graphs' `stall_timeout` of 60m.
CLAIM_HOOK_SCRIPT = "fabro-io box-claim; exit 0"


def r15_claim_hooks(package: str, root: Graph | None, hooks: list[dict]) -> list[tuple]:
    """R15: each coder loop carries the `box-claim` hook exactly as C4 gives it and writes
    /tmp/fabro/box in `claim`; no other package runs `fabro-io box-claim`
    (invariants-graph.md, the background-package rows; more-local-inference C2, C4).

    A background package with the claim would cancel the background runs on its own box,
    its own run included, so the half that forbids it matters as much as the half that
    requires it in the four coder loops.
    """
    out: list[tuple] = []
    claim_hooks = [h for h in hooks if "fabro-io box-claim" in (h.get("script") or "")]
    if package in LEASED_BOX_PACKAGES:
        return out
    if package not in CODER_LOOP_PACKAGES:
        if claim_hooks:
            out.append(("R15", claim_hooks[0].get("id") or "hook",
                        "runs `fabro-io box-claim`, but this is not a coder loop: it would "
                        "cancel the background runs on its own box, its own included"))
        return out
    exact = any(
        h.get("id") == "box-claim"
        and h.get("event") == "stage_start"
        and h.get("matcher") == "^agent$"
        and h.get("blocking") is True
        and h.get("sandbox") is True
        and h.get("timeout") == "60s"
        and h.get("script") == CLAIM_HOOK_SCRIPT
        for h in hooks
    )
    if not exact:
        out.append(("R15", "box-claim",
                    "is missing or is not exactly the C4 hook: id box-claim, stage_start on "
                    f"^agent$, blocking, sandbox, timeout 60s, script {CLAIM_HOOK_SCRIPT!r}"))
    if len(claim_hooks) > 1:
        out.append(("R15", "box-claim", f"has {len(claim_hooks)} hooks that run `fabro-io box-claim`; a coder loop has one"))
    if root is not None and "/tmp/fabro/box" not in (root.nodes.get("claim") or {}).get("script", ""):
        out.append(("R15", "claim", "does not write /tmp/fabro/box, so the claim cannot know which box to free"))
    return out


# The only model a leased box package may name: the run's `model_pool`, the `-bg` row of the
# lease's box (C1, C9). A leased run takes the lease's own pool for its claim and `model_pool`
# for its model, so the two inputs differ by the `-bg` suffix.
LEASED_MODEL = re.compile(r"inputs\.model_pool\s*\|\s*default\('coders-[a-z0-9-]+-bg'\)")


def r17_leased_box_packages(package: str, root: Graph | None, nodes: dict[str, dict[str, str]],
                            hooks: list[dict], toml: dict | None, manifest: dict | None) -> list[tuple]:
    """R17: a leased box package runs only on its lease's box, claims it, and falls back nowhere
    (issue-sharpening C9, ADR 0033, D1).

    Every model it names is the run's `-bg` `model_pool`, every agent node has a class the
    stylesheet defines, and it carries exactly `ralph`'s `box-claim` hook and no `box-guard`
    (a leased run holds its box and a guard would cancel the run that owns it). It has no
    `[run.model.fallbacks]` table at all, never pushes a run branch, writes `/tmp/fabro/box` in
    `claim`, and every one of its agent stages is a box stage in the Stage manifest, so a
    background run on the same box yields to it.
    """
    if package not in LEASED_BOX_PACKAGES:
        return []
    out: list[tuple] = []
    run = ((toml or {}).get("run") or {})
    if "fallbacks" in (run.get("model") or {}):
        out.append(("R17", "fallbacks", "a leased box package has no [run.model.fallbacks] table: "
                                        "a failed stage must fail, never reach another model"))
    if (run.get("run_branch") or {}).get("enabled") is not False:
        out.append(("R17", "run_branch", "must set [run.run_branch] enabled = false"))
    exact = [h for h in hooks if h.get("id") == "box-claim"
             and h.get("event") == "stage_start" and h.get("matcher") == "^agent$"
             and h.get("blocking") is True and h.get("sandbox") is True
             and h.get("timeout") == "60s" and h.get("script") == CLAIM_HOOK_SCRIPT]
    claims = [h for h in hooks if "fabro-io box-claim" in (h.get("script") or "")]
    if len(exact) != 1 or len(claims) != 1:
        out.append(("R17", "box-claim",
                    "must carry exactly one hook that runs `fabro-io box-claim`, and it must be "
                    "ralph's: id box-claim, stage_start on ^agent$, blocking, sandbox, timeout "
                    f"60s, script {CLAIM_HOOK_SCRIPT!r}"))
    if any("fabro-io box-guard" in (h.get("script") or "") or h.get("id") == "box-guard" for h in hooks):
        out.append(("R17", "box-guard", "a leased run holds its box: a guard would cancel the run "
                                        "that owns it"))
    if root is None:
        return out
    variants = [(holds, style_rules(text)) for holds, text in
                stylesheet_variants(root.graph_attrs.get("model_stylesheet", ""))]
    for _, rules in variants:
        for selector, model in rules.items():
            if not LEASED_MODEL.search(model):
                out.append(("R17", "*" if selector == "*" else f".{selector}",
                            f"resolves to {model!r}; every model in a leased box package is the "
                            "run's -bg model_pool"))
    defined = {selector for _, rules in variants for selector in rules}
    expected = manifest_boxes(package, manifest, {}) if manifest is not None else {}
    for nid, attrs in nodes.items():
        if not is_agent_stage(attrs):
            continue
        classes = [c.strip().lstrip(".") for c in (attrs.get("class") or "").split(",") if c.strip()]
        if not classes or any(c not in defined for c in classes):
            out.append(("R17", nid, "an agent node needs a class the stylesheet defines"))
        if manifest is not None and expected.get(nid, MISSING_BOX) is not True:
            out.append(("R17", nid, "is not box: true in the Stage manifest, so a background "
                                    "run on its box would not yield to it"))
    if "/tmp/fabro/box" not in (root.nodes.get("claim") or {}).get("script", ""):
        out.append(("R17", "claim", "does not write /tmp/fabro/box, so the claim cannot know which box to free"))
    return out


# The box-only packages (more-local-inference D4, C5, C10): every agent stage runs on the
# run's box, `box-guard` runs before each of them, and nothing else does. Later tasks add
# their packages here.
BACKGROUND_PACKAGES = ["box-noop", "issue-precheck", "context-pack",
                       "precheck-calibration", "flaky-investigation", "repo-orientation"]

# The only model a background package may name: the run's `coder_pool`, whose scheduler set
# names end in `-bg` (C5).
BG_MODEL = re.compile(r"inputs\.coder_pool\s*\|\s*default\('coders-[a-z0-9-]+-bg'\)")

# C10's hook, field by field. 20 s deadline inside a 30 s hook timeout.
GUARD_HOOK_SCRIPT = "fabro-io box-guard; [ $? -eq 2 ] && exit 2; exit 0"

# What `box-guard` reads (C10 step 1-3): without these it logs one line and lets every stage
# run, so the hook is present and inert. An unset `{{ vars.X }}` fails the RunIntent at compile
# time instead, which is loud; a *missing key* is the silent one.
GUARD_ENV = ("FABRO_API_URL", "FABRO_BOX_HEALTH")


def r16_background_packages(package: str, root: Graph | None, nodes: dict[str, dict[str, str]],
                            hooks: list[dict], toml: dict | None = None) -> list[tuple]:
    """R16: a background package runs only on the box, guards itself, and writes its box
    (invariants-graph.md, Background packages; more-local-inference D4, D9, C5, C10).

    Every model it names -- the `*` rule, every class rule and therefore every agent node --
    must be the run's `-bg` coder pool, so no hosted stage can exist in one and no fallback
    can reach z.ai. It carries the `box-guard` hook exactly as C10 gives it, carries no
    `box-claim` hook (a claim there would cancel the background runs on its own box, its own
    included), and its `claim` writes /tmp/fabro/box for the guard to read. Its run branch
    never pushes on its own: `[run.run_branch]` says `enabled = false` or `push = false`.
    Left to fabro's default (or the target repository's `.fabro/project.toml`), a run branch
    pushes a checkpoint commit after every stage, which is a GitHub write in a run that may
    be cancelled anywhere (D9). A job that must push does it in its last node, as `backlog`
    does after `open_pr`.
    """
    if package not in BACKGROUND_PACKAGES:
        return []
    out: list[tuple] = []
    run_branch = ((toml or {}).get("run", {}) or {}).get("run_branch") or {}
    if run_branch.get("enabled") is not False and run_branch.get("push") is not False:
        out.append(("R16", "run_branch",
                    "a background package must set [run.run_branch] enabled = false or "
                    "push = false: the default pushes a checkpoint after every stage, a GitHub "
                    "write before the last node (D9)"))
    if root is not None:
        variants = [(holds, style_rules(text)) for holds, text in
                    stylesheet_variants(root.graph_attrs.get("model_stylesheet", ""))]
        for _, rules in variants:
            for selector, model in rules.items():
                if not BG_MODEL.search(model):
                    out.append(("R16", "*" if selector == "*" else f".{selector}",
                                f"resolves to {model!r}; every model in a background package is "
                                "the run's -bg coder pool, so no hosted stage can exist"))
        for nid, attrs in nodes.items():
            if not is_agent_stage(attrs):
                continue
            for _, model in resolve_models(attrs, variants):
                if not BG_MODEL.search(model):
                    out.append(("R16", nid, f"resolves to {model!r}; every agent stage of a "
                                            "background package runs on the box"))
                    break
    exact = any(
        h.get("id") == "box-guard"
        and h.get("event") == "stage_start"
        and h.get("matcher") == "^agent$"
        and h.get("blocking") is True
        and h.get("sandbox") is True
        and h.get("timeout") == "30s"
        and h.get("script") == GUARD_HOOK_SCRIPT
        for h in hooks
    )
    if not exact:
        out.append(("R16", "box-guard",
                    "is missing or is not exactly the C10 hook: id box-guard, stage_start on "
                    f"^agent$, blocking, sandbox, timeout 30s, script {GUARD_HOOK_SCRIPT!r}"))
    if any("fabro-io box-claim" in (h.get("script") or "") for h in hooks):
        out.append(("R16", "box-claim",
                    "a background package must not run `fabro-io box-claim`: it would cancel the "
                    "background runs on its own box, its own run included"))
    if root is None or "/tmp/fabro/box" not in (root.nodes.get("claim") or {}).get("script", ""):
        out.append(("R16", "claim",
                    "does not write /tmp/fabro/box, so box-guard cannot tell which box it is on"))
    # 2026-10-31: `flaky-investigation` and `repo-orientation` shipped without the three
    # variables `box-guard` reads. The hook was there, the checker passed, and the guard did
    # nothing: it logs and returns 0 when the pool or the box's `/health` URL is unknown. A
    # missing key is the silent failure; find it here.
    env = (((toml or {}).get("run") or {}).get("environment") or {}).get("env") or {}
    for key in GUARD_ENV:
        if key not in env:
            out.append(("R16", "box-guard env",
                        f"{key} is missing from [run.environment.env]; box-guard reads it and "
                        "does nothing without it"))
    return out


def is_bg_model(name: str) -> bool:
    """A background model name: the `-bg` row of a box's first pool — `coders-a-bg`, or
    `coders-c-bg` on the second box since the two-slot boxes — with or without a `provider:`
    prefix. A suffix test, so a new box needs no edit here."""
    return name.rsplit(":", 1)[-1].strip().endswith("-bg")


def r14_background_fallbacks(package: str, toml: dict) -> list[tuple]:
    """R14: no `[run.model.fallbacks]` key ends in `-bg`, and no `-bg` name is a fallback
    target (invariants-graph.md, the background-package rows; more-local-inference C5).

    A `-bg` name is a box's own model row. A fallback on it, or to it, is the one thing that
    lets a background stage reach a hosted model and spend credits the lane exists to save.
    """
    fallbacks = (((toml.get("run") or {}).get("model") or {}).get("fallbacks") or {})
    if not isinstance(fallbacks, dict):
        return []
    out: list[tuple] = []
    for key, targets in fallbacks.items():
        if is_bg_model(str(key)):
            out.append(("R14", key, "is a -bg model with a row of its own; a background stage "
                                    "must fail, never reach another model"))
        for target in targets if isinstance(targets, list) else [targets]:
            if is_bg_model(str(target)):
                out.append(("R14", key, f"falls back to the -bg model {target!r}"))
    return out


# --------------------------------------------------------------------------- #
# R19: ralph-v2's Task review loop (ADR 0034, docs/plans/ralph-v2 08 C4)
# --------------------------------------------------------------------------- #

# The two Task reviewers. `ralph-v2` is the only package with them, so R19 is silent for the
# others: it reads one graph by name rather than a package's rules.
TASK_REVIEW_STAGES = ("task_refute", "task_review")


def r19_task_review_loop(root: Path) -> list[tuple]:
    """R19: each Task reviewer has one check node that owns its retry, one hosted twin, and no
    other way out (docs/plans/ralph-v2 08 C4; ralph-v2 12's invariants-ralph rows).

    `max_retries=0` on both the stage and its twin is what makes one C4 "try" one session
    (P8): with a node retry, one try is two sessions and E13's three tries become nine. The
    check node is the only place a missing result is retried -- on the box, then once on the
    twin -- and the twin's class must resolve to a hosted model, because a hosted stage may not
    claim a box; its manifest `box` is `false` (R13 checks that half). Every edge out of the
    stage or the twin lands on the check, so no edge can route a missing result past it, and
    the check keeps an unconditional edge that is not a loop back: that is the escape a crashed
    check takes, which the gate reads from the missing `served` file.
    """
    graph_path = root / RALPH_V2_GRAPH
    if not graph_path.exists():
        return []
    graph = Graph(read_graph(graph_path.read_text()))
    variants = [(holds, style_rules(text)) for holds, text in
                stylesheet_variants(graph.graph_attrs.get("model_stylesheet", ""))]
    out: list[tuple] = []
    for stage in TASK_REVIEW_STAGES:
        check, twin = f"{stage}_check", f"{stage}_fb"
        attrs = graph.nodes.get(stage)
        if attrs is None or not is_agent_stage(attrs):
            out.append(("R19", stage, "is not an agent node of the graph"))
        elif attrs.get("max_retries") != "0":
            out.append(("R19", stage, f"sets max_retries={attrs.get('max_retries')!r}; "
                                      "its check node owns the retry, so this must be 0"))
        if "script" not in graph.nodes.get(check, {}):
            out.append(("R19", check, "is missing, so nothing owns the stage's retry"))
        twin_attrs = graph.nodes.get(twin)
        if twin_attrs is None or not is_agent_stage(twin_attrs):
            out.append(("R19", twin, "is missing: a reviewer with no valid result needs one hosted attempt"))
        else:
            if twin_attrs.get("max_retries") != "0":
                out.append(("R19", twin, f"sets max_retries={twin_attrs.get('max_retries')!r}; "
                                         "one hosted attempt is one session"))
            for _, model in resolve_models(twin_attrs, variants):
                if is_coder_pool(model) or BOX_LITERAL.fullmatch(model):
                    out.append(("R19", twin, f"resolves to {model!r}: the fallback reviewer is a "
                                             "hosted stage and may not claim a box"))
                    break
        for src, dst, _ in graph.edges:
            if src in (stage, twin) and dst != check:
                out.append(("R19", src, f"has an edge to {dst}; every edge out of it goes to {check}"))
        forward = [dst for src, dst, edge_attrs in graph.edges
                   if src == check and not edge_attrs.get("condition") and dst not in (stage, twin)]
        if not forward:
            out.append(("R19", check, "has no unconditional edge forward, so a check that crashed "
                                      "has no way out of the loop"))
    return out


# --------------------------------------------------------------------------- #
# R10: ralph's copies of backlog's entry nodes and the shared merge stage
# --------------------------------------------------------------------------- #
# ADR 0029 D4 / docs/ralph C8. `ralph` owns its merge stage, so its copies of the
# shared phase's command nodes and of backlog's entry nodes must not drift from their
# originals: a fix to a shared node now needs a decision about the copy, and this rule
# is what forces one. A row is (ralph node, original .fabro, original node id,
# replacements); the original's `script` with every replacement applied, in order, must
# equal the copy's, and every replacement's `old` must occur in the original exactly
# once. Attributes other than `script` (and `prompt`, for the prompt rows) are not
# compared: a label or a class may differ.
#
# A copy that must differ in a way a replacement cannot express is NOT in the table;
# its `//` comment above the node says why. `merge_prep` is `rm_setup` under another id,
# which is why the row's replacements are empty and the node text is not.

RALPH_GRAPH = ".fabro/workflows/ralph/workflow.fabro"
RALPH_V2_GRAPH = ".fabro/workflows/ralph-v2/workflow.fabro"

R10_COPIES: list[tuple[str, str, str, tuple[tuple[str, str], ...]]] = [
    ('claim', '.fabro/workflows/backlog/workflow.fabro', 'claim', (
    )),
    ('prep', '.fabro/workflows/backlog/workflow.fabro', 'prep', (
        ('echo 0 > /tmp/fabro/extra_round\necho 0 > /tmp/fabro/split_rounds\necho 0 > /tmp/fabro/tasks_coded\nrm -f /tmp/fabro/remainder.json /tmp/fabro/remainder_issue /tmp/fabro/stuck_reason.md',
         'echo 0 > /tmp/fabro/iterations\necho 0 > /tmp/fabro/post_iterations\necho 0 > /tmp/fabro/refute_visits\necho 0 > /tmp/fabro/final_fix_attempts\necho 0 > /tmp/fabro/plan_attempts\necho pre > /tmp/fabro/phase\nrm -f /tmp/fabro/remainder.json /tmp/fabro/remainder_issue /tmp/fabro/stuck_reason.md\nrm -f /tmp/fabro/loop_exhausted /tmp/fabro/progress.md /tmp/fabro/task-map.md\nrm -f /tmp/fabro/review_extra /tmp/fabro/review_rerun /tmp/fabro/criterion_checks.json /tmp/fabro/criterion_checks_tree'),
        ("else echo 'agent guide: could not write .codex/instructions.md' >&2; fi",
         'else echo \'agent guide: could not write .codex/instructions.md\' >&2; fi\njq -r \'.body // ""\' /tmp/fabro/issue.json 2>/dev/null | awk \'/^## Task map$/{s=1; next} s && /^## /{s=0} s && !/^[[:space:]]*$/{print}\' > /tmp/fabro/task-map.md\nif [ ! -s /tmp/fabro/task-map.md ]; then rm -f /tmp/fabro/task-map.md; fi'),
    )),
    ('excerpts', '.fabro/workflows/backlog/workflow.fabro', 'excerpts', (
    )),
    ('autofix', '.fabro/workflows/backlog/workflow.fabro', 'autofix', (
    )),
    ('check', '.fabro/workflows/backlog/workflow.fabro', 'validate', (
        ('rm -f /tmp/fabro/rework.prev /tmp/fabro/task_check.json /tmp/fabro/task_check_error.log',
         'rm -f /tmp/fabro/check_ok /tmp/fabro/rework.prev /tmp/fabro/task_check.json /tmp/fabro/task_check_error.log'),
        ("echo 'task validation: mode='$MODE' reason='$REASON' ok='$OK'",
         'if [ "$OK" = true ]; then echo 1 > /tmp/fabro/check_ok; fi\necho \'task validation: mode=\'$MODE\' reason=\'$REASON\' ok=\'$OK\''),
    )),
    ('resolve_merge_gate', '.fabro/workflows/backlog/workflow.fabro', 'resolve_merge_gate', (
    )),
    ('final_merge', '.fabro/workflows/backlog/workflow.fabro', 'final_merge', (
    )),
    ('hygiene', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'hygiene', (
    )),
    ('open_pr', '.fabro/workflows/backlog/workflow.fabro', 'open_pr', (
        ('N=$(jq -r .number /tmp/fabro/issue.json)\nT=$(cat /tmp/fabro/pr_title.txt)',
         'N=$(jq -r .number /tmp/fabro/issue.json)\nT=$(cat /tmp/fabro/pr_title.txt)\nif [ -s /tmp/fabro/loop_exhausted ]; then\n  { echo; echo \'### Unmet criteria\'; echo; echo \'The loop ran out before these Tasks passed, so this pull request must not merge automatically:\'; echo; jq -r \'.[] | select(.status != "passed") | "- " + (.title // .id) + " (" + (.status // "open") + ")"\' /tmp/fabro/tasks.json; } >> /tmp/fabro/pr_body.md\nfi'),
    )),
    ('file_remainder', '.fabro/workflows/backlog/workflow.fabro', 'file_remainder', (
    )),
    ('pr_handoff', '.fabro/workflows/backlog/workflow.fabro', 'pr_handoff', (
        ('MM=watch\nif [ "$(cat /tmp/fabro/lane 2>/dev/null || echo standard)" = fast ] && [ ! -e /tmp/fabro/remainder_kind ]; then',
         'echo post > /tmp/fabro/phase\nMM=watch\nif false; then'),
        ('echo $MM > /tmp/fabro/merge_mode',
         'echo $MM > /tmp/fabro/merge_mode'),
    )),
    ('merge_prep', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'rm_setup', (
    )),
    ('deliver', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'deliver', (
    )),
    ('merge_gate', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'merge_gate', (
    )),
    ('watch_checks', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'watch_checks', (
        ('    if [ "$NOW" -ge "$DL" ]; then blocked \'The 60-minute merge budget is exhausted; the merge phase was abandoned before CI settled.\'; fi',
         '    if [ "$NOW" -ge "$DL" ]; then\n      printf \'%s\' \'The 60-minute merge budget ran out with CI still pending, so the pull request was approved and handed to merge-queue.\' > /tmp/fabro/merge_block_reason\n      echo \'{"context_updates":{"checks_ok":false,"checks_blocked":false,"checks_deadline":true,"gh_fix_attempts":\'$A\'}}\'\n      exit 0\n    fi'),
        ("    if [ $((NOW - T0)) -ge 2820 ]; then blocked 'CI had not settled after 47 minutes of waiting for checks; the merge phase stopped before its watch timeout. A human can merge this PR once its checks are green.'; fi",
         '    if [ $((NOW - T0)) -ge 2820 ]; then\n      printf \'%s\' \'CI had not settled after 47 minutes, so the pull request was approved and handed to merge-queue rather than blocking it.\' > /tmp/fabro/merge_block_reason\n      echo \'{"context_updates":{"checks_ok":false,"checks_blocked":false,"checks_deadline":true,"gh_fix_attempts":\'$A\'}}\'\n      exit 0\n    fi'),
    )),
    ('merge', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'merge', (
    )),
    ('remerge_base', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'remerge_base', (
        ('    echo 1 > /tmp/fabro/resolve_base_attempts\n    git rev-parse HEAD > /tmp/fabro/resolve_base_pre',
         '    echo 1 > /tmp/fabro/resolve_base_attempts\n    PI=$(cat /tmp/fabro/post_iterations 2>/dev/null || echo 0)\n    case "$PI" in \'\' | *[!0-9]*) PI=0 ;; esac\n    echo $((PI + 1)) > /tmp/fabro/post_iterations\n    git rev-parse HEAD > /tmp/fabro/resolve_base_pre'),
    )),
    ('resolve_base_gate', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'resolve_base_gate', (
        ('resolved the conflict; validate, the diff-hygiene counters and the refuter then ran again on the result.',
         'resolved the conflict; the final validation, the diff-hygiene counters and the review then ran again on the result.'),
    )),
    ('report_merged', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'report_merged', (
        ('echo merged > /tmp/fabro/review_merge_outcome',
         'echo report_merged > /tmp/fabro/ending\necho merged > /tmp/fabro/review_merge_outcome'),
    )),
    ('report_blocked', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'report_blocked', (
        ('echo blocked > /tmp/fabro/review_merge_outcome',
         'echo report_blocked > /tmp/fabro/ending\necho blocked > /tmp/fabro/review_merge_outcome'),
    )),
    ('report_queued', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'report_queued', (
        ('echo queued > /tmp/fabro/review_merge_outcome',
         'echo report_queued > /tmp/fabro/ending\necho queued > /tmp/fabro/review_merge_outcome'),
    )),
    ('mark_needs_human', '.fabro/workflows/_shared/review-merge/review-merge.fabro', 'mark_needs_human', (
        ("    *' standards '*|*' spec '*|*' review_fix '*|*' refute '*|*' ci_fix_t1 '*|*' ci_fix_t2 '*) FA=yes ;;",
         "    *' standards '*|*' spec '*|*' refute '*|*' resolve_base '*|*' resolve_merge '*) FA=yes ;;"),
        ('echo needs_human > /tmp/fabro/review_merge_outcome',
         'echo mark_needs_human > /tmp/fabro/ending\necho needs_human > /tmp/fabro/review_merge_outcome'),
    )),
    ('close_noop', '.fabro/workflows/backlog/workflow.fabro', 'close_noop', (
        ("S=$(jq -r '.summary // empty' /tmp/fabro/decomposition.json 2>/dev/null || true)",
         "S=$(jq -r '.summary // empty' /tmp/fabro/task_list.json 2>/dev/null || true)"),
        ("echo 'Agent run found no actionable decomposition for this issue; leaving it for human triage.'",
         "echo 'Agent run found no actionable plan for this issue; leaving it for human triage.'"),
        ("echo 'The decomposer reported:'",
         "echo 'The planner reported:'"),
        ('echo done',
         'echo close_noop > /tmp/fabro/ending\necho done'),
    )),
    ('return_to_triage', '.fabro/workflows/backlog/workflow.fabro', 'return_to_triage', (
        ('(if .source == "decompose" then "the decomposer" else "the coder" end)',
         '(if .source == "decompose" then "the decomposer" elif .source == "plan" then "the planner" else "the coder" end)'),
        ('jq -nc --arg r "$R" \'{context_updates:{return_reason:$r}}\'',
         'echo return_to_triage > /tmp/fabro/ending\njq -nc --arg r "$R" \'{context_updates:{return_reason:$r}}\''),
    )),
    ('mark_stuck', '.fabro/workflows/backlog/workflow.fabro', 'mark_stuck', (
        ('  if [ -s /tmp/fabro/draft_reason.md ]; then\n    gh issue edit $N --remove-label Review 2>/dev/null || true\n    cp /tmp/fabro/draft_reason.md /tmp/fabro/stuck_comment.md\n  elif [ -s /tmp/fabro/stuck_reason.md ]; then',
         '  if [ -s /tmp/fabro/stuck_reason.md ]; then'),
        ('echo done',
         'echo mark_stuck > /tmp/fabro/ending\necho done'),
    )),
]

R10_PROMPTS: list[tuple[str, str, str, tuple[tuple[str, str], ...]]] = [
]

# more-local-inference, precheck calibration. `precheck-calibration` re-runs the live precheck
# on a finished run's issue, so the measurement is only worth anything if it runs *that*
# package: its `prep`, `check` and `gate` scripts and its check prompt are byte-identical to
# `issue-precheck`'s. A fix to one that does not reach the other turns the calibration into a
# measurement of something else, silently. A row is (package, original .fabro, the command
# nodes whose scripts must match, the agent node whose prompt file must match).
# Rows are (ralph node, backlog .fabro, backlog node). The whole-branch pre-review (Part B) used
# to be here, byte for byte in both graphs so the two arms could be compared. ralph's was
# replaced on 2026-11-12 by the local standards/spec review (`local_review_*`), which has no
# counterpart in backlog, so there is nothing left to compare; backlog keeps its own. The
# mechanism stays for the next node the two graphs must share.
R10_SHARED_NODES: list[tuple[str, str, str]] = []
R10_SHARED_PROMPTS: list[tuple[str, str, str]] = []

# A row is (original .fabro, the command nodes whose scripts must match, the agent node whose
# prompt file must match or `""` for a package with a rubric of its own, and the replacements
# the copy is allowed to make). `flaky-investigation` reads the same checkout the precheck
# does, so it runs the precheck's `prep` with its own staging directory and its own log line:
# two recorded replacements, the same mechanism `R10_COPIES` uses for ralph.
R10_CALIBRATION_COPIES: dict[
    str, tuple[str, tuple[str, ...], str, tuple[tuple[str, str], ...]]
] = {
    "precheck-calibration": (
        ".fabro/workflows/issue-precheck/workflow.fabro", ("prep", "gate"), "check", (),
    ),
    "repo-orientation": (
        ".fabro/workflows/issue-precheck/workflow.fabro",
        ("prep",),
        "",
        (
            ("/tmp/fabro/precheck", "/tmp/fabro/orientation"),
            ("the check runs without the index", "map runs without the index"),
        ),
    ),
    "flaky-investigation": (
        ".fabro/workflows/issue-precheck/workflow.fabro",
        ("prep",),
        "",
        (
            ("/tmp/fabro/precheck", "/tmp/fabro/flaky"),
            ("the check runs without the index", "investigate runs without the index"),
        ),
    ),
    # issue-sharpening C10: the in-run recheck judges the applied body with the precheck's own
    # check, gate and post (a node id `copy:original` names a copy under another id). The
    # package stages the recheck's files under /tmp/fabro/sharpen/recheck/, so the one path
    # prefix is remapped wherever it appears, `.json` first.
    "issue-sharpen": (
        ".fabro/workflows/issue-precheck/workflow.fabro",
        ("recheck_gate:gate", "recheck_post:post"),
        "recheck:check",
        (
            ("/tmp/fabro/precheck.json", "/tmp/fabro/sharpen/recheck.json", None),
            ("/tmp/fabro/precheck", "/tmp/fabro/sharpen/recheck", None),
        ),
    ),
}


def _script_of(path: Path, node: str) -> str | None:
    if not path.exists():
        return None
    attrs = Graph(read_graph(path.read_text())).nodes.get(node)
    return None if attrs is None else attrs.get("script")


def _prompt_of(path: Path, node: str) -> Path | None:
    if not path.exists():
        return None
    attrs = Graph(read_graph(path.read_text())).nodes.get(node) or {}
    ref = attrs.get("prompt", "")
    if not ref.startswith("@"):
        return None
    return (path.parent / ref[1:]).resolve()


def _apply(text: str, repls) -> tuple[str | None, str | None]:
    """The original with its replacements applied, or (None, why) when one does not fit.

    A replacement is `(old, new)`, which must occur exactly once, or `(old, new, None)`, which
    replaces every occurrence and must occur at least once: a path prefix that a copy remaps
    wherever it appears (issue-sharpen's `recheck_post`, which names it a dozen times).
    """
    for repl in repls:
        old, new = repl[0], repl[1]
        n = text.count(old)
        if len(repl) > 2 and repl[2] is None:
            if n < 1:
                return None, f"replacement occurs 0 times in the original: {old[:60]!r}"
        elif n != 1:
            return None, f"replacement occurs {n} times in the original: {old[:60]!r}"
        text = text.replace(old, new)
    return text, None


def r10_shared_nodes(root: Path) -> list[tuple]:
    """R10: nodes and prompts that backlog and ralph must run identically must not drift apart."""
    graph = root / RALPH_GRAPH
    if not graph.exists():
        return []
    out = []
    for target, src, src_id in R10_SHARED_NODES:
        original = _script_of(root / src, src_id)
        if original is None:
            out.append(("ralph", "R10", target, f"original node {src_id} is missing from {src}"))
            continue
        copy = _script_of(graph, target)
        if copy is None:
            out.append(("ralph", "R10", target, "the copy is missing its script"))
        elif copy != original:
            out.append(("ralph", "R10", target,
                        f"drifted from {src} {src_id}; the two pre-review arms are compared, so "
                        "they must run the same node"))
    for target, src, src_id in R10_SHARED_PROMPTS:
        original_p, copy_p = _prompt_of(root / src, src_id), _prompt_of(graph, target)
        if original_p is None or copy_p is None:
            out.append(("ralph", "R10", target, "a prompt file is missing"))
        elif not original_p.exists() or not copy_p.exists():
            out.append(("ralph", "R10", target, "a prompt file does not exist"))
        elif original_p.read_text() != copy_p.read_text():
            out.append(("ralph", "R10", target,
                        f"the prompt drifted from {src} {src_id}; both arms must run the same "
                        "rubric"))
    return out


def r10_calibration_copies(root: Path) -> list[tuple]:
    """R10: `precheck-calibration`'s copies of the live precheck's nodes and its prompt."""
    out = []
    for package, (src, node_ids, prompt_node, repls) in R10_CALIBRATION_COPIES.items():
        graph = root / ".fabro" / "workflows" / package / "workflow.fabro"
        if not graph.exists():
            continue
        for entry in node_ids:
            node, _, source_node = entry.partition(":")
            source_node = source_node or node
            original = _script_of(root / src, source_node)
            if original is None:
                out.append((package, "R10", node, f"original node {source_node} is missing from {src}"))
                continue
            expected, why = _apply(original, repls)
            if expected is None:
                out.append((package, "R10", node, why or "a replacement does not fit"))
                continue
            copy = _script_of(graph, node)
            if copy is None:
                out.append((package, "R10", node, "the copy is missing its script"))
            elif copy != expected:
                out.append((package, "R10", node,
                            f"drifted from {src} {source_node}; the package must run the same node, "
                            "not a lookalike"))
        if not prompt_node:
            continue
        copy_node, _, source_prompt = prompt_node.partition(":")
        source_prompt = source_prompt or copy_node
        prompt_node = copy_node
        original_p = _prompt_of(root / src, source_prompt)
        copy_p = _prompt_of(graph, prompt_node)
        if original_p is None or copy_p is None:
            out.append((package, "R10", prompt_node, "a prompt file is missing"))
        elif not original_p.exists() or not copy_p.exists():
            out.append((package, "R10", prompt_node, "a prompt file does not exist"))
        elif original_p.read_text() != copy_p.read_text():
            out.append((package, "R10", prompt_node,
                        f"the prompt drifted from {src} {source_prompt}"))
    return out


def r10_copies(root: Path) -> list[tuple]:
    """R10: every ralph copy still equals its original plus its recorded replacements."""
    graph = root / RALPH_GRAPH
    if not graph.exists():
        return []
    out = []
    for target, src, src_id, repls in R10_COPIES:
        original = _script_of(root / src, src_id)
        if original is None:
            out.append(("ralph", "R10", target, f"original node {src_id} is missing from {src}"))
            continue
        expected, why = _apply(original, repls)
        if expected is None:
            out.append(("ralph", "R10", target, why))
            continue
        copy = _script_of(graph, target)
        if copy is None:
            out.append(("ralph", "R10", target, "the copy is missing its script"))
        elif copy != expected:
            out.append(("ralph", "R10", target,
                        f"drifted from {src} {src_id}; record the difference as a replacement or "
                        "take the node out of the table and say why"))
    for target, src, src_id, repls in R10_PROMPTS:
        original_p, copy_p = _prompt_of(root / src, src_id), _prompt_of(graph, target)
        if original_p is None or copy_p is None:
            out.append(("ralph", "R10", target, "a prompt file is missing"))
            continue
        if not original_p.exists() or not copy_p.exists():
            out.append(("ralph", "R10", target, "a prompt file does not exist"))
            continue
        expected, why = _apply(original_p.read_text(), repls)
        if expected is None:
            out.append(("ralph", "R10", target, why))
        elif copy_p.read_text() != expected:
            out.append(("ralph", "R10", target, f"prompt drifted from {src} {src_id}"))
    return out


# --------------------------------------------------------------------------- #
# R10 for ralph-v2: its copies of ralph's nodes and prompts
# --------------------------------------------------------------------------- #
# P1 (docs/plans/ralph-v2/00): every `ralph-v2` command node that is not new is checked
# against `ralph`'s node, with the differences recorded as replacements. `ralph`'s own rows
# above check it against the shared originals, so one hop is enough, and an outage fix that
# reaches one arm and not the other fails here. Prompts that must not change are rows too.
# A row is (node id, replacements); the original is the same node id in `RALPH_GRAPH`.

# ralph's `## Tasks` line in `learn_prep`, and ralph-v2's. A Learning is written about the
# Task list, so a v2 Task reports the reviews it has had and why it was blocked, and its
# highest rung is 3: the ladder has three rungs (E16).
LEARN_PREP_TASK_LINE = '    jq -r \'.[]? | "- " + (.id // "?") + " [" + (.source // "?") + "] " + (.status // "?") + ", iterations=" + ((.iterations // 0) | tostring) + ", misses=" + ((.misses // 0) | tostring) + ", highest rung=" + (if ((1 + (((.misses // 0) / 2) | floor)) > 4) then 4 else (1 + (((.misses // 0) / 2) | floor)) end | tostring)\' $F/tasks.json 2>/dev/null || echo \'(no Task list)\''

LEARN_PREP_TASK_LINE_V2 = '    jq -r \'.[]? | "- " + (.id // "?") + " [" + (.source // "?") + "] " + (.status // "?") + ", iterations=" + ((.iterations // 0) | tostring) + ", misses=" + ((.misses // 0) | tostring) + ", reviews=" + ((.reviews // 0) | tostring) + (if ((.block_reason // "") | tostring) == "" then "" else ", " + (.block_reason | tostring) end) + ", highest rung=" + (if ((1 + (((.misses // 0) / 2) | floor)) > 3) then 3 else (1 + (((.misses // 0) / 2) | floor)) end | tostring)\' $F/tasks.json 2>/dev/null || echo \'(no Task list)\''

R10_V2_COPIES: list[tuple[str, tuple[tuple[str, str], ...]]] = [
    # C7, the issue-level order (ralph-v2 09). `review_prep` asks about `loop_exhausted` FIRST,
    # because in v2 an exhausted run reaches it and v1's order would end that run at
    # `mark_stuck` on a >2 MB diff instead of holding the PR (P6). `refute_gate` and `open_pr`
    # say WHY a Task did not pass, from the `block_reason` the Task review left.
    ("review_prep", ((
        "B=main",
        "if [ -s /tmp/fabro/loop_exhausted ]; then\n"
        "  echo 'review: the loop ran out, so the branch is held and no hosted review runs' >&2\n"
        "  rm -f /tmp/fabro/review/fix_result.json\n"
        "  echo '{\"context_updates\":{\"review_run_standards\":false,\"review_run_spec\":false}}'\n"
        "  exit 0\n"
        "fi\n"
        "B=main"),)),
    ("refute_gate", ((
        'reason: "not passed when the loop ran out"',
        'reason: ("not passed when the loop ran out" + (if (.block_reason // "") == "" then "" '
        'else ": " + .block_reason end))'),)),
    ("open_pr", ((
        '(.status // "open") + ")"',
        '(.status // "open") + (if (.block_reason // "") == "" then "" else ": " + .block_reason '
        'end) + ")"'),)),
] + [
    (node, ()) for node in (
        "claim", "plan_gate", "plan_review_prep", "plan_review_gate", "excerpts",
        "task_block_gate", "autofix", "check", "resolve_merge_gate",
        "refute_prep", "refute_escalate_prep", "refute_escalate_gate", "review_gate", "local_review_prep",
        "local_review_gate", "final_merge", "final_check", "criterion_checks", "hygiene",
        "file_remainder", "pr_handoff", "merge_prep", "deliver", "merge_gate",
        "watch_checks", "merge", "remerge_base", "resolve_base_gate", "ci_task",
        "report_merged", "report_blocked", "report_queued", "learn_post",
        "mark_needs_human", "close_noop", "return_to_triage", "mark_stuck",
    )
] + [
    # The fourth rung's node is gone, so the agent list stops naming it.
    ("stop_reason", ((" | iterate_t4", ""),)),
    # The Task loop's own directories, its plan files and the rework counter (C1).
    ("prep", (('mkdir -p /tmp/fabro/review /tmp/fabro/feedback /tmp/fabro/extra',
               'mkdir -p /tmp/fabro/review /tmp/fabro/feedback /tmp/fabro/extra\n'
               'rm -rf /tmp/fabro/task_plans /tmp/fabro/task_review\n'
               'mkdir -p /tmp/fabro/task_plans /tmp/fabro/task_review/in /tmp/fabro/task_review/out '
               '/tmp/fabro/task_review/state/patches /tmp/fabro/task_review/state/answers '
               '/tmp/fabro/task_review/state/findings /tmp/fabro/task_review/state/dropped '
               '/tmp/fabro/task_review/state/recovers /tmp/fabro/task_review/state/rounds\n'
               'rm -f /tmp/fabro/task_plan.json /tmp/fabro/task_plan_error.txt /tmp/fabro/task_plan_tries\n'
               'echo 0 > /tmp/fabro/rework_iterations'),)),
    # The Task line a Learning is written about: how many reviews the Task has had, why it
    # was blocked, and the three rungs above it.
    ("learn_prep", ((LEARN_PREP_TASK_LINE, LEARN_PREP_TASK_LINE_V2),)),
]

# Nodes `ralph-v2` owns: its script is its own and no row above can compare it. `pick` and
# `record` rewrite ralph's for the Task loop (C1). The review loop's eight nodes (task 08) are
# new, with no ralph node to copy, so they are in neither list: R19 holds them.
R10_V2_OWN: set[str] = {"pick", "record"}

# Prompt rows: the agent nodes whose prompt file must be ralph's, byte for byte. Two node
# ids share `standards.md.j2` and two share `spec.md.j2`.
R10_V2_PROMPTS: list[str] = [
    "plan", "plan_review", "standards", "spec", "refute", "refute_escalate", "resolve_base",
    "resolve_merge", "learn", "local_standards", "local_spec",
]


def r10_v2_copies(root: Path) -> list[tuple]:
    """R10: every ralph-v2 copy still equals ralph's node plus its recorded replacements.

    Silent when either graph is missing, as `r10_copies` is: a fixture needs no second arm.
    The last loop is the coverage half -- a command node `ralph-v2` copies and nobody
    recorded is a copy nobody checks, which is the drift this rule exists to stop.
    """
    graph = root / RALPH_V2_GRAPH
    original_graph = root / RALPH_GRAPH
    if not graph.exists() or not original_graph.exists():
        return []
    out: list[tuple] = []
    for target, repls in R10_V2_COPIES:
        original = _script_of(original_graph, target)
        if original is None:
            out.append(("ralph-v2", "R10", target, f"ralph has no node {target} to copy"))
            continue
        expected, why = _apply(original, repls)
        if expected is None:
            out.append(("ralph-v2", "R10", target, why or "a replacement does not fit"))
            continue
        copy = _script_of(graph, target)
        if copy is None:
            out.append(("ralph-v2", "R10", target, "the copy is missing its script"))
        elif copy != expected:
            out.append(("ralph-v2", "R10", target,
                        f"drifted from ralph {target}; record the difference as a replacement"))
    for target in R10_V2_PROMPTS:
        original_p, copy_p = _prompt_of(original_graph, target), _prompt_of(graph, target)
        if original_p is None or copy_p is None:
            out.append(("ralph-v2", "R10", target, "a prompt file is missing"))
        elif not original_p.exists() or not copy_p.exists():
            out.append(("ralph-v2", "R10", target, "a prompt file does not exist"))
        elif original_p.read_text() != copy_p.read_text():
            out.append(("ralph-v2", "R10", target,
                        f"the prompt drifted from ralph {target}; both arms must run the same rubric"))
    listed = {node for node, _ in R10_V2_COPIES}
    original = Graph(read_graph(original_graph.read_text())).nodes
    for nid, attrs in Graph(read_graph(graph.read_text())).nodes.items():
        if "script" not in attrs or nid not in original or nid in listed or nid in R10_V2_OWN:
            continue
        out.append(("ralph-v2", "R10", nid,
                    "is a command node ralph also has, in neither R10_V2_COPIES nor "
                    "R10_V2_OWN: record it as a copy or say why it is its own"))
    return out


# ---------------------------------------------------------------------------
# Drivers
# ---------------------------------------------------------------------------


def read_file(path: Path) -> tuple[Graph | None, list[tuple]]:
    """A parsed graph, or a reader violation. The raw text is checked by the caller (R6)."""
    try:
        return Graph(read_graph(path.read_text())), []
    except ReaderError as exc:
        return None, [("reader", path.name, str(exc))]


def phase_violations(package: str, path: Path) -> list[tuple]:
    """The rules that need no splice: the reader, R6 and R8."""
    graph, errs = read_file(path)
    raw = path.read_text().splitlines()
    out = [(package, *e) for e in errs]
    out += [(package, *v) for v in r6_script_text({k: v["script"] for k, v in
                                                  (graph.nodes.items() if graph else []) if "script" in v}, raw)]
    if graph:
        out += [(package, *v) for v in r8_routing(graph.nodes)]
        out += [(package, *v) for v in r9_needs_human_reason(graph)]
        out += [(package, *v) for v in r12_fallback_edge(graph)]
    return out


def package_violations(pkg_dir: Path, workflows: Path) -> tuple[list[tuple], int]:
    """Every rule for one root package. Returns the violations and the spliced node count."""
    package = pkg_dir.name
    t = tomllib.loads((pkg_dir / "workflow.toml").read_text())
    graph_path = pkg_dir / t["workflow"]["graph"]
    run_inputs = set((t.get("run", {}).get("inputs") or {}).keys())
    hooks = (t.get("run", {}) or {}).get("hooks", []) or []
    root, errs = read_file(graph_path)
    out = [(package, *e) for e in errs]
    raw = graph_path.read_text().splitlines()
    if root is None:
        out += [(package, *v) for v in r6_script_text({}, raw)]
        return out, 0
    out += [(package, *v) for v in r6_script_text(
        {k: v["script"] for k, v in root.nodes.items() if "script" in v}, raw)]
    imports = imports_of(root)
    phases: dict[str, Graph] = {}
    phase_graphs: list[Graph] = []
    for _, path in imports:
        phase_path = (graph_path.parent / path).resolve()
        if not str(phase_path).startswith(str(workflows.resolve()) + "/"):
            out.append((package, "splice", path, "import is outside .fabro/workflows"))
            continue
        if not phase_path.exists():
            out.append((package, "splice", path, "import does not exist"))
            continue
        pg, perrs = read_file(phase_path)
        out += [(package, *e) for e in perrs]
        if pg is None:
            continue
        pg.name = phase_path.parent.name
        phases[path] = pg
        phase_graphs.append(pg)
    # A phase that did not load leaves the splice incomplete: report it and check the root as written.
    complete = len(phases) == len(imports)
    nodes, edges = splice(root, phases) if complete else (root.nodes, root.edges)
    out += [(package, *v) for v in r1_breaker(root, nodes, edges, imports)]
    out += [(package, *v) for v in r2_stall(root, nodes)]
    out += [(package, *v) for v in r3_phase_classes(root, phase_graphs)]
    out += [(package, *v) for v in r4_stylesheet_and_inputs(root, run_inputs, phase_graphs)]
    running = set(nodes)
    out += [(package, *v) for v in r5_hooks(hooks, running)]
    import_ids = {x: phases[p].name for x, p in imports if p in phases}
    out += [(package, *v) for v in r7_checkpoint_hooks(package, root, phase_graphs, import_ids, hooks)]
    manifest_path = workflows / "_io" / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else None
    out += [(package, *v) for v in r11_io_hooks(package, t, import_ids, manifest, hooks)]
    out += [(package, *v) for v in r13_box_stages(package, root, nodes, import_ids, manifest)]
    out += [(package, *v) for v in r14_background_fallbacks(package, t)]
    out += [(package, *v) for v in r15_claim_hooks(package, root if root is not None else None, hooks)]
    out += [(package, *v) for v in r16_background_packages(package, root, nodes, hooks, t)]
    out += [(package, *v) for v in r17_leased_box_packages(package, root, nodes, hooks, t, manifest)]
    out += [(package, *v) for v in r18_stage_end_hooks(package, hooks, import_ids, manifest)]
    out += [(package, *v) for v in r20_soft_deadline(package, hooks, root, manifest, import_ids)]
    out += [(package, *v) for v in r21_no_human_question(nodes, hooks)]
    out += [(package, *v) for v in r8_routing(root.nodes)]
    out += [(package, *v) for v in r9_needs_human_reason(root)]
    out += [(package, *v) for v in r12_fallback_edge(root)]
    return out, len(nodes)


def run(root_dir: Path) -> list[tuple]:
    workflows = root_dir / ".fabro" / "workflows"
    violations: list[tuple] = []
    for pkg in sorted(workflows.iterdir()) if workflows.is_dir() else []:
        if pkg.is_dir() and pkg.name != "_shared" and (pkg / "workflow.toml").exists():
            v, _ = package_violations(pkg, workflows)
            violations += v
    for phase in sorted((workflows / "_shared").glob("*/*.fabro")) if (workflows / "_shared").is_dir() else []:
        violations += phase_violations(f"_shared/{phase.parent.name}", phase)
    violations += r10_copies(root_dir)
    violations += r19_task_review_loop(root_dir)
    violations += r10_v2_copies(root_dir)
    violations += r10_calibration_copies(root_dir)
    violations += r10_shared_nodes(root_dir)
    return violations


def spliced_counts(root_dir: Path) -> dict[str, tuple[int, int]]:
    """(nodes, edges) of each root package after the splice, for the baseline check."""
    workflows = root_dir / ".fabro" / "workflows"
    counts = {}
    for pkg in sorted(workflows.iterdir()):
        if not (pkg.is_dir() and (pkg / "workflow.toml").exists()):
            continue
        t = tomllib.loads((pkg / "workflow.toml").read_text())
        graph_path = pkg / t["workflow"]["graph"]
        root = Graph(read_graph(graph_path.read_text()))
        phases = {}
        for _, path in imports_of(root):
            p = (graph_path.parent / path).resolve()
            pg = Graph(read_graph(p.read_text()))
            pg.name = p.parent.name
            phases[path] = pg
        nodes, edges = splice(root, phases)
        counts[pkg.name] = (len(nodes), len(edges))
    return counts


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="The mechanical graph invariants (ADR 0019).")
    ap.add_argument("--root", type=Path, default=ROOT, help="repository root (default: this checkout)")
    ap.add_argument("--dump", type=Path, help="print the reader's statements for one .fabro file")
    ap.add_argument("--normalize", action="store_true", help="normalize a fabro parse JSON from stdin")
    ap.add_argument("--counts", action="store_true", help="print each package's spliced (nodes, edges)")
    args = ap.parse_args(argv)
    if args.normalize:
        sys.stdout.write(dumps(normalize(json.load(sys.stdin))))
        return 0
    if args.dump:
        try:
            sys.stdout.write(dumps(normalize(read_graph(args.dump.read_text()))))
        except ReaderError as exc:
            print(f"{args.dump.name} reader {exc}")
            return 1
        return 0
    if args.counts:
        for name, (n, e) in spliced_counts(args.root).items():
            print(f"{name} {n}/{e}")
        return 0
    violations = run(args.root)
    for pkg, rule, node, why in violations:
        print(f"{pkg} {rule} {node} {why}")
    print(f"VIOLATIONS: {len(violations)}")
    return min(len(violations), 125)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
