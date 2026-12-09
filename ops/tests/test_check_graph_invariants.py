"""Tests for ops/check-graph-invariants.py, standard library only.

    python3.11 -m unittest discover -s ops/tests

The fixtures under fixtures/graph-invariants/ are one package and one phase (`ok`), and each
`r<N>` breaks exactly rule N. The real tree must have no violation: `make check` runs the checker on it.
"""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("cgi", HERE.parent / "check-graph-invariants.py")
cgi = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cgi)
FIXTURES = HERE / "fixtures/graph-invariants"
REAL = HERE.parent.parent

# The no-human-question hook (#106) every fixture with an agent node carries: R21 requires
# one, so a fixture without it would report R21 beside the rule it is testing.
NO_HUMAN = {"id": "no-human-question", "event": "pre_tool_use",
            "matcher": "^(request_user_input|AskUserQuestion)$", "blocking": True,
            "sandbox": False, "timeout": "5s",
            "script": "printf '%s' '{\"decision\":\"block\",\"reason\":\"No human answers.\"}'; exit 2"}


def rules_of(root: Path) -> list[str]:
    return sorted(rule for _, rule, _, _ in cgi.run(root))


class Fixtures(unittest.TestCase):
    def test_ok_reports_nothing(self):
        self.assertEqual(cgi.run(FIXTURES / "ok"), [])

    def test_each_break_reports_its_rule_and_nothing_else(self):
        for n in range(1, 10):
            with self.subTest(rule=f"R{n}"):
                found = rules_of(FIXTURES / f"r{n}")
                self.assertEqual(found, [f"R{n}"], found)

    def test_r4_reads_the_inputs_of_an_imported_phase(self):
        # A phase renders with the importing package's [run.inputs], so a default there that
        # the package binds is as dead as one in the root graph.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ok"
            shutil.copytree(FIXTURES / "ok", root)
            toml = root / ".fabro/workflows/ok/workflow.toml"
            toml.write_text(toml.read_text() + '\n[run.inputs]\nissue = "1"\n')
            phase = root / ".fabro/workflows/_shared/phase/phase.fabro"
            phase.write_text(phase.read_text().replace(
                'label="Work"', "label=\"Work\", prompt=\"Issue {{ inputs.issue | default('0') }}\""))
            found = [(rule, node) for _, rule, node, _ in cgi.run(root)]
            self.assertEqual(found, [("R4", "phase.work.prompt")], found)


    def _ok_copy(self, tmp: str) -> Path:
        root = Path(tmp) / "ok"
        shutil.copytree(FIXTURES / "ok", root)
        return root

    def test_r7_covers_a_report_node_of_the_root_graph(self):
        # ralph copies the merge stage instead of importing it, so its report nodes are its own.
        with tempfile.TemporaryDirectory() as tmp:
            root = self._ok_copy(tmp)
            graph = root / ".fabro/workflows/ok/workflow.fabro"
            graph.write_text(graph.read_text().replace(
                "    start -> phase -> check -> exit",
                "    report_blocked [shape=parallelogram, label=\"Blocked\", script=\"true\"]\n"
                "    start -> phase -> check -> exit\n    check -> report_blocked -> exit"))
            found = [(rule, node) for _, rule, node, _ in cgi.run(root)]
            self.assertEqual(found, [("R7", "report_blocked")], found)

    def test_r12_needs_an_unconditional_edge_out_of_every_node_with_edges(self):
        # fabro validate's all_conditional_edges: ralph's stop_reason had only conditional ones.
        with tempfile.TemporaryDirectory() as tmp:
            root = self._ok_copy(tmp)
            graph = root / ".fabro/workflows/ok/workflow.fabro"
            graph.write_text(graph.read_text().replace(
                "    start -> phase -> check -> exit",
                "    start -> phase -> check\n    check -> exit [condition=\"outcome=succeeded\"]"))
            found = [(rule, node) for _, rule, node, _ in cgi.run(root)]
            self.assertEqual(found, [("R12", "check")], found)
            graph.write_text(graph.read_text().replace(
                '    check -> exit [condition="outcome=succeeded"]',
                '    check -> exit [condition="outcome=succeeded"]\n    check -> exit'))
            self.assertEqual(cgi.run(root), [])

    def test_r11_needs_the_io_hooks_when_the_io_server_is_declared(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._ok_copy(tmp)
            toml = root / ".fabro/workflows/ok/workflow.toml"
            toml.write_text(toml.read_text() + '\n[run.agent.mcps.io]\ntype = "sandbox"\n')
            found = sorted((rule, node) for _, rule, node, _ in cgi.run(root))
            self.assertEqual(found, [("R11", "git-guard"), ("R11", "io-stage")], found)
            toml.write_text(toml.read_text().replace(
                'matcher = "^agent$"', 'matcher = "^agent$"\nscript = "fabro-io stage"') +
                '\n[[run.hooks]]\nevent = "pre_tool_use"\nmatcher = "^shell$"\n'
                'script = "fabro-io git-guard; [ $? -eq 2 ] && exit 2; exit 0"\n')
            self.assertEqual(cgi.run(root), [])

    def test_r11_needs_io_guard_on_every_stage_with_sealed_paths(self):
        # The manifest names the sealed stages: the root package's own, and an imported phase's
        # under its import id.
        with tempfile.TemporaryDirectory() as tmp:
            root = self._ok_copy(tmp)
            toml = root / ".fabro/workflows/ok/workflow.toml"
            toml.write_text(toml.read_text().replace(
                'matcher = "^agent$"', 'matcher = "^agent$"\nscript = "fabro-io stage"') +
                '\n[[run.hooks]]\nevent = "pre_tool_use"\nmatcher = "^shell$"\nscript = "fabro-io git-guard"\n'
                '\n[run.agent.mcps.io]\ntype = "sandbox"\n')
            io = root / ".fabro/workflows/_io"
            io.mkdir()
            (io / "manifest.json").write_text(json.dumps({
                "workflows": {"ok": {"stages": {"check": {"sealed": ["/tmp/fabro/x"], "box": False}}}},
                "phases": {"phase": {"work": {"sealed": ["/tmp/fabro/y"], "box": False}}}}))
            found = sorted((rule, node) for _, rule, node, _ in cgi.run(root))
            self.assertEqual(found, [("R11", "check"), ("R11", "phase.work")], found)
            toml.write_text(toml.read_text().replace(
                "[run.agent.mcps.io]",
                '[[run.hooks]]\nevent = "pre_tool_use"\nmatcher = "^check$"\nscript = "fabro-io guard"\n\n'
                "[run.agent.mcps.io]"))
            found = [(rule, node) for _, rule, node, _ in cgi.run(root)]
            self.assertEqual(found, [("R11", "phase.work")], found)


class BoxStages(unittest.TestCase):
    """R13 and R14: the Stage manifest's `box` values against the stylesheets
    (more-local-inference C1, C5)."""

    # A stylesheet where the phase's only agent stage runs on the box everywhere.
    BOX_EVERYWHERE = "* { model: glm-5.3; }\n.work { model: {{ inputs.coder_pool | default('coders-a') }}; }"
    # The same, but only on the box-plan trial's arm.
    PLAN_ARM = ("* { model: glm-5.3; }\n"
                "{% if (inputs.issue_number | default(0) | int) // 2 % 2 == 1 %}\n"
                ".work { model: {{ inputs.coder_pool | default('coders-a') }}; }\n"
                "{% else %}\n.work { model: glm-5.3; }\n{% endif %}")

    def root(self, tmp: str, *, stylesheet: str | None = None, box: object = True,
             drop_class: bool = False, extra: dict | None = None) -> Path:
        root = Path(tmp) / "ok"
        shutil.copytree(FIXTURES / "ok", root)
        graph = root / ".fabro/workflows/ok/workflow.fabro"
        if stylesheet is not None:
            text = graph.read_text()
            head = 'model_stylesheet="'
            start = text.index(head) + len(head)
            graph.write_text(text[:start] + stylesheet + text[text.index('"', start):])
        # The fixture's phase node is a plain label; make it an agent stage so the manifest
        # has one to describe. `check` is a command node, so `phase.work` is the only agent.
        phase = root / ".fabro/workflows/_shared/phase/phase.fabro"
        node = 'work [label="Work", prompt="Do the work"'
        phase.write_text(phase.read_text().replace(
            'work [label="Work", class="work"]',
            node + ("" if drop_class else ', class="work"') + "]"))
        stages = {} if extra is None else extra
        io = root / ".fabro/workflows/_io"
        io.mkdir()
        work = {"box": box} if box is not None else {}
        (io / "manifest.json").write_text(json.dumps({
            "workflows": {"ok": {"stages": stages}},
            "phases": {"phase": {"work": work}},
        }))
        return root

    def r13(self, root: Path) -> list[tuple[str, str]]:
        return [(rule, node) for _, rule, node, _ in cgi.run(root) if rule.startswith("R1")]

    def r14(self, root: Path) -> list[tuple[str, str]]:
        return [(rule, node) for _, rule, node, _ in cgi.run(root) if rule == "R14"]

    def test_a_box_stage_the_stylesheet_agrees_with_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE)
            self.assertEqual(cgi.run(root), [])

    def test_a_missing_box_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE, box=None)
            found = self.r13(root)
            self.assertEqual(found, [("R13", "phase.work")], found)
            self.assertIn("no `box`", dict((n, w) for _, _, n, w in cgi.run(root))["phase.work"])

    def _r18(self, tmp: str, *, hooks: list[dict] | None, output: bool = True, box: object = True,
             stylesheet: str | None = None, exempt: bool = False) -> list[tuple[str, str]]:
        """R18's findings for the fixture whose only agent stage is `phase.work`."""
        root = self.root(tmp, stylesheet=stylesheet or self.BOX_EVERYWHERE, box=box)
        io = root / ".fabro/workflows/_io/manifest.json"
        manifest = json.loads(io.read_text())
        if output:
            manifest["phases"]["phase"]["work"]["output"] = {"path": "/tmp/fabro/w.json", "schema": "w"}
        io.write_text(json.dumps(manifest))
        toml = root / ".fabro/workflows/ok/workflow.toml"
        toml.write_text(toml.read_text() + "".join(
            "\n[[run.hooks]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in h.items())
            for h in hooks or []))
        if exempt:
            cgi.STAGE_END_EXEMPT[("ok", "phase.work")] = "a test"
        try:
            return [(rule, node) for _, rule, node, _ in cgi.run(root)]
        finally:
            cgi.STAGE_END_EXEMPT.pop(("ok", "phase.work"), None)

    BOTH = [("R18", "io-stage-complete"), ("R18", "io-stage-end")]

    def test_r18_the_two_hooks_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._r18(tmp, hooks=cgi.stage_end_hooks(["phase.work"])), [])

    def test_r18_a_box_stage_with_no_hooks_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._r18(tmp, hooks=None), self.BOTH)

    def test_r18_covers_a_plan_arm_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._r18(tmp, hooks=None, box="plan-arm", stylesheet=self.PLAN_ARM), self.BOTH)

    def test_r18_any_changed_field_is_reported(self):
        # `blocking = false` on the edge hook is the silent one: fabro ignores its override.
        for field, value in (("blocking", False), ("sandbox", False), ("event", "checkpoint_saved"),
                             ("script", "fabro-io stage-end phase.work"), ("matcher", "^phase[.]work$")):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                complete, end = cgi.stage_end_hooks(["phase.work"])
                self.assertEqual(self._r18(tmp, hooks=[complete, {**end, field: value}]),
                                 [("R18", "io-stage-end")])

    def test_r18_needs_no_hook_without_a_result_to_submit(self):
        cases = {"no output": {"output": False},
                 "hosted": {"box": False, "stylesheet": "* { model: glm-5.3; }\n.work { model: glm-5.3; }"},
                 "exempt": {"exempt": True}}
        for name, kw in cases.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(self._r18(tmp, hooks=None, **kw), [])
            with self.subTest(name=name + ", with hooks"), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(self._r18(tmp, hooks=cgi.stage_end_hooks(["phase.work"]), **kw), self.BOTH)

    def test_r18_a_stage_end_hook_under_another_id_or_twice_is_reported(self):
        want = cgi.stage_end_hooks(["phase.work"])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._r18(tmp, hooks=[*want, {**want[1], "id": "extra"}]), [("R18", "extra")])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._r18(tmp, hooks=[*want, want[1]]), [("R18", "io-stage-end")])

    def test_a_box_for_a_node_that_does_not_exist_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE, extra={"ghost": {"box": False}})
            found = self.r13(root)
            self.assertEqual(found, [("R13", "ghost")], found)

    def test_an_arm_stage_under_another_condition_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The stage is on the box on one arm, as `box_mode` requires, but the trial's
            # arithmetic is what `box-claim` hard-codes, so a different condition is a bug.
            wrong = ("* { model: glm-5.3; }\n"
                     "{% if (inputs.issue_number | default(0) | int) // 2 % 2 == 0 %}\n"
                     ".work { model: {{ inputs.coder_pool | default('coders-a') }}; }\n"
                     "{% else %}\n.work { model: glm-5.3; }\n{% endif %}")
            root = self.root(tmp, stylesheet=wrong, box="plan-arm")
            found = self.r13(root)
            self.assertEqual(found, [("R13", "phase.work")], found)
            self.assertIn("not the arm rule", cgi.run(root)[0][3])

    def test_the_arm_stage_under_the_trial_condition_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.PLAN_ARM, box="plan-arm")
            self.assertEqual(cgi.run(root), [])

    def test_a_phase_map_that_disagrees_with_the_importer_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE, box={"ok": False})
            found = self.r13(root)
            self.assertEqual(found, [("R13", "phase.work")], found)
            self.assertIn("resolves to box=true", cgi.run(root)[0][3])

    def test_an_agent_node_with_no_class_under_a_coders_star_rule_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            # `ok`'s `*` is `coders-a`: a node with no class runs on box-a whatever the lease.
            root = self.root(tmp, drop_class=True)
            rules = [rule for _, rule, _, _ in cgi.run(root)]
            self.assertIn("R13", rules)
            self.assertTrue(any("literal box model coders-a" in why for _, _, _, why in cgi.run(root)))

    def test_a_bg_fallback_key_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE)
            toml = root / ".fabro/workflows/ok/workflow.toml"
            toml.write_text(toml.read_text() + '\n[run.model.fallbacks]\n"coders-a-bg" = ["glm-5.3"]\n')
            found = self.r14(root)
            self.assertEqual(found, [("R14", "coders-a-bg")], found)

    def test_a_bg_fallback_target_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE)
            toml = root / ".fabro/workflows/ok/workflow.toml"
            toml.write_text(toml.read_text() + '\n[run.model.fallbacks]\ncoders-a = ["box-a:coders-a-bg"]\n')
            found = self.r14(root)
            self.assertEqual(found, [("R14", "coders-a")], found)

    def test_the_second_box_bg_name_is_judged_exactly_the_same(self):
        """R14 is a suffix rule, so `coders-c-bg` — box 2's row since the two-slot boxes — is
        known without anything having to be added to a list, and no name list requires the
        `coders-b-bg` this series deletes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE)
            toml = root / ".fabro/workflows/ok/workflow.toml"
            toml.write_text(toml.read_text()
                            + '\n[run.model.fallbacks]\n"coders-c-bg" = ["glm-5.3"]\n'
                            + '"coders-d" = ["box-b:coders-c-bg"]\n')
            found = self.r14(root)
            self.assertEqual(found, [("R14", "coders-c-bg"), ("R14", "coders-d")], found)

    def test_the_arm_rule_parser_tolerates_the_percent_in_its_arithmetic(self):
        variants = cgi.stylesheet_variants(self.PLAN_ARM)
        self.assertEqual(len(variants), 2)
        self.assertEqual({tuple(sorted(h.items())) for h, _ in variants},
                         {(("(inputs.issue_number | default(0) | int) // 2 % 2 == 1", True),),
                          (("(inputs.issue_number | default(0) | int) // 2 % 2 == 1", False),)})

    def _claim_root(self, tmp: str, *, drop_hook: bool = False, other_package: bool = False,
                    no_box_write: bool = False) -> Path:
        root = self.root(tmp, stylesheet=self.BOX_EVERYWHERE)
        package = "other" if other_package else "ok"
        if other_package:
            (root / f".fabro/workflows/{package}").mkdir()
            for name in ("workflow.fabro", "workflow.toml"):
                shutil.copy(root / f".fabro/workflows/ok/{name}",
                            root / f".fabro/workflows/{package}/{name}")
        toml = root / f".fabro/workflows/{package}/workflow.toml"
        hook = ('\n[[run.hooks]]\nid = "box-claim"\nevent = "stage_start"\nmatcher = "^agent$"\n'
                'blocking = true\nsandbox = true\ntimeout = "60s"\n'
                'script = "fabro-io box-claim; exit 0"\n')
        text = toml.read_text()
        if not drop_hook:
            text += hook
        toml.write_text(text)
        graph = root / f".fabro/workflows/{package}/workflow.fabro"
        box_write = "true" if no_box_write else "echo x > /tmp/fabro/box || true"
        graph.write_text(graph.read_text().replace(
            "    check [", f'    claim [shape=parallelogram, script="{box_write}"]\n    check ['))
        return root

    def test_the_claim_hook_in_a_coder_loop_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The `ok` fixture is not a coder loop, so give it one that is.
            root = self._claim_root(tmp, other_package=False)
            cgi.CODER_LOOP_PACKAGES = ["ok"]
            try:
                self.assertEqual([v for v in cgi.run(root) if v[1] == "R15"], [])
            finally:
                cgi.CODER_LOOP_PACKAGES = ["backlog", "ralph", "ralph-v2", "pr-review"]

    def test_a_coder_loop_without_the_claim_hook_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._claim_root(tmp, drop_hook=True)
            cgi.CODER_LOOP_PACKAGES = ["ok"]
            try:
                found = [(rule, node) for _, rule, node, _ in cgi.run(root) if rule == "R15"]
            finally:
                cgi.CODER_LOOP_PACKAGES = ["backlog", "ralph", "ralph-v2", "pr-review"]
            self.assertIn(("R15", "box-claim"), found)

    def test_a_claim_node_that_writes_no_box_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._claim_root(tmp, no_box_write=True)
            cgi.CODER_LOOP_PACKAGES = ["ok"]
            try:
                found = [(rule, node) for _, rule, node, _ in cgi.run(root) if rule == "R15"]
            finally:
                cgi.CODER_LOOP_PACKAGES = ["backlog", "ralph", "ralph-v2", "pr-review"]
            self.assertEqual(found, [("R15", "claim")], found)

    def test_a_package_that_is_not_a_coder_loop_may_not_run_the_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            # The real coder-loop list: `ok` is not on it, and it carries the hook.
            root = self._claim_root(tmp)
            found = [(rule, node) for _, rule, node, _ in cgi.run(root) if rule == "R15"]
            self.assertEqual(found, [("R15", "box-claim")], found)
            self.assertIn("not a coder loop", cgi.run(root)[0][3])

    def test_the_real_coder_loops_carry_the_claim(self):
        real = json.loads((REAL / ".fabro/workflows/_io/manifest.json").read_text())
        for package in cgi.CODER_LOOP_PACKAGES:
            with self.subTest(package=package):
                self.assertIn(package, real["workflows"])
                pkg = REAL / ".fabro/workflows" / package
                found = cgi.package_violations(pkg, REAL / ".fabro/workflows")[0]
                self.assertEqual([v for v in found if v[1] == "R15"], [])

    def test_the_real_manifest_and_stylesheets_agree(self):
        manifest = json.loads((REAL / ".fabro/workflows/_io/manifest.json").read_text())
        for package in manifest["workflows"]:
            with self.subTest(package=package):
                pkg = REAL / ".fabro/workflows" / package
                found = cgi.package_violations(pkg, REAL / ".fabro/workflows")[0]
                self.assertEqual([v for v in found if v[1] in ("R13", "R14")], [])


class BackgroundPackages(unittest.TestCase):
    """R16: a box-only package names only the run's `-bg` model, guards itself, and writes
    its box (more-local-inference D4, C5, C10)."""

    BG_STYLESHEET = ("* { model: {{ inputs.coder_pool | default('coders-a-bg') }}; }\n"
                     ".work { model: {{ inputs.coder_pool | default('coders-a-bg') }}; }")
    GUARD_ENV = ('\n[run.environment.env]\nFABRO_API_URL = "{{ vars.FABRO_API_URL }}"\n'
                 'FABRO_BOX_HEALTH = "{{ vars.FABRO_BOX_HEALTH }}"\n')
    GUARD = ('\n[[run.hooks]]\nid = "box-guard"\nevent = "stage_start"\nmatcher = "^agent$"\n'
             'blocking = true\nsandbox = true\ntimeout = "30s"\n'
             'script = "fabro-io box-guard; [ $? -eq 2 ] && exit 2; exit 0"\n')

    def root(self, tmp: str, *, stylesheet: str | None = None, guard: str | None = None,
             claim_hook: bool = False, no_box_write: bool = False,
             drop_class: bool = False, run_branch: str | None = "enabled = false") -> Path:
        root = BoxStages.root(BoxStages(), tmp, stylesheet=stylesheet or self.BG_STYLESHEET,
                              drop_class=drop_class)
        toml = root / ".fabro/workflows/ok/workflow.toml"
        # The three variables `box-guard` reads (R16, added 2026-10-31): a fixture package that
        # lacks them is a fixture package with a dead guard, which is what R16 now reports.
        toml.write_text(toml.read_text() + self.GUARD_ENV)
        toml.write_text(toml.read_text() + (self.GUARD if guard is None else guard))
        if run_branch is not None:
            toml.write_text(toml.read_text() + f"\n[run.run_branch]\n{run_branch}\n")
        if claim_hook:
            toml.write_text(toml.read_text() +
                            '\n[[run.hooks]]\nid = "box-claim"\nevent = "stage_start"\n'
                            'matcher = "^agent$"\nblocking = true\nsandbox = true\n'
                            'timeout = "60s"\nscript = "fabro-io box-claim; exit 0"\n')
        graph = root / ".fabro/workflows/ok/workflow.fabro"
        box_write = "true" if no_box_write else "echo x > /tmp/fabro/box || true"
        graph.write_text(graph.read_text().replace(
            "    check [", f'    claim [shape=parallelogram, script="{box_write}"]\n    check ['))
        return root

    def run_r16(self, root: Path) -> list[tuple[str, str]]:
        saved = cgi.BACKGROUND_PACKAGES
        cgi.BACKGROUND_PACKAGES = ["ok"]
        try:
            return [(rule, node) for _, rule, node, _ in cgi.run(root) if rule == "R16"]
        finally:
            cgi.BACKGROUND_PACKAGES = saved

    def test_a_box_only_package_that_obeys_every_clause_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r16(self.root(tmp)), [])

    def test_a_hosted_class_rule_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            stylesheet = self.BG_STYLESHEET.replace(
                ".work { model: {{ inputs.coder_pool | default('coders-a-bg') }}; }",
                ".work { model: glm-5.3; }")
            found = self.run_r16(self.root(tmp, stylesheet=stylesheet))
            self.assertEqual(found, [("R16", ".work"), ("R16", "phase.work")], found)

    def test_a_hosted_star_rule_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            # A node with no class inherits `*`, so a hosted default is a hosted stage.
            stylesheet = self.BG_STYLESHEET.replace(
                "* { model: {{ inputs.coder_pool | default('coders-a-bg') }}; }",
                "* { model: coders-a; }")
            found = self.run_r16(self.root(tmp, stylesheet=stylesheet, drop_class=True))
            self.assertEqual(found, [("R16", "*"), ("R16", "phase.work")], found)

    def test_a_missing_guard_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r16(self.root(tmp, guard="")), [("R16", "box-guard")])

    def test_a_package_left_on_the_default_run_branch_is_reported(self):
        # No `[run.run_branch]` at all: fabro's default (or the target repository's) decides,
        # and that default pushes a checkpoint after every stage (D9).
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r16(self.root(tmp, run_branch=None)),
                             [("R16", "run_branch")])

    def test_a_run_branch_that_pushes_is_reported_and_one_that_does_not_passes(self):
        # `push = false` keeps the checkpoints in the sandbox, which writes nothing to GitHub;
        # a job that must push (the PR doctor) does it explicitly in its last node.
        with tempfile.TemporaryDirectory() as tmp:
            found = self.run_r16(self.root(tmp, run_branch="enabled = true\npush = true"))
            self.assertEqual(found, [("R16", "run_branch")])
        with tempfile.TemporaryDirectory() as tmp:
            found = self.run_r16(self.root(tmp, run_branch="enabled = true\npush = false"))
            self.assertEqual(found, [])

    def test_a_guard_that_is_not_the_c10_hook_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            wrong = self.GUARD.replace('timeout = "30s"', 'timeout = "60s"')
            self.assertEqual(self.run_r16(self.root(tmp, guard=wrong)), [("R16", "box-guard")])

    def test_a_claim_hook_in_a_background_package_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self.run_r16(self.root(tmp, claim_hook=True))
            self.assertEqual(found, [("R16", "box-claim")], found)

    def test_a_claim_node_without_the_box_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self.run_r16(self.root(tmp, no_box_write=True))
            self.assertEqual(found, [("R16", "claim")], found)

    def test_the_real_box_noop_package_obeys_every_clause(self):
        pkg = REAL / ".fabro/workflows/box-noop"
        found = cgi.package_violations(pkg, REAL / ".fabro/workflows")[0]
        self.assertEqual([v for v in found if v[1] == "R16"], [])


class LeasedBoxPackages(unittest.TestCase):
    """R17: a leased box package (issue-sharpening C9, ADR 0033): every model is the run's -bg
    `model_pool`, every agent node has a class, `ralph`'s claim hook and no guard, no fallbacks,
    no run branch, a claim that writes the box file, and every agent stage a box stage."""

    STYLESHEET = ("*        { model: {{ inputs.model_pool | default('coders-a-bg') }}; }\n"
                  ".sharpen { model: {{ inputs.model_pool | default('coders-a-bg') }}; }")
    CLAIM = ('\n[[run.hooks]]\nid = "box-claim"\nevent = "stage_start"\nmatcher = "^agent$"\n'
             'blocking = true\nsandbox = true\ntimeout = "60s"\nscript = "fabro-io box-claim; exit 0"\n')
    GUARD = ('\n[[run.hooks]]\nid = "box-guard"\nevent = "stage_start"\nmatcher = "^agent$"\n'
             'blocking = true\nsandbox = true\ntimeout = "30s"\n'
             'script = "fabro-io box-guard; [ $? -eq 2 ] && exit 2; exit 0"\n')

    def setUp(self) -> None:
        # `work` is a box agent stage, so R20's coverage rule wants a SPECS entry or an
        # exception; the fixture has no deadline hook, so the exception stands in for one.
        self._exempt = ("leased", "work")
        cgi.DEADLINE_EXEMPT[self._exempt] = "fixture"

    def tearDown(self) -> None:
        cgi.DEADLINE_EXEMPT.pop(self._exempt, None)

    def root(self, tmp: str, *, stylesheet: str | None = None, hooks: str | None = None,
             fallbacks: bool = False, run_branch: str | None = "enabled = false",
             box_write: bool = True, node_class: str | None = "sharpen", box: object = True) -> Path:
        root = Path(tmp) / "r"
        pkg = root / ".fabro/workflows/leased"
        pkg.mkdir(parents=True)
        cls = f', class="{node_class}"' if node_class else ""
        write = "echo x > /tmp/fabro/box" if box_write else "true"
        (pkg / "workflow.fabro").write_text(
            'digraph L {\n  graph [stall_timeout="30m", default_fidelity="truncate", model_stylesheet="'
            + (stylesheet or self.STYLESHEET) + '"]\n'
            '  start [shape=Mdiamond]\n  exit [shape=Msquare]\n'
            f'  claim [shape=parallelogram, timeout="5m", script="{write}"]\n'
            f'  work [label="Work", prompt="Do it"{cls}]\n'
            '  start -> claim\n  claim -> work\n  work -> exit\n}\n')
        toml = '_version = 1\n[workflow]\ngraph = "workflow.fabro"\n'
        if run_branch is not None:
            toml += f"[run.run_branch]\n{run_branch}\n"
        toml += self.CLAIM if hooks is None else hooks
        toml += "\n[[run.hooks]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in NO_HUMAN.items())
        if fallbacks:
            toml += '[run.model.fallbacks]\n"glm-5.3" = ["glm-5.3-flash"]\n'
        (pkg / "workflow.toml").write_text(toml)
        io = root / ".fabro/workflows/_io"
        io.mkdir()
        stage = {"box": box} if box is not None else {}
        (io / "manifest.json").write_text(json.dumps({"workflows": {"leased": {"stages": {"work": stage}}}, "phases": {}}))
        return root

    def run_r17(self, root: Path) -> list[tuple[str, str]]:
        saved = cgi.LEASED_BOX_PACKAGES
        cgi.LEASED_BOX_PACKAGES = ["leased"]
        try:
            return [(rule, node) for _, rule, node, _ in cgi.run(root) if rule == "R17"]
        finally:
            cgi.LEASED_BOX_PACKAGES = saved

    def violations(self, root: Path) -> list[tuple]:
        saved = cgi.LEASED_BOX_PACKAGES
        cgi.LEASED_BOX_PACKAGES = ["leased"]
        try:
            return cgi.run(root)
        finally:
            cgi.LEASED_BOX_PACKAGES = saved

    def test_a_leased_package_that_obeys_every_clause_passes_every_rule(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.violations(self.root(tmp)), [])

    def test_a_hosted_model_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            hosted = "* { model: glm-5.3; }\n.sharpen { model: {{ inputs.model_pool | default('coders-a-bg') }}; }"
            self.assertEqual(self.run_r17(self.root(tmp, stylesheet=hosted)), [("R17", "*")])

    def test_a_model_that_is_not_a_bg_row_or_not_the_model_pool_is_reported(self):
        for bad in ("{{ inputs.model_pool | default('coders-a') }}",
                    "{{ inputs.coder_pool | default('coders-a-bg') }}"):
            with self.subTest(model=bad), tempfile.TemporaryDirectory() as tmp:
                sheet = f"* {{ model: {bad}; }}\n.sharpen {{ model: {bad}; }}"
                self.assertEqual(self.run_r17(self.root(tmp, stylesheet=sheet)), [("R17", "*"), ("R17", ".sharpen")])

    def test_an_agent_node_with_no_class_or_an_undefined_class_is_reported(self):
        for cls in (None, "ghost"):
            with self.subTest(node_class=cls), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(self.run_r17(self.root(tmp, node_class=cls)), [("R17", "work")])

    def test_a_missing_or_altered_claim_hook_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r17(self.root(tmp, hooks="")), [("R17", "box-claim")])
        with tempfile.TemporaryDirectory() as tmp:
            slow = self.CLAIM.replace('timeout = "60s"', 'timeout = "10s"')
            self.assertEqual(self.run_r17(self.root(tmp, hooks=slow)), [("R17", "box-claim")])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r17(self.root(tmp, hooks=self.CLAIM + self.CLAIM)), [("R17", "box-claim")])

    def test_a_guard_hook_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r17(self.root(tmp, hooks=self.CLAIM + self.GUARD)), [("R17", "box-guard")])

    def test_a_fallbacks_table_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r17(self.root(tmp, fallbacks=True)), [("R17", "fallbacks")])

    def test_a_run_branch_that_may_push_is_reported(self):
        for branch in (None, "enabled = true", "push = false"):
            with self.subTest(branch=branch), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(self.run_r17(self.root(tmp, run_branch=branch)), [("R17", "run_branch")])

    def test_a_claim_that_writes_no_box_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_r17(self.root(tmp, box_write=False)), [("R17", "claim")])

    def test_an_agent_stage_that_is_not_a_box_stage_is_reported(self):
        for box in (False, None):
            with self.subTest(box=box), tempfile.TemporaryDirectory() as tmp:
                self.assertIn(("R17", "work"), self.run_r17(self.root(tmp, box=box)))

    def test_r15_leaves_a_leased_package_to_r17(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual([v for v in self.violations(self.root(tmp)) if v[1] == "R15"], [])

    def test_the_real_issue_sharpen_package_obeys_every_clause(self):
        pkg = REAL / ".fabro/workflows/issue-sharpen"
        found = cgi.package_violations(pkg, REAL / ".fabro/workflows")[0]
        self.assertEqual(found, [])
        self.assertEqual(cgi.LEASED_BOX_PACKAGES, ["issue-sharpen"])


class SoftDeadline(unittest.TestCase):
    """R20: the `fabro-io deadline` hook (#97) is exact, names only box agent stages of the root
    graph, fits MIN + 10 minutes inside each node's timeout, and covers every box agent stage:
    one that is in neither the SPECS nor `DEADLINE_EXEMPT` fails the package (#118)."""

    STYLESHEET = ("*        { model: glm-5.3; }\n"
                  ".box     { model: {{ inputs.coder_pool | default('coders-a') }}; }")
    WRAP = "; [ $? -eq 2 ] && exit 2; exit 0"
    HOOK = {"id": "io-deadline", "event": "pre_tool_use", "matcher": "^(other|review)$", "blocking": True,
            "sandbox": True, "timeout": "5s",
            "script": "fabro-io deadline other=30 review=30/15" + WRAP}

    def setUp(self) -> None:
        # The fixture's two box stages are out of the deadline by decision, like the real
        # exceptions: the class tests the hook's shape, the new tests below test coverage.
        self._exempt = {("dl", "review"): "fixture", ("dl", "other"): "fixture"}
        cgi.DEADLINE_EXEMPT.update(self._exempt)

    def tearDown(self) -> None:
        for key in self._exempt:
            cgi.DEADLINE_EXEMPT.pop(key, None)

    def root(self, tmp: str, hooks: list[dict] | None = None, *, review_timeout: str | None = "45m",
             review_box: object = True, with_manifest: bool = True) -> Path:
        """A package of three root agent stages: `review` and `other` on the box, `hosted` not."""
        root = Path(tmp) / "r"
        pkg = root / ".fabro/workflows/dl"
        pkg.mkdir(parents=True)
        timeout = f', timeout="{review_timeout}"' if review_timeout else ""
        (pkg / "workflow.fabro").write_text(
            'digraph D {\n  graph [stall_timeout="90m", default_fidelity="truncate", model_stylesheet="'
            + self.STYLESHEET + '"]\n'
            '  start [shape=Mdiamond]\n  exit [shape=Msquare]\n'
            f'  review [label="Review", prompt="Do it", class="box"{timeout}]\n'
            '  other [label="Other", prompt="Do it", class="box", timeout="1h"]\n'
            '  hosted [label="Hosted", prompt="Do it", timeout="45m"]\n'
            '  start -> review -> other -> hosted -> exit\n}\n')
        toml = '_version = 1\n[workflow]\ngraph = "workflow.fabro"\n' + "".join(
            "\n[[run.hooks]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in h.items())
            for h in (hooks or []) + [NO_HUMAN])
        (pkg / "workflow.toml").write_text(toml)
        if with_manifest:
            io = root / ".fabro/workflows/_io"
            io.mkdir()
            stages = {"review": {"box": review_box}, "other": {"box": True}, "hosted": {"box": False}}
            (io / "manifest.json").write_text(json.dumps({"workflows": {"dl": {"stages": stages}}, "phases": {}}))
        return root

    def found(self, hooks: list[dict] | None, **kw) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory() as tmp:
            return [(rule, node) for _, rule, node, _ in cgi.run(self.root(tmp, hooks, **kw))]

    def r20(self, hooks: list[dict] | None, **kw) -> list[tuple[str, str]]:
        """Only R20's findings: R5 also reports a matcher that names no running node."""
        return [(rule, node) for rule, node in self.found(hooks, **kw) if rule == "R20"]

    def hook(self, **changes) -> dict:
        return {**self.HOOK, **changes}

    def test_a_package_with_no_deadline_hook_fails_every_uncovered_box_stage(self):
        for key in (("dl", "review"), ("dl", "other")):
            cgi.DEADLINE_EXEMPT.pop(key)
        self.assertEqual(self.r20(None), [("R20", "other"), ("R20", "review")])

    def test_a_package_with_no_hook_passes_when_every_box_stage_is_exempt(self):
        self.assertEqual(self.found(None), [])

    def test_a_box_stage_in_neither_the_specs_nor_the_exception_table_is_reported(self):
        hook = self.hook(matcher="^(other)$", script=f"fabro-io deadline other=30{self.WRAP}")
        cgi.DEADLINE_EXEMPT.pop(("dl", "review"))
        self.assertEqual(self.r20([hook]), [("R20", "review")])

    def test_the_exception_table_entry_names_a_node_the_graph_does_not_have(self):
        # An exception for a stage the package does not run is harmless: coverage only walks
        # the graph's own agent stages, so the stale entry is ignored.
        cgi.DEADLINE_EXEMPT[("dl", "ghost")] = "fixture"
        self.assertEqual(self.found([self.HOOK]), [])

    def test_the_exact_hook_passes_every_rule(self):
        self.assertEqual(self.found([self.HOOK]), [])

    def test_a_timeout_of_exactly_min_plus_ten_passes_and_one_second_less_fails(self):
        self.assertEqual(self.found([self.HOOK], review_timeout="2400s"), [])
        self.assertEqual(self.r20([self.HOOK], review_timeout="2399s"), [("R20", "review")])

    def test_any_changed_field_is_reported(self):
        for field, value in (("event", "stage_start"), ("blocking", False), ("sandbox", False), ("timeout", "30s")):
            with self.subTest(field=field):
                self.assertEqual(self.r20([self.hook(**{field: value})]), [("R20", "io-deadline")])

    def test_a_script_that_is_not_the_exact_wrapper_is_reported(self):
        for script in ("fabro-io deadline other=30 review=30/15; exit 0",
                       "fabro-io deadline other=30 review=30/15; [ $? -eq 2 ] && exit 2",
                       "fabro-io deadline other=30 review=30/15",
                       "fabro-io  deadline other=30 review=30/15" + self.WRAP):
            with self.subTest(script=script):
                self.assertEqual(self.r20([self.hook(script=script)]), [("R20", "io-deadline")])

    def test_specs_that_are_unsorted_duplicated_or_malformed_are_reported(self):
        for specs in ("review=30/15 other=30", "other=30 other=30 review=30", "other=30 review=0",
                      "other=30 review=30/", "other=30 review", "other=30 review=3m"):
            with self.subTest(specs=specs):
                found = self.r20([self.hook(script=f"fabro-io deadline {specs}{self.WRAP}")])
                self.assertTrue(found and {rule for rule, _ in found} == {"R20"}, found)

    def test_a_matcher_that_is_not_exactly_the_spec_nodes_is_reported(self):
        for matcher in ("^(review|other)$", "^(other)$", "^(other|review|hosted)$", "(other|review)", "^agent$"):
            with self.subTest(matcher=matcher):
                self.assertEqual(self.r20([self.hook(matcher=matcher)]), [("R20", "io-deadline")])

    def test_a_node_that_is_not_an_agent_of_the_root_graph_is_reported(self):
        for node in ("start", "phase.work", "ghost"):
            with self.subTest(node=node):
                specs = f"fabro-io deadline {node}=30{self.WRAP}"
                self.assertIn(("R20", node), self.r20([self.hook(matcher=f"^({node})$", script=specs)]))

    def test_a_hosted_stage_is_reported(self):
        hook = self.hook(matcher="^(hosted)$", script=f"fabro-io deadline hosted=30{self.WRAP}")
        self.assertEqual(self.r20([hook]), [("R20", "hosted")])

    def test_a_stage_that_is_not_a_box_stage_in_the_manifest_is_reported(self):
        self.assertEqual(self.found([self.HOOK], review_box="plan-arm"), [("R13", "review"), ("R20", "review")])
        self.assertIn(("R20", "review"), self.r20([self.HOOK], with_manifest=False))

    def test_a_timeout_too_close_to_the_deadline_is_reported(self):
        self.assertEqual(self.r20([self.HOOK], review_timeout="39m"), [("R20", "review")])
        self.assertEqual(self.r20([self.HOOK], review_timeout="1800s"), [("R20", "review")])

    def test_a_node_with_no_timeout_or_an_unreadable_one_is_reported(self):
        self.assertEqual(self.r20([self.HOOK], review_timeout=None), [("R20", "review")])
        self.assertEqual(self.r20([self.HOOK], review_timeout="45"), [("R20", "review")])

    def test_a_rerun_limit_above_the_limit_is_reported(self):
        hook = self.hook(script=f"fabro-io deadline other=30 review=15/30{self.WRAP}")
        self.assertEqual(self.r20([hook]), [("R20", "review")])

    def test_a_second_deadline_hook_is_reported(self):
        self.assertEqual(self.r20([self.HOOK, self.hook(id="again")]), [("R20", "again")])


class NoHumanQuestion(unittest.TestCase):
    """R21: fabro's model question tools are refused on every agent stage (#106).

    fabro registers `request_user_input` (OpenAI profile) and `AskUserQuestion` (Anthropic) on
    every root agent stage, and a run's `[run.execution] approval` is `prompt`, so a question
    blocks on the web interviewer while fabro suspends the stage timeout. A hook that does not
    block leaves the stage able to park on a person who is not there."""

    GRAPH = ('digraph N {\n  graph [stall_timeout="30m", default_fidelity="truncate", '
             'model_stylesheet="* { model: glm-5.3; }"]\n'
             '  start [shape=Mdiamond]\n  exit [shape=Msquare]\n'
             '  work [label="Work", prompt="Do it"]\n'
             '  check [shape=parallelogram, timeout="5m", script="true"]\n'
             '  start -> work -> check -> exit\n}\n')
    COMMANDS = ('digraph C {\n  graph [stall_timeout="30m", model_stylesheet="* { model: glm-5.3; }"]\n'
                '  start [shape=Mdiamond]\n  exit [shape=Msquare]\n'
                '  check [shape=parallelogram, timeout="5m", script="true"]\n'
                '  start -> check -> exit\n}\n')

    def root(self, tmp: str, hooks: list[dict] | None, *, agent: bool = True) -> Path:
        root = Path(tmp) / "r"
        pkg = root / ".fabro/workflows/nq"
        pkg.mkdir(parents=True)
        (pkg / "workflow.fabro").write_text(self.GRAPH if agent else self.COMMANDS)
        toml = '_version = 1\n[workflow]\ngraph = "workflow.fabro"\n' + "".join(
            "\n[[run.hooks]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in h.items())
            for h in hooks or [])
        (pkg / "workflow.toml").write_text(toml)
        return root

    def found(self, hooks: list[dict] | None, **kw) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory() as tmp:
            return [(rule, node) for _, rule, node, _ in cgi.run(self.root(tmp, hooks, **kw))]

    def r21(self, hooks: list[dict] | None, **kw) -> list[tuple[str, str]]:
        """Only R21's findings: R5 also reports a matcher that names no running node."""
        return [(rule, node) for rule, node in self.found(hooks, **kw) if rule == "R21"]

    def hook(self, **changes) -> dict:
        return {**NO_HUMAN, **changes}

    def test_the_exact_hook_passes_every_rule(self):
        self.assertEqual(self.found([NO_HUMAN]), [])

    def test_a_package_with_an_agent_stage_and_no_hook_is_reported(self):
        self.assertEqual(self.r21(None), [("R21", "no-human-question")])

    def test_a_package_with_no_agent_stage_passes_without_the_hook(self):
        self.assertEqual(self.found(None, agent=False), [])

    def test_a_package_with_no_agent_stage_and_the_hook_is_reported(self):
        self.assertEqual(self.r21([NO_HUMAN], agent=False), [("R21", "no-human-question")])

    def test_any_changed_field_is_reported(self):
        for field, value in (("event", "stage_start"), ("blocking", False), ("sandbox", True),
                             ("timeout", "30s")):
            with self.subTest(field=field):
                self.assertEqual(self.r21([self.hook(**{field: value})]), [("R21", "no-human-question")])

    def test_a_matcher_that_misses_either_tool_name_is_reported(self):
        for matcher in ("^(request_user_input)$", "^(AskUserQuestion)$", "^agent$", ""):
            with self.subTest(matcher=matcher):
                self.assertEqual(self.r21([self.hook(matcher=matcher)]), [("R21", "no-human-question")])

    def test_a_matcher_that_also_names_a_node_is_reported(self):
        self.assertEqual(self.r21([self.hook(matcher="^(request_user_input|AskUserQuestion|work)$")]),
                         [("R21", "no-human-question")])

    def test_a_script_that_proceeds_or_prints_no_decision_is_reported(self):
        for script in ("printf '%s' '{\"decision\":\"block\"}'; exit 0",
                       "printf '%s' '{\"decision\":\"skip\"}'; exit 2",
                       "exit 2"):
            with self.subTest(script=script):
                self.assertEqual(self.r21([self.hook(script=script)]), [("R21", "no-human-question")])

    def test_a_second_hook_is_reported(self):
        self.assertEqual(self.r21([NO_HUMAN, self.hook(id="again")]), [("R21", "again")])


class Counts(unittest.TestCase):
    def test_spliced_counts_match_the_agents_baselines(self):
        self.assertEqual(cgi.spliced_counts(REAL), {
            # gate-relief task 05 (#29): refute_fix and refute_fix_gate, +2 nodes and +5 edges in
            # each importer of _shared/review-merge. #37: resolve_base and resolve_base_gate, +2 nodes
            # and +6 edges in each importer. #35: drop_unreviewed and final_fix_prep, +2 nodes and +9
            # edges in backlog only. #17 (docs/unmet-criteria): return_to_triage and task_block_gate,
            # +2 nodes and +6 edges in backlog only. Closing the plan trial (#25, ADR 0030) removed
            # `improve` (-1 node and -2 edges) and the three arm-split edge pairs (-3 edges); the
            # trial had added plan at +1 node and +5 edges. `fabro validate` (check-host) confirms them.
            # Part B (pre-review-and-calibration): pre_review_prep, pre_review and
            # pre_review_check between next_task and extra_prep -- +3 nodes, +4 edges (the
            # standard lane's edge moves onto the prep, and four more funnel into extra_prep).
            "backlog": (84, 209),
            "pr-review": (39, 87),
            "issue-triage": (16, 36),
            "arch-review": (24, 54),
            # Task 02 skeleton (ADR 0022). Task 10 records the `fabro validate` baseline.
            "dependabot": (51, 115),
            # Task 05 skeleton (fast-path series): no agent stage. Expected, unverified until check-host.
            "merge-queue": (8, 10),
            # Scout (ADR 0027, task 04): no agent stage. Confirmed by `make check-host`
            # on 2026-10-16 (task 07 of docs/scout/).
            "scout": (9, 11),
            # box-noop (more-local-inference task 04): start -> claim -> work -> exit. The
            # offline count; `fabro validate` for it is the operator's task 12.
            "box-noop": (4, 3),
            # issue-precheck (more-local-inference task 07): start, exit, claim, stop, prep,
            # check, gate, post -- 8 nodes, 11 edges.
            "issue-precheck": (8, 11),
            # issue-sharpen (issue-sharpening 01): start, exit, claim, prep, draft, draft_gate,
            # record, plus (task 02) comprehend, verify, preserve and audit_gate, plus (task 03)
            # apply, recheck_prep, recheck, recheck_gate, recheck_post, post and fail -- 18
            # nodes, 35 edges.
            "issue-sharpen": (18, 35),
            # context-pack (more-local-inference task 08): the same shape -- claim, stop, prep,
            # gather, gate, post.
            "context-pack": (8, 11),
            # precheck-calibration: start, exit, claim, prep, check, gate, record -- no `stop`
            # (it re-checks issues that already have a live marker) and no `post` (it writes
            # nothing). 9 edges: 2 into exit from claim and prep, 2 out of gate, 1 out of record.
            "precheck-calibration": (7, 9),
            # flaky-investigation (more-local-inference task 10): issue-precheck's shape --
            # start, exit, claim, stop, prep, investigate, gate, post -- with one agent stage.
            "flaky-investigation": (8, 11),
            # repo-orientation (task 10): the same shape again, with no issue number.
            "repo-orientation": (8, 11),
            # Ralph (ADR 0029, docs/ralph). The series builds the package over tasks 02-08, so
            # this pair grows with each one; it is the offline parser's count, not a
            # `fabro validate` baseline. Task 12 records the validated numbers in AGENTS.md.
            # Part B: the same three nodes between `pick` and `final_merge` on the
            # `loop=done && phase=pre` edge only -- +3 nodes, +4 edges. `loop=exhausted` still
            # goes straight to `final_merge`. 2026-11-02: `criterion_checks` (+1 node), and the
            # round's new routes -- refute_prep->review_prep, review_prep->spec,
            # standards->review_gate, criterion_checks->hygiene -- +4 edges.
            # 2026-11-12: the plan review (plan_review_prep, plan_review, plan_review_gate: +3
            # nodes, +8 edges) and the local review in place of the pre-review (local_review_prep,
            # local_standards, local_spec, local_review_gate replace pre_review_prep, pre_review
            # and pre_review_check: +1 node; +8 edges for the four, -5 for the three, and the
            # done edge from `pick` goes straight to final_merge again: net -4 on that half).
            # 2026-12-08 (refuter-escalation 03): the hold's escalation -- refute_escalate_prep,
            # refute_escalate and refute_escalate_gate, +3 nodes; refute_gate's hold edge splits
            # in two (+1), and the three nodes carry five edges: 62 nodes, 161 edges.
            "ralph": (62, 161),
            # ralph-v2 (ADR 0034, docs/plans/ralph-v2/05): ralph minus the fourth rung -- one
            # node and its four edges -- with v2's stylesheet and fallbacks. Task 07 adds the
            # Task plan: task_plan and task_plan_gate, and pick's split out of excerpts for
            # the step, +2 nodes and +5 edges. Task 08 adds the review loop: the prep, the two
            # reviewers, their two check nodes, their two hosted fallbacks and the gate, eight
            # nodes, and `pick`'s review branch, `record`'s review edge and the loop's own
            # fifteen edges, +19. Task 09 moves the issue-level round's edges -- the reviews
            # before the Refuter, and `review_prep`'s split into three instead of two: +1 edge,
            # 68 nodes and 176 edges (`fabro validate` confirms).
            # 2026-12-08 (refuter-escalation 04): the hold's escalation, R10 copies of ralph's
            # refute_escalate_prep, refute_escalate and refute_escalate_gate (+3 nodes);
            # refute_gate's hold edge splits in two (+1) and the three nodes carry five edges:
            # 71 nodes and 182 edges.
            "ralph-v2": (71, 182),
        })


class Copies(unittest.TestCase):
    """R10: ralph's copies must equal their originals plus the recorded replacements."""

    def _root(self, tmp, copy_script, original_script):
        root = Path(tmp)
        (root / ".fabro/workflows/ralph").mkdir(parents=True)
        (root / ".fabro/workflows/orig").mkdir(parents=True)
        (root / ".fabro/workflows/orig/workflow.fabro").write_text(
            f'digraph O {{ a [script="{original_script}"] }}\n')
        (root / ".fabro/workflows/ralph/workflow.fabro").write_text(
            f'digraph R {{ b [script="{copy_script}"] }}\n')
        return root

    def _violations(self, tmp, copy_script, original_script, repls):
        saved = cgi.R10_COPIES, cgi.R10_PROMPTS
        try:
            cgi.R10_COPIES = [("b", ".fabro/workflows/orig/workflow.fabro", "a", tuple(repls))]
            cgi.R10_PROMPTS = []
            return cgi.r10_copies(self._root(tmp, copy_script, original_script))
        finally:
            cgi.R10_COPIES, cgi.R10_PROMPTS = saved

    def test_a_byte_identical_copy_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._violations(tmp, "echo hi", "echo hi", []), [])

    def test_one_character_of_drift_fails_and_names_the_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, "echo ho", "echo hi", [])
            self.assertEqual([(r, n) for _, r, n, _ in found], [("R10", "b")], found)
            self.assertIn("drifted", found[0][3])

    def test_a_replacement_that_occurs_twice_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, "echo hi one", "echo hi one; echo hi one", [("echo hi", "echo hey")])
            self.assertEqual(len(found), 1, found)
            self.assertIn("occurs 2 times", found[0][3])

    def test_a_replacement_that_does_not_occur_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, "echo hi", "echo hi", [("echo bye", "echo hey")])
            self.assertEqual(len(found), 1, found)
            self.assertIn("occurs 0 times", found[0][3])

    def test_a_recorded_replacement_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._violations(tmp, "echo hey", "echo hi", [("echo hi", "echo hey")]), [])


