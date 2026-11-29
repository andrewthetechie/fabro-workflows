"""Tests for ops/factory-mcp/catalogue.py (C11, factory-mcp task 04).

The term parser is exercised on a small fixture CONTEXT.md: a normal term, a
retired term, and a term whose text contains bold words (which must not start a
new term). The package-directory check is exercised both ways: a directory with
no row, and a row with no directory.

    python3.11 -m unittest discover -s ops/tests
"""
import argparse
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location(
    "factory_mcp_catalogue", HERE.parent / "factory-mcp" / "catalogue.py"
)
catalogue = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(catalogue)

FIXTURE_CONTEXT = """# Fixture

An intro paragraph that is not a term.

## Language

**Run**:
One execution of a workflow graph. It is **4** as of today, and the **Scheduler**
took over admission.
_Avoid_: job, execution

**Quiet-exit** *(retired)*:
Was a run that found no work. Kept here only so the word is not reused.

**Cap**:
A single global integer.
_Avoid_: limit
"""


class ParseTerms(unittest.TestCase):
    def setUp(self):
        self.terms = {t["name"]: t for t in catalogue.parse_terms(FIXTURE_CONTEXT)}

    def test_a_normal_term_has_its_full_text(self):
        run = self.terms["Run"]
        self.assertFalse(run["retired"])
        self.assertIn("One execution of a workflow graph.", run["text"])
        self.assertIn("_Avoid_: job, execution", run["text"])

    def test_a_retired_term_is_marked(self):
        quiet = self.terms["Quiet-exit"]
        self.assertTrue(quiet["retired"])
        self.assertTrue(quiet["text"].startswith("Was a run that found no work."))

    def test_bold_words_in_a_text_start_no_term(self):
        # `**4**` and `**Scheduler**` are mid-line bold, not term headings; the
        # text runs to the next term heading unchanged.
        self.assertEqual(len(self.terms), 3)
        self.assertIn("It is **4** as of today", self.terms["Run"]["text"])
        self.assertIn("**Scheduler**\ntook over admission.", self.terms["Run"]["text"])

    def test_the_last_terms_text_runs_to_the_end(self):
        self.assertEqual(
            self.terms["Cap"]["text"], "A single global integer.\n_Avoid_: limit"
        )

    def test_no_language_heading_is_an_error(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            catalogue.parse_terms("# Nothing\n\n**Run**:\ntext\n")


class PackageDirectoryCheck(unittest.TestCase):
    def _scratch(self, tmp, rows, dirs):
        packages = tmp / "packages.toml"
        body = ""
        for name in rows:
            body += (
                '[[package]]\nname = "%s"\ndoes = "One line."\nfired_by = "hand"\n\n' % name
            )
        packages.write_text(body, encoding="utf-8")
        workflows = tmp / "workflows"
        workflows.mkdir()
        for name in dirs:
            (workflows / name).mkdir()
        (workflows / "_shared").mkdir()  # never a package (C11)
        return packages, workflows

    def _check(self, rows, dirs):
        with tempfile.TemporaryDirectory() as raw:
            packages, workflows = self._scratch(Path(raw), rows, dirs)
            loaded = catalogue.load_packages(packages)
            catalogue.check_package_dirs(loaded, workflows)
            return loaded

    def test_matching_rows_and_directories_pass(self):
        loaded = self._check(["ralph", "scout"], ["scout", "ralph"])
        self.assertEqual([p["name"] for p in loaded], ["ralph", "scout"])
        self.assertEqual(loaded[0]["fired_by"], ["hand"], "a string becomes a list")

    def test_a_directory_with_no_row_fails(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()) as err:
            self._check(["ralph"], ["ralph", "scout"])
        self.assertIn("scout", err.getvalue())

    def test_a_row_with_no_directory_fails(self):
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()) as err:
            self._check(["ralph", "ghost"], ["ralph"])
        self.assertIn("ghost", err.getvalue())


class GenerateAndCheck(unittest.TestCase):
    """A scratch end-to-end run: generate writes, check passes, drift fails."""

    def _args(self, tmp):
        tmp = Path(tmp)
        (tmp / "workflows" / "ralph").mkdir(parents=True)
        (tmp / "packages.toml").write_text(
            '[[package]]\nname = "ralph"\ndoes = "One line."\nfired_by = ["scheduler", "hand"]\n',
            encoding="utf-8",
        )
        (tmp / "labels.toml").write_text(
            '[[label]]\nname = "agent"\ncolor = "5319E7"\ndescription = "Handled by fabro"\n',
            encoding="utf-8",
        )
        (tmp / "CONTEXT.md").write_text(FIXTURE_CONTEXT, encoding="utf-8")
        (tmp / "adr").mkdir()
        (tmp / "adr" / "0001-first.md").write_text("# The first decision\n\nBody.\n", encoding="utf-8")
        return argparse.Namespace(
            packages=tmp / "packages.toml",
            labels=tmp / "labels.toml",
            context=tmp / "CONTEXT.md",
            adr_dir=tmp / "adr",
            workflows_dir=tmp / "workflows",
            out=tmp / "catalogue.json",
        )

    def _run(self, args, command):
        argv = [command]
        for flag in ("packages", "labels", "context", "adr_dir", "workflows_dir", "out"):
            argv += [f"--{flag.replace('_', '-')}", str(getattr(args, flag))]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return catalogue.main(argv)

    def test_generate_then_check_then_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self._args(tmp)
            self.assertEqual(self._run(args, "generate"), 0)
            doc = json.loads(args.out.read_text(encoding="utf-8"))
            self.assertEqual(doc["packages"][0]["fired_by"], ["hand", "scheduler"])
            self.assertEqual(doc["adrs"], [{"number": "0001", "title": "The first decision"}])
            self.assertEqual(self._run(args, "check"), 0)
            # One word of drift in a source fails the check.
            args.context.write_text(
                FIXTURE_CONTEXT.replace("A single global integer.", "A single global dial."),
                encoding="utf-8",
            )
            with self.assertRaises(SystemExit):
                self._run(args, "check")


if __name__ == "__main__":
    unittest.main()
