"""Parse a factory issue draft: a Markdown file whose first line is `# <title>`.

The parser is deliberately literal. The pipeline reads issue bodies with `awk` line matches
(`^## Post-deploy checks$`, `^- [ ] `), so the lint has to see the body the way those matches
do, not the way a Markdown renderer would.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from pathlib import Path

REQUIRED = ("Context", "Requirements", "Acceptance criteria", "Non-goals", "Test expectations")
OPTIONAL = ("Expected files", "Task map", "Human actions", "Post-deploy checks")
POST_DEPLOY = "## Post-deploy checks"

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*)$")
_TICK = re.compile(r"`([^`\n]+)`")
_PATHLIKE = re.compile(r"^(?:\./)?[\w.@+-]+(?:/[\w.@+*-]+)*/?$")
# `Test count: N` as its own line (a list item or not) in `## Test expectations`, read with its bold
# markers removed. Group 1 is what follows the colon. Only a whole number is a count (a full stop may
# follow): `40-50` or `32 (of 40)` is not one to trust.
_TEST_COUNT = re.compile(r"^\s*(?:(?:[-*+]|\d+[.)])\s+)?test\s+count\s*:\s*(.*?)\s*$", re.I)
_COUNT = re.compile(r"(\d+)\s*\.?")
MAX_BRACE_EXPANSION = 256  # a `{a,b}` span repeated 30 times names 2**30 paths; stop counting well before


@dataclass
class Item:
    """One top-level list item, with its continuation lines folded in."""

    line: int
    text: str


@dataclass
class Section:
    name: str
    line: int
    lines: list[tuple[int, str]] = field(default_factory=list)

    def items(self) -> list[Item]:
        out: list[Item] = []
        for no, raw in self.lines:
            m = _ITEM.match(raw)
            if m and not raw[:1].isspace():
                out.append(Item(no, m.group(1).strip()))
            elif out and raw.strip():
                out[-1].text += " " + raw.strip()
        return out

    def text(self) -> str:
        return "\n".join(t for _, t in self.lines)


@dataclass
class Draft:
    path: Path
    title: str | None
    title_line: int
    summary: str
    sections: dict[str, Section]
    duplicates: list[tuple[int, str]]
    headings: list[tuple[int, int, str]]  # (line, level, text), outside code fences
    raw_lines: list[str]

    def section(self, name: str) -> Section | None:
        return self.sections.get(name.lower())

    def criteria(self) -> list[Item]:
        s = self.section("Acceptance criteria")
        return s.items() if s else []

    def task_map_steps(self) -> int:
        s = self.section("Task map")
        return len(s.items()) if s else 0

    def expected_files(self) -> set[str]:
        """Paths named in `## Expected files` and `## Task map`: a hint the size and overlap
        rules read, never an allowlist.

        A step may shorten a path (`b.py` for `src/b.py`), and that is the same file. Two paths in
        `## Expected files` always stay two: `package.json` and `web/package.json` both exist."""
        listed, steps = (paths_in(s.text()) if (s := self.section(name)) else set()
                         for name in ("Expected files", "Task map"))
        named = listed | steps
        return listed | {p for p in steps if not any(full.endswith("/" + p) for full in named)}

    def declared_tests(self) -> tuple[int, int] | None:
        """`(line, n)` from the `Test count: N` line in `## Test expectations`, or None. With more
        than one such line the largest counts, so a second line cannot hide the first."""
        found = [(no, int(m.group(1))) for no, value in self._test_counts() if (m := _COUNT.fullmatch(value))]
        return max(found, key=lambda x: x[1]) if found else None

    def unreadable_test_counts(self) -> list[tuple[int, str]]:
        """`(line, value)` of each `Test count:` line whose value is not a whole number."""
        return [(no, value) for no, value in self._test_counts() if not _COUNT.fullmatch(value)]

    def _test_counts(self) -> list[tuple[int, str]]:
        s = self.section("Test expectations")
        return [(no, m.group(1)) for no, raw in (s.lines if s else []) if (m := _TEST_COUNT.match(raw.replace("**", "")))]

    def body(self) -> str:
        """The issue body: the draft without its `# title` line and the blank lines after it."""
        lines = self.raw_lines[self.title_line:] if self.title else self.raw_lines
        while lines and not lines[0].strip():
            lines = lines[1:]
        return "\n".join(lines).rstrip() + "\n"


def paths_in(text: str) -> set[str]:
    """Every file a backticked span names: a brace list such as `src/{a,b}.py` names each file."""
    out = set()
    for span in _TICK.findall(text):
        for one in expand_braces(re.sub(r":\d+(?:-\d+)?$", "", span.strip())):
            if " " in one or not _PATHLIKE.match(one):
                continue
            if "/" in one or re.search(r"\.[A-Za-z0-9]{1,6}$", one):
                out.add(posixpath.normpath(one))  # `./src/a.py` and `src/./a.py` are `src/a.py`
    return out


def expand_braces(span: str) -> list[str]:
    """Shell brace expansion: `a/{b,c}.py` is `a/b.py` and `a/c.py`; spans nest and multiply.

    Only a span with a top-level comma is a list, so a route parameter (`{id}`) stays literal. A
    span that does not balance is returned as written, to fail the path match. The result is cut
    at MAX_BRACE_EXPANSION."""
    out: list[str] = []
    stack = [span]
    while stack and len(out) < MAX_BRACE_EXPANSION:
        cur = stack.pop()
        found = _brace_list(cur)
        if found is None:
            out.append(cur)
            continue
        start, end, parts = found
        stack.extend(cur[:start] + part + cur[end:] for part in reversed(parts))
    return out


def _brace_list(s: str) -> tuple[int, int, list[str]] | None:
    """The first balanced `{a,b}` in `s` that has a top-level comma: (start, end, alternatives)."""
    for start, ch in enumerate(s):
        if ch != "{":
            continue
        depth, cuts = 0, [start]
        for i in range(start, len(s)):
            if s[i] == "{":
                depth += 1
            elif s[i] == "}":
                depth -= 1
                if depth == 0:
                    if len(cuts) == 1:
                        break  # `{id}`: no comma at its own level
                    cuts.append(i)
                    return start, i + 1, [s[a + 1:b].strip() for a, b in zip(cuts, cuts[1:])]
            elif s[i] == "," and depth == 1:
                cuts.append(i)
    return None


def parse(path: Path, text: str | None = None) -> Draft:
    text = path.read_text() if text is None else text
    raw = text.splitlines()
    title, title_line = None, 0
    for i, line in enumerate(raw, 1):
        if not line.strip():
            continue
        m = re.match(r"^#\s+(.+?)\s*$", line)
        if m:
            title, title_line = m.group(1), i
        break

    sections: dict[str, Section] = {}
    duplicates: list[tuple[int, str]] = []
    headings: list[tuple[int, int, str]] = []
    summary: list[str] = []
    current: Section | None = None
    fenced = False
    for i, line in enumerate(raw, 1):
        if i <= title_line:
            continue
        if _FENCE.match(line):
            fenced = not fenced
        m = None if fenced else _HEADING.match(line)
        if m:
            level, name = len(m.group(1)), m.group(2)
            headings.append((i, level, name))
            if level == 2:
                key = name.lower()
                if key in sections:
                    duplicates.append((i, name))
                    current = Section(name, i)  # keep the first; still collect, never merge
                    continue
                current = sections[key] = Section(name, i)
                continue
        if current is None:
            if line.strip():
                summary.append(line.strip())
        else:
            current.lines.append((i, line))
    return Draft(path, title, title_line, " ".join(summary), sections, duplicates, headings, raw)