class CalibrationCopies(unittest.TestCase):
    """R10's second table: `precheck-calibration` runs the live precheck's own nodes."""

    def _root(self, tmp, *, copy_script: str, original_script: str,
              copy_prompt: str = "same", original_prompt: str = "same") -> Path:
        root = Path(tmp)
        (root / ".fabro/workflows/orig/prompts").mkdir(parents=True)
        (root / ".fabro/workflows/precheck-calibration/prompts").mkdir(parents=True)
        (root / ".fabro/workflows/orig/workflow.fabro").write_text(
            f'digraph O {{ a [script="{original_script}"] '
            'b [prompt="@prompts/check.md.j2"] }\n')
        (root / ".fabro/workflows/orig/prompts/check.md.j2").write_text(original_prompt)
        (root / ".fabro/workflows/precheck-calibration/workflow.fabro").write_text(
            f'digraph C {{ a [script="{copy_script}"] '
            'b [prompt="@prompts/check.md.j2"] }\n')
        (root / ".fabro/workflows/precheck-calibration/prompts/check.md.j2").write_text(copy_prompt)
        return root

    def _violations(self, tmp, **kw):
        saved = cgi.R10_CALIBRATION_COPIES
        try:
            cgi.R10_CALIBRATION_COPIES = {
                "precheck-calibration": (
                    ".fabro/workflows/orig/workflow.fabro", ("a",), "b",
                    tuple(kw.pop("repls", ())),
                )
            }
            return cgi.r10_calibration_copies(self._root(tmp, **kw))
        finally:
            cgi.R10_CALIBRATION_COPIES = saved

    def test_identical_nodes_and_prompt_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._violations(tmp, copy_script="echo hi",
                                              original_script="echo hi"), [])

    def test_one_character_of_script_drift_fails_and_names_the_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, copy_script="echo ho", original_script="echo hi")
            self.assertEqual([(r, n) for _, r, n, _ in found], [("R10", "a")], found)
            self.assertIn("drifted", found[0][3])

    def test_one_character_of_prompt_drift_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, copy_script="echo hi", original_script="echo hi",
                                     copy_prompt="same\n", original_prompt="same")
            self.assertEqual([(r, n) for _, r, n, _ in found], [("R10", "b")], found)

    def test_a_recorded_replacement_passes_and_a_missing_one_fails(self):
        """`flaky-investigation` runs the precheck's `prep` with its own staging directory, and
        the replacement is how that difference is recorded rather than discovered later."""
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(
                self._violations(tmp, copy_script="echo /tmp/fabro/flaky",
                                 original_script="echo /tmp/fabro/precheck",
                                 repls=[("/tmp/fabro/precheck", "/tmp/fabro/flaky")]), [])
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, copy_script="echo /tmp/fabro/flaky",
                                     original_script="echo /tmp/fabro/precheck")
            self.assertEqual([(r, n) for _, r, n, _ in found], [("R10", "a")], found)
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, copy_script="echo x", original_script="echo x",
                                     repls=[("nothing here", "nothing")])
            self.assertEqual([(r, n) for _, r, n, _ in found], [("R10", "a")], found)
            self.assertIn("occurs 0 times", found[0][3])

    def test_a_package_with_its_own_rubric_compares_no_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy_script="echo hi", original_script="echo hi",
                              copy_prompt="ours", original_prompt="theirs")
            saved = cgi.R10_CALIBRATION_COPIES
            try:
                cgi.R10_CALIBRATION_COPIES = {
                    "precheck-calibration": (
                        ".fabro/workflows/orig/workflow.fabro", ("a",), "",
                        (),
                    )
                }
                self.assertEqual(cgi.r10_calibration_copies(root), [])
            finally:
                cgi.R10_CALIBRATION_COPIES = saved

    def test_the_real_calibration_package_matches_the_live_precheck(self):
        self.assertEqual(cgi.r10_calibration_copies(REAL), [])


