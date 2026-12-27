"""Validate the generated role packets without invoking agents or EDA."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from adapters import vcs_adapter
from capabilities import artifacts, methods
from engine.controller import Controller

VCS = ["python3", "/adapters/vcs_adapter.py"]
HEADER = "## VCS / URG 工程约定"


class VcsPromptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / "block"
        self.ctl = Controller(self.block, FRAMEWORK)
        self.ctl.initialize("vcs-prompt", flow="classic")
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 合成检查。")
        tools = artifacts.read_config(self.block / "config/tools.yaml")
        tools["environment"] = {"LICENSE_SERVER": "private-site.invalid", "TOKEN": "synthetic-secret"}
        for name in vcs_adapter.TOOLS:
            tools["tools"][name].update(command=VCS + ["--tool", name, "--job", "{job}", "--result", "{result}"],
                                        enabled=True, timeout_seconds=10)
        artifacts.write_config(self.block / "config/tools.yaml", tools)
        self.ctl.start()
        self.ctl.artifact("docs/详细设计方案.md", "design-only")
        self.ctl.artifact("docs/验证方案.md", "verification-only")

    def packet(self, name):
        state = self.ctl.state
        task = state["tasks"][name]
        task["basis_hash"] = artifacts.task_basis(state, task)
        base, _ = artifacts.prepare(self.block, FRAMEWORK, state, task)
        root = base / "input"
        for path in root.rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                for item in (b"synthetic-secret", b"private-site.invalid", b"/adapters/vcs_adapter.py"):
                    self.assertNotIn(item, data)
        return (root / "AGENTS.md").read_text(), artifacts.read_json(root / "task.json")["input_files"]

    def test_only_format_instructions_cross_the_design_boundary(self):
        self.assertNotIn(HEADER, self.packet("1")[0])
        for name in ("2.1", "2.3.offer", "2.4.r1", "3.1"):
            with self.subTest(name=name):
                text, inputs = self.packet(name)
                self.assertIn("engineering/design/<模块名>.sv", text)
                self.assertNotIn("合并为 engineering/design/dut.sv", text)
                self.assertNotIn("HARNESS_INJECT", text)
                self.assertNotIn("verification-only", text)
                if name == "3.1":
                    self.assertEqual(set(inputs), {"docs/详细设计方案.md"})

    def test_plans_implementation_and_reviews_use_the_same_verification_protocol(self):
        for name in ("2.2", "2.3.request", "2.3.confirm", "2.5.r2", "3.2", "3.5.r3"):
            with self.subTest(name=name):
                text, inputs = self.packet(name)
                for term in ("contracts/acceptance.json", "required_checks", "required_selftests",
                             "LINE", "GROUP", "covergroup", "engineering/verification/vcs.json",
                             "HARNESS_MODE", "HARNESS_SELFTEST", "HARNESS_CHECK", "HARNESS_INJECT",
                             "HARNESS_DETECTED", "HARNESS_DONE", "positive", "negative", "end_to_end"):
                    self.assertIn(term, text)
                if name == "3.2":
                    self.assertEqual(set(inputs), {"docs/验证方案.md"})

    def test_verification_skills_are_scoped_and_loaded_on_demand(self):
        skills = {"rtl-mutation-testing", "checker-selftest", "coverage-closure"}
        authors = ("2.2", "2.3.confirm", "3.2")
        for name in authors + ("1", "2.1", "2.3.request", "2.3.offer", "2.4.r1", "2.5.r2", "3.1", "3.5.r3"):
            with self.subTest(name=name):
                text, inputs = self.packet(name)
                task = self.ctl.state["tasks"][name]
                root = artifacts.task_workspace(self.block, task) / "input" / "skills"
                self.assertFalse(any(key.startswith("skills/") for key in inputs))
                if name not in authors:
                    self.assertFalse(root.exists())
                    continue
                self.assertEqual({p.parent.name for p in root.glob("*/SKILL.md")}, skills)
                for skill in skills:
                    guide = (root / skill / "SKILL.md").read_bytes()
                    self.assertEqual(guide, (FRAMEWORK / "skills" / skill / "SKILL.md").read_bytes())
                    self.assertIn(skill, text)
                    self.assertNotIn(guide.decode(), text)

    def test_documented_manifest_is_accepted_by_the_adapter(self):
        text, _ = self.packet("3.2")
        manifest = json.loads(next(line for line in text.splitlines() if line.startswith('{"top"')))
        root = self.block / "source"
        self.assertEqual(manifest["sources"], ["design/*.sv", "verification/tb.sv"])
        for path in ("design/dut.sv", "design/child.sv", "verification/tb.sv"):
            file = root / "engineering" / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("module " + file.stem + "; endmodule\n")
        artifacts.write_json(root / "engineering/verification/vcs.json", manifest)
        config = vcs_adapter.project(root, None)[0]
        self.assertEqual(config["sources"], ["design/child.sv", "design/dut.sv", "verification/tb.sv"])
        self.assertEqual(config["dut_modules"], ["dut", "child"])

    def test_rtl_guide_is_scoped_to_design_and_its_reviewers(self):
        guide, mandatory = artifacts.rtl_guide(FRAMEWORK)
        self.assertEqual(len(mandatory), 36)
        self.assertNotIn('LE-028', mandatory)
        for name in ('2.1', '2.3.offer', '2.4.r1', '3.1', '3.5.r1', '3.5.r2', '3.5.r3'):
            text, inputs = self.packet(name)
            self.assertEqual(text.count(guide), 1, name)
            self.assertNotIn(artifacts.RTL_GUIDE, inputs)
        for name in ('1', '2.2', '2.3.request', '2.3.confirm', '2.5.r1', '3.2'):
            self.assertNotIn('LE-021', self.packet(name)[0], name)

    def test_rtl_guide_survives_role_override_and_non_vcs_backend(self):
        cfg = self.ctl.state['baseline']['configs']
        cfg['agents']['role_files']['design_impl'] = 'AGENTS.md'
        cfg['tools']['tools']['coverage']['enabled'] = False
        text, inputs = self.packet('3.1')
        self.assertNotIn(HEADER, text)
        self.assertIn('首次编码和每轮修复', text)
        self.assertIn('LE-055', text)
        self.assertEqual(set(inputs), {'docs/详细设计方案.md'})

    def test_disabled_or_different_adapter_preserves_original_instructions(self):
        tools = self.ctl.state["baseline"]["configs"]["tools"]["tools"]
        original = (FRAMEWORK / "AGENTS.md").read_text() + "\n" + (FRAMEWORK / "roles/verification_impl.md").read_text()
        original += "\n" + methods.guidance(FRAMEWORK, "verification", {})
        self.assertIn("独立预测与反例检验", original)
        self.assertNotIn(HEADER, original)
        for enabled, command in ((False, VCS), (True, []), (True, ["python3", "/other/vcs_adapter.py"]),
                                 (True, ["python3", "custom.py", "/adapters/vcs_adapter.py"])):
            tools["coverage"].update(enabled=enabled, command=command)
            self.assertEqual(self.packet("3.2")[0], original)
