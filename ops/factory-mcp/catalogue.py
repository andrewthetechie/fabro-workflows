#!/usr/bin/env python3.11
"""The factory catalogue (C11, ADR 0035): generate and check catalogue.json.

The catalogue is what `get_factory_map` serves: the workflow packages and what
fires them, the issue labels, the CONTEXT.md glossary and the ADR list. It is
generated, never hand-edited, from four sources:

    ops/factory-mcp/packages.toml                  hand-written package rows
    skills/setup-repo-for-factory/data/labels.toml (name, description)
    CONTEXT.md                                     the terms under `## Language` (F13)
    docs/adr/*.md                                  number from the file name, title from the first `# ` line

`check` regenerates in memory and exits 1 on any difference from the committed
catalogue.json, on a package directory in .fabro/workflows/ with no row, or on
a row with no directory — the same generate-and-check shape as
ops/fabro-io-manifest.py. Python 3.11 standard library only.

Usage:
    python3.11 ops/factory-mcp/catalogue.py generate   # rewrite catalogue.json
    python3.11 ops/factory-mcp/catalogue.py check      # no writes; exit 1 on drift

Every path has a flag (--packages, --labels, --context, --adr-dir,
--workflows-dir, --out) so the tests and the gate's drift proof run against
scratch copies without touching the real files.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_PACKAGES = REPO / "ops" / "factory-mcp" / "packages.toml"
DEFAULT_LABELS = REPO / "skills" / "setup-repo-for-factory" / "data" / "labels.toml"
DEFAULT_CONTEXT = REPO / "CONTEXT.md"
DEFAULT_ADR_DIR = REPO / "docs" / "adr"
DEFAULT_WORKFLOWS = REPO / ".fabro" / "workflows"
DEFAULT_OUT = REPO / "ops" / "factory-mcp" / "catalogue.json"

# C11: the one allowed vocabulary for a package's `fired_by`.
FIRED_BY = {"scheduler", "automation", "schedule", "background", "sharpen-queue", "hand"}

# F13: a term starts at `**Term**:` or `**Term** *(retired)*:` under the one
# `## Language` heading, and its text runs to the next term or the end.
TERM_RE = re.compile(r"^\*\*(.+?)\*\*( \*\(retired\)\*)?:$")
LANGUAGE_HEADING = "## Language"

ADR_FILE_RE = re.compile(r"^(\d{4})-.*\.md$")


def die(message: str) -> "SystemExit":
    print(f"catalogue: {message}", file=sys.stderr)
    raise SystemExit(1)


# --------------------------------------------------------------------------- #
# the four sources
# --------------------------------------------------------------------------- #

def load_packages(path: Path) -> list[dict]:
    """The hand-written rows, validated and with `fired_by` a sorted list."""
    try:
        with path.open("rb") as handle:
            doc = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        die(f"{path}: {error}")
    packages = []
    for row in doc.get("package", []):
        name = row.get("name")
        does = row.get("does")
        fired_by = row.get("fired_by")
        if not isinstance(name, str) or not name:
            die(f"{path}: a package row has no name")
        if not isinstance(does, str) or not does or "\n" in does:
            die(f"{path}: package {name}: does must be one non-empty line")
        if isinstance(fired_by, str):
            fired_by = [fired_by]
        if (
            not isinstance(fired_by, list)
            or not fired_by
            or not all(isinstance(f, str) for f in fired_by)
        ):
            die(f"{path}: package {name}: fired_by must be a name or a list of names")
        unknown = sorted(set(fired_by) - FIRED_BY)
        if unknown:
            die(f"{path}: package {name}: unknown fired_by {unknown}")
        packages.append({"name": name, "does": does, "fired_by": sorted(set(fired_by))})
    names = [p["name"] for p in packages]
    if len(names) != len(set(names)):
        die(f"{path}: a package name appears twice")
    return sorted(packages, key=lambda p: p["name"])


def check_package_dirs(packages: list[dict], workflows_dir: Path) -> None:
    """Every package directory has a row, and every row a directory (C11)."""
    try:
        dirs = sorted(
            entry.name
            for entry in workflows_dir.iterdir()
            if entry.is_dir() and not entry.name.startswith("_")
        )
    except OSError as error:
        die(f"{workflows_dir}: {error}")
    rows = {p["name"] for p in packages}
    for name in dirs:
        if name not in rows:
            die(f".fabro/workflows/{name}/ has no row in packages.toml")
    for name in sorted(rows - set(dirs)):
        die(f"packages.toml row {name} names no directory in .fabro/workflows/")


def load_labels(path: Path) -> list[dict]:
    try:
        with path.open("rb") as handle:
            doc = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        die(f"{path}: {error}")
    labels = []
    for row in doc.get("label", []):
        name = row.get("name")
        description = row.get("description")
        if not isinstance(name, str) or not isinstance(description, str):
            die(f"{path}: a label row lacks name or description")
        labels.append({"name": name, "description": description})
    return sorted(labels, key=lambda label: label["name"])


def parse_terms(text: str) -> list[dict]:
    """The glossary under `## Language` (F13): name, retired, and the full text."""
    lines = text.splitlines()
    try:
        start = lines.index(LANGUAGE_HEADING)
    except ValueError:
        die(f"CONTEXT.md has no '{LANGUAGE_HEADING}' heading")
    terms: list[dict] = []
    current: dict | None = None
    body: list[str] = []

    def close() -> None:
        nonlocal current, body
        if current is not None:
            current["text"] = "\n".join(body).strip("\n")
            terms.append(current)
        current, body = None, []

    for line in lines[start + 1 :]:
        match = TERM_RE.match(line)
        if match:
            close()
            current = {"name": match.group(1), "retired": match.group(2) is not None}
        elif current is not None:
            body.append(line)
    close()
    if not terms:
        die(f"CONTEXT.md: no terms under '{LANGUAGE_HEADING}'")
    return sorted(terms, key=lambda term: (term["name"].casefold(), term["name"]))


def load_terms(path: Path) -> list[dict]:
    try:
        return parse_terms(path.read_text(encoding="utf-8"))
    except OSError as error:
        die(f"{path}: {error}")


def load_adrs(adr_dir: Path) -> list[dict]:
    adrs = []
    try:
        entries = sorted(adr_dir.iterdir())
    except OSError as error:
        die(f"{adr_dir}: {error}")
    for entry in entries:
        match = ADR_FILE_RE.match(entry.name)
        if not match or not entry.is_file():
            continue
        title = None
        for line in entry.read_text(encoding="utf-8").splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
        if not title:
            die(f"{entry}: no '# ' title line")
        adrs.append({"number": match.group(1), "title": title})
    if not adrs:
        die(f"{adr_dir}: no NNNN-*.md files")
    return sorted(adrs, key=lambda adr: adr["number"])


# --------------------------------------------------------------------------- #
# build, render, generate, check
# --------------------------------------------------------------------------- #

def build(args: argparse.Namespace) -> dict:
    packages = load_packages(args.packages)
    check_package_dirs(packages, args.workflows_dir)
    return {
        "packages": packages,
        "labels": load_labels(args.labels),
        "terms": load_terms(args.context),
        "adrs": load_adrs(args.adr_dir),
    }


def render(doc: dict) -> str:
    """C11: sorted and stable, one trailing newline."""
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["generate", "check"])
    parser.add_argument("--packages", type=Path, default=DEFAULT_PACKAGES)
    parser.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    parser.add_argument("--context", type=Path, default=DEFAULT_CONTEXT)
    parser.add_argument("--adr-dir", type=Path, default=DEFAULT_ADR_DIR)
    parser.add_argument("--workflows-dir", type=Path, default=DEFAULT_WORKFLOWS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    generated = render(build(args))
    if args.command == "generate":
        args.out.write_text(generated, encoding="utf-8")
        print(f"catalogue: wrote {args.out}")
        return 0

    try:
        current = args.out.read_text(encoding="utf-8")
    except OSError:
        die(f"{args.out} is missing; run: python3.11 ops/factory-mcp/catalogue.py generate")
    if current != generated:
        diff = difflib.unified_diff(
            current.splitlines(keepends=True),
            generated.splitlines(keepends=True),
            fromfile=f"{args.out} (committed)",
            tofile=f"{args.out} (generated)",
        )
        sys.stderr.writelines(diff)
        die(
            f"{args.out} is stale; run: python3.11 ops/factory-mcp/catalogue.py generate"
        )
    print("catalogue: ok (catalogue.json matches its sources)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