class R10V2Copies(unittest.TestCase):
    """R10 for ralph-v2: each copy equals ralph's node plus its recorded replacements."""

    NODES = 'b [script="echo hi"] a [prompt="@prompts/p.md.j2"]'

    def _root(self, tmp, *, original: str = NODES, copy: str = NODES,
              original_prompt: str = "same", copy_prompt: str = "same") -> Path:
        root = Path(tmp)
        (root / ".fabro/workflows/ralph/prompts").mkdir(parents=True)
        (root / ".fabro/workflows/ralph-v2/prompts").mkdir(parents=True)
        (root / ".fabro/workflows/ralph/workflow.fabro").write_text(
            f"digraph R {{ {original} }}\n")
        (root / ".fabro/workflows/ralph/prompts/p.md.j2").write_text(original_prompt)
        (root / ".fabro/workflows/ralph-v2/workflow.fabro").write_text(f"digraph V {{ {copy} }}\n")
        (root / ".fabro/workflows/ralph-v2/prompts/p.md.j2").write_text(copy_prompt)
        return root

    def _violations(self, root: Path, *, copies: tuple[str, ...] = ("b",),
                    repls: tuple[tuple[str, str], ...] = (), prompts: tuple[str, ...] = ("a",),
                    own: tuple[str, ...] = ()) -> list[tuple]:
        saved = cgi.R10_V2_COPIES, cgi.R10_V2_PROMPTS, cgi.R10_V2_OWN
        try:
            cgi.R10_V2_COPIES = [(node, tuple(repls) if node == "b" else ()) for node in copies]
            cgi.R10_V2_PROMPTS = list(prompts)
            cgi.R10_V2_OWN = set(own)
            return cgi.r10_v2_copies(root)
        finally:
            cgi.R10_V2_COPIES, cgi.R10_V2_PROMPTS, cgi.R10_V2_OWN = saved

    def test_a_clean_pair_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self._violations(self._root(tmp)), [])

    def test_a_recorded_replacement_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy=R10V2Copies.NODES.replace("echo hi", "echo hey"))
            self.assertEqual(
                self._violations(root, repls=(("echo hi", "echo hey"),)), [])

    def test_one_character_of_drift_fails_and_names_the_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy=R10V2Copies.NODES.replace("echo hi", "echo ho"))
            found = self._violations(root)
            self.assertEqual(found, [("ralph-v2", "R10", "b",
                                      "drifted from ralph b; record the difference as a replacement")])

    def test_a_missing_copy_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy='a [prompt="@prompts/p.md.j2"]')
            self.assertEqual([(p, r, n) for p, r, n, _ in self._violations(root)],
                             [("ralph-v2", "R10", "b")])

    def test_an_original_that_is_gone_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, original='a [prompt="@prompts/p.md.j2"]')
            found = self._violations(root)
            self.assertIn("ralph has no node b", found[0][3], found)

    def test_a_prompt_that_drifted_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy_prompt="same\n")
            self.assertEqual([(r, n) for _, r, n, _ in self._violations(root)],
                             [("R10", "a")])

    def test_a_command_node_ralph_also_has_must_be_recorded(self):
        """The coverage half: a copy nobody listed is a copy nobody checks."""
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy=R10V2Copies.NODES + ' c [script="echo hi"]',
                              original=R10V2Copies.NODES + ' c [script="echo hi"]')
            found = self._violations(root)
            self.assertEqual([(r, n) for _, r, n, _ in found], [("R10", "c")], found)
            self.assertIn("neither R10_V2_COPIES", found[0][3])
            # Recorded as ralph-v2's own, it is not a copy and needs no row.
            self.assertEqual(self._violations(root, own=("c",)), [])

    def test_a_node_ralph_does_not_have_needs_no_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._root(tmp, copy=R10V2Copies.NODES + ' c [script="echo mine"]')
            self.assertEqual(self._violations(root), [])

    def test_either_graph_missing_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cgi.r10_v2_copies(Path(tmp)), [])

    def test_the_real_copies_match_ralph(self):
        self.assertEqual(cgi.r10_v2_copies(REAL), [])
        # `pick` and `record` are ralph-v2's own: task 07 rewrote both for the Task loop (C1),
        # so no row above can compare them. Task 08's eight nodes are new, so R10 has no
        # original to hold them to; R19 does.
        self.assertEqual(cgi.R10_V2_OWN, {"pick", "record"})

    def test_each_copy_carries_the_one_comment_line(self):
        """P14 (docs/plans/ralph-v2/00): a copied node carries `// copy: ralph.<node>` and no
        other prose, so the new graph does not grow v1's comments back. `resolve_merge` may
        keep the second line task 05 asked for: that its 60m is unmeasured."""
        lines = (REAL / cgi.RALPH_V2_GRAPH).read_text().split("\n")
        keeps_its_reason = {"resolve_merge"}
        prose = []
        for node, _ in cgi.R10_V2_COPIES:
            start = next(i for i, line in enumerate(lines) if line.startswith(f"    {node} ["))
            block, i = [], start - 1
            while i >= 0 and lines[i].startswith("    //"):
                block.insert(0, lines[i].strip())
                i -= 1
            first = [f"// copy: ralph.{node}"]
            if block != first and not (node in keeps_its_reason and block[:1] == first):
                prose.append((node, block))
        self.assertEqual(prose, [])


