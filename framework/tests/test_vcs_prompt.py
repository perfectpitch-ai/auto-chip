"""Validate the generated role packets without invoking agents or EDA."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from adapters import vcs_adapter
from core import artifacts
from core.controller import Controller

VCS = ["python3", "/adapters/vcs_adapter.py"]
HEADER = "## VCS / URG 工程约定"


class VcsPromptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / "block"
        self.ctl = Controller(self.block, FRAMEWORK)
        self.ctl.initialize("vcs-prompt")
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 合成检查。")
        tools = artifacts.read_json(self.block / "config/tools.yaml")
        tools["environment"] = {"LICENSE_SERVER": "private-site.invalid", "TOKEN": "synthetic-secret"}
        for name in vcs_adapter.TOOLS:
            tools["tools"][name].update(command=VCS + ["--tool", name, "--job", "{job}", "--result", "{result}"],
                                        enabled=True, timeout_seconds=10)
        artifacts.write_json(self.block / "config/tools.yaml", tools)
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
                self.assertIn("engineering/design/dut.sv", text)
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

    def test_documented_manifest_is_accepted_by_the_adapter(self):
        text, _ = self.packet("3.2")
        manifest = json.loads(next(line for line in text.splitlines() if line.startswith('{"top"')))
        root = self.block / "source"
        for path in ("design/dut.sv", "verification/tb.sv"):
            file = root / "engineering" / path
            file.parent.mkdir(parents=True)
            file.write_text("module " + file.stem + "; endmodule\n")
        artifacts.write_json(root / "engineering/verification/vcs.json", manifest)
        self.assertEqual(vcs_adapter.project(root, None)[0], manifest)

    def test_disabled_or_different_adapter_preserves_original_instructions(self):
        tools = self.ctl.state["baseline"]["configs"]["tools"]["tools"]
        original = (FRAMEWORK / "AGENTS.md").read_text() + "\n" + (FRAMEWORK / "roles/verification_impl.md").read_text()
        for enabled, command in ((False, VCS), (True, []), (True, ["python3", "/other/vcs_adapter.py"]),
                                 (True, ["python3", "custom.py", "/adapters/vcs_adapter.py"])):
            tools["coverage"].update(enabled=enabled, command=command)
            self.assertEqual(self.packet("3.2")[0], original)
