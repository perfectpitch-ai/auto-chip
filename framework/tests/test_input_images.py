"""合成附图测试。只使用临时 Block，文件内容用于检查格式签名和快照。"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from capabilities import artifacts as a
from engine.controller import Controller
from harness import doctor

PNG = b"\x89PNG\r\n\x1a\nsynthetic-png"
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00synthetic-jpeg\xff\xd9"


class InputImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / "block"
        self.ctl = Controller(self.block, FRAMEWORK)
        self.ctl.initialize("image-test")
        self.project = self.block / "config/project.yaml"
        self.cfg = a.read_config(self.project)
        self.cfg.pop("input_images", None)
        self.assets = self.block / "inputs/assets"
        self.assets.mkdir(exist_ok=True)
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 合成测试。\n")
        (self.assets / "spec-01.png").write_bytes(PNG)

    def capture(self, images=None):
        cfg = dict(self.cfg)
        if images is not None:
            cfg["input_images"] = images
        a.write_config(self.project, cfg)
        return a.snapshot(self.block, a.configs(self.block))

    def test_no_images_preserves_old_hash_and_ignores_unlisted_files(self):
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 ![link](assets/spec-01.png)\n")
        base = self.capture()
        old = {name: base[name] for name in ("inputs", "input_scope", "configs")}
        self.assertEqual(base["hash"], a.digest(old))
        inputs = a.allowed_sources({"baseline": old}, {"sources": ["input:spec"]})
        self.assertEqual(inputs, {"sources/BlockSPEC.md": base["inputs"]["spec"]})
        (self.assets / "spec-01.png").write_bytes(b"ignored")
        self.assertEqual(self.capture()["hash"], base["hash"])

    def test_duplicate_declaration_fails_doctor_and_snapshot(self):
        with self.assertRaises(a.HarnessError):
            self.capture({"spec": ["spec-01.png", "spec-01.png"]})
        with patch("capabilities.agents.agent_runner.preflight", return_value=[]), patch("capabilities.eda.eda_runner.preflight", return_value=[]):
            result = doctor(self.block)
        self.assertFalse(result["ready"])
        self.assertTrue(any("spec-01.png" in text for text in result["problems"]))

    def test_replacing_an_image_changes_baseline_but_preserves_original_object(self):
        images = {"spec": ["spec-01.png", "spec-02.jpg"]}
        (self.assets / "spec-02.jpg").write_bytes(JPG)
        original = self.capture(images)
        hashes = original["input_images"]["spec"]
        self.assertEqual(hashes, {"spec-01.png": a.digest(PNG), "spec-02.jpg": a.digest(JPG)})
        self.ctl.start()
        (self.assets / "spec-01.png").write_bytes(PNG + b"-revision")
        updated = self.capture(images)
        self.assertNotEqual(updated["hash"], original["hash"])
        self.assertEqual(updated["inputs"], original["inputs"])
        self.assertEqual(a.Store(self.block).get(hashes["spec-01.png"]), PNG)
        with self.assertRaises(a.NeedsHuman):
            self.ctl.check_versions()

    def test_only_roles_authorized_for_a_source_receive_its_images(self):
        images = {"spec": ["spec-01.png"]}
        for source in ("design_constraints", "verification_constraints"):
            path = "inputs/" + a.INPUTS[source]
            self.cfg["inputs"][source] = path
            (self.block / path).write_text("SYN-001 synthetic test")
            images[source] = [source + "-01.jpg"]
            (self.assets / images[source][0]).write_bytes(JPG.replace(b"synthetic", source.encode()))
        self.capture(images)
        self.ctl.start(flow="classic")
        self.ctl.artifact("docs/详细设计方案.md", "approved design plan")
        self.ctl.artifact("docs/验证方案.md", "approved verification plan")
        state = self.ctl.state
        for task_id, keys in (("1", images), ("2.1", ("spec", "design_constraints")),
                              ("2.2", images), ("3.1", ()), ("3.2", ())):
            with self.subTest(task=task_id):
                task = state["tasks"][task_id]
                task["basis_hash"] = a.task_basis(state, task)
                base, _ = a.prepare(self.block, FRAMEWORK, state, task)
                root = base / "input"
                expected = {"sources/assets/" + images[key][0] for key in keys}
                files = a.allowed_sources(state, task)
                self.assertEqual({p for p in files if p.startswith("sources/assets/")}, expected)
                self.assertEqual(a.read_json(root / "task.json")["input_files"], files)
                self.assertEqual({str(p.relative_to(root)) for p in (root / "sources/assets").glob("*")}, expected)
                for name in expected:
                    self.assertEqual(a.digest((root / name).read_bytes()), files[name])

    def test_unknown_or_disabled_source_and_invalid_file_names_are_rejected(self):
        for name in ("other-01.png", "design_constraints-01.jpg", "spec-01.gif"):
            (self.assets / name).write_bytes(JPG if name.endswith(".jpg") else PNG)
        (self.block / "inputs/spec-outside.png").write_bytes(PNG)
        for key, name in (("other", "other-01.png"), ("design_constraints", "design_constraints-01.jpg"),
                          ("spec", "other-01.png"), ("spec", "spec-01.gif"), ("spec", "../spec-outside.png"),
                          ("spec", str(self.assets / "spec-01.png")), ("spec", "spec-missing.png")):
            with self.subTest(source=key, name=name), self.assertRaises((a.HarnessError, OSError)):
                self.capture({key: [name]})

    def test_header_must_match_extension_and_links_are_rejected(self):
        for name, raw in (("spec-01.png", JPG), ("spec-02.jpg", PNG), ("spec-03.png", b"")):
            (self.assets / name).write_bytes(raw)
            with self.subTest(name=name), self.assertRaises(a.HarnessError):
                self.capture({"spec": [name]})
        outside = self.block / "outside.png"
        outside.write_bytes(PNG)
        (self.assets / "spec-link.png").symlink_to(outside)
        os.link(outside, self.assets / "spec-hardlink.png")
        for name in ("spec-link.png", "spec-hardlink.png"):
            with self.subTest(name=name), self.assertRaises(a.HarnessError):
                self.capture({"spec": [name]})