class RealTree(unittest.TestCase):
    def test_real_tree_is_clean(self):
        self.assertEqual(cgi.run(REAL), [])


class Reader(unittest.TestCase):
    def test_a_script_with_escaped_quotes_braces_and_a_comment_marker_in_a_string(self):
        text = ('digraph X { c [script="if [ -z \\"$X\\" ]; then echo \'{}\'"]; '
                'd [label="see // here"]; }')
        g = cgi.read_graph(text)
        nodes = {s["Node"]["id"]: dict(s["Node"]["attrs"]) for s in g["statements"] if "Node" in s}
        self.assertEqual(nodes["c"]["script"], "if [ -z \"$X\" ]; then echo '{}'")
        self.assertEqual(nodes["d"]["label"], "see // here")

    def test_subgraph_node_defaults_and_ports_are_refused(self):
        for text in ("digraph X { subgraph cluster_a { a } }",
                     "digraph X { node [shape=box]; a }",
                     "digraph X { edge [color=red]; a -> b }",
                     "digraph X { a:port -> b }",
                     "digraph X { a [label=<html>] }",
                     "graph X { a -- b }"):
            with self.subTest(text=text):
                with self.assertRaises(cgi.ReaderError):
                    cgi.read_graph(text)

    def test_a_chain_is_one_edge_statement_with_its_attributes_once(self):
        g = cgi.read_graph('digraph X { a -> b -> c [condition="outcome=succeeded"] }')
        edges = [s["Edge"] for s in g["statements"] if "Edge" in s]
        self.assertEqual(edges, [{"nodes": ["a", "b", "c"], "attrs": [["condition", "outcome=succeeded"]]}])

    def test_the_duration_units_are_seconds_minutes_and_hours_only(self):
        self.assertEqual(cgi.dur("1h"), 3600)
        self.assertEqual(cgi.dur("15m"), 900)
        self.assertEqual(cgi.dur("30s"), 30)
        for bad in ("10x", "1.5m", "", None, "90"):
            with self.subTest(value=bad):
                self.assertIsNone(cgi.dur(bad))


if __name__ == "__main__":
    unittest.main()


class BackgroundPackageEnv(unittest.TestCase):
    """R16: a background package carries the three variables `box-guard` reads.

    `flaky-investigation` and `repo-orientation` shipped without them on 2026-10-31: the hook
    was wired exactly as C10 gives it, the checker passed, and the guard logged one line and let
    every stage run, because it cannot find the box's `/health` URL or the run API.
    """

    def _violations(self, tmp, env: str) -> list[tuple]:
        root = Path(tmp)
        pkg = root / ".fabro/workflows/box-noop"
        pkg.mkdir(parents=True)
        (pkg / "workflow.fabro").write_text(
            'digraph B { start [shape=Mdiamond]; exit [shape=Msquare]; '
            'work [class="bg"]; start -> claim -> work -> exit; '
            'claim [script="echo /tmp/fabro/box"] }\n'
        )
        (pkg / "workflow.toml").write_text(
            '[workflow]\ngraph = "workflow.fabro"\n\n[run.run_branch]\nenabled = false\n'
            "\n[run.environment.env]\n" + env
            + "\n[[run.hooks]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in NO_HUMAN.items())
        )
        saved = cgi.BACKGROUND_PACKAGES
        try:
            cgi.BACKGROUND_PACKAGES = ["box-noop"]
            return cgi.run(root)
        finally:
            cgi.BACKGROUND_PACKAGES = saved

    def test_the_three_variables_are_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = self._violations(tmp, "")
            names = [row[2] for row in found if row[1] == "R16"]
            self.assertEqual(names.count("box-guard env"), 2, found)
            self.assertTrue(any("FABRO_API_URL" in row[3] for row in found if row[1] == "R16"))

    def test_carrying_them_passes(self):
        """The real tree is the proof: every background package carries all three."""
        self.assertEqual(
            [row for row in cgi.run(REAL) if row[1] == "R16" and row[2] == "box-guard env"], []
        )
