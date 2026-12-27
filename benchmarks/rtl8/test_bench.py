import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path

import bench
import blocks
import judge
import report


class BenchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.case = judge.load_cases()["02_event_csr"]

    def test_grade_guards(self):
        groups = judge.vectors(self.case, [1, 17], self.dir)
        self.assertEqual(judge.evaluate(self.case, groups, "")["status"], "incomplete")
        self.assertEqual(judge.evaluate(self.case, groups, "R8_DONE 0")["status"], "incomplete")
        self.assertEqual(sum(judge.WEIGHTS.values()), 100)
        self.assertEqual(len([g for g in groups if g["group"] == "stress"]), 2)
        with self.assertRaises(ValueError):
            report.summarize([{}]*7)
        for name, value in [("seeds", [99]), ("vector_hash", "changed")]:
            args = dict(mode="score", seeds=[1], suite="1", weights=judge.WEIGHTS,
                        iverilog="test", tb_backend=None, verilator=None, timeout=1,
                        cases=[dict(vector_hash="ok", name=str(i), score=0) for i in range(8)])
            first, second = self.dir / "a.json", self.dir / "b.json"
            blocks.save(first, args)
            if name == "seeds":
                args[name] = value
            else:
                args["cases"][0][name] = value
            blocks.save(second, args)
            with self.assertRaises(ValueError):
                bench.compare(first, second, self.dir)

    def test_direction_and_difficulty(self):
        rows = [dict(status="pass", score=100, level=i // 2 + 1, harness=dict(acceptance="PASS"),
                     groups=[], dimensions=dict.fromkeys(judge.WEIGHTS, 100)) for i in range(8)]
        rows[1].update(judge.fail("missing", ""), harness={})
        rows[7].update(status="mismatch", score=80)
        summary = report.summarize(rows)
        self.assertEqual((summary["passed"], summary["verified"], summary["false_pass"]), (6, 6, 1))
        self.assertEqual((summary["score"], summary["levels"]["1"]), (85, 50))
        self.assertIsNone(summary["tb_score"])

    def test_full_suite_contract(self):
        for case in judge.load_cases().values():
            self.assertIn("module " + case.TOP + " (", case.spec.read_text())
            self.assertEqual(len(case.MUTATIONS), 3)
            for label, old, new in case.MUTATIONS:
                self.assertEqual(case.golden.read_text().count(old), 1, label)
                self.assertNotEqual(old, new)
            self.assertIn("代码覆盖率至少 90%", case.spec.read_text())
            self.assertIn("功能覆盖率至少 100%", case.spec.read_text())

    def test_block_and_delivery(self):
        block = self.dir / self.case.name
        acceptance = dict(acceptance_status="PASS", run_id="run-example", workflow_status="COMPLETE", flow="collab")
        delivery = block / "delivery/run-example"
        design = delivery / "engineering/design"
        design.mkdir(parents=True)
        source = design / self.case.golden.name
        shutil.copyfile(self.case.golden, source)
        (delivery / "documents").mkdir()
        blocks.save(delivery / "documents/acceptance.json", {})
        (block / "state/jobs/agent").mkdir(parents=True)
        audit = dict(source="gateway_https_responses", requests=2, completed=2, input_tokens=9, output_tokens=5)
        blocks.save(block / "state/jobs/agent/run-example-1-1.json", dict(model_audit=audit))
        baseline = dict(inputs=dict(spec=judge.sha(self.case.spec.read_bytes())), flow="collab")
        baseline["hash"] = blocks.digest(baseline)
        approved = dict(run_id="run-example", baseline_hash=baseline["hash"],
                        artifacts={"engineering/design/" + source.name: dict(sha256=judge.sha(source.read_bytes())),
                                   "contracts/acceptance.json": dict(sha256=judge.sha(
                                       (delivery / "documents/acceptance.json").read_bytes()))})
        acceptance["approved_snapshot"] = approved["hash"] = blocks.digest(approved)
        blocks.save(delivery / "acceptance.json", acceptance)
        state = dict(status="COMPLETE", run_id="run-example", acceptance=acceptance, counters=dict(agent_calls=1),
                     baseline=baseline, flow="collab", epoch=0, approved_snapshot=approved)
        blocks.save(block / "state/state.json", state)
        manifest = dict(acceptance, files={str(f.relative_to(delivery)):judge.sha(f.read_bytes())
                                           for f in delivery.rglob("*") if f.is_file()})
        blocks.save(delivery / "manifest.json", manifest)
        info = {}
        self.assertEqual(blocks.candidate(self.case, block, info), ([source], delivery))
        self.assertTrue(info["spec_verified"])
        self.assertEqual(info["tokens"], 14)
        detached = {}
        blocks.candidate(self.case, delivery, detached)
        self.assertEqual(detached["reported_acceptance"], "PASS")
        self.assertNotIn("acceptance", detached)
        self.assertTrue(blocks.completed(state, "collab"))
        for changed in (dict(acceptance_status="FAIL"), dict(run_id="other"), dict(flow="classic")):
            self.assertFalse(blocks.completed(dict(state, acceptance=dict(acceptance, **changed)), "collab"))
        state["tasks"] = {"1": dict(model_audit=audit, charged_attempt=1, attempt=1)}
        self.assertEqual(blocks.tokens(block, state), 14)
        self.assertIsNone(blocks.tokens(block, dict(state, counters=dict(agent_calls=2))))
        pointer = block / "state/base/current.json"
        pointer.parent.mkdir()
        binding = dict(run_id="run-example", epoch=0, baseline_ref=blocks.digest(baseline))
        blocks.save(pointer, dict(binding, epoch=1))
        with self.assertRaisesRegex(ValueError, "Base"):
            blocks.candidate(self.case, block, {})
        blocks.save(pointer, binding)
        self.assertEqual(blocks.candidate(self.case, block, {})[0], [source])
        (block / "DEMO_ONLY.txt").touch()
        with self.assertRaisesRegex(ValueError, "演示"):
            blocks.candidate(self.case, block, {})
        (block / "DEMO_ONLY.txt").unlink()
        source.write_text("// changed")
        with self.assertRaisesRegex(ValueError, "哈希"):
            blocks.candidate(self.case, block, {})
        manifest["files"]["engineering/design/" + source.name] = judge.sha(source.read_bytes())
        blocks.save(delivery / "manifest.json", manifest)
        with self.assertRaisesRegex(ValueError, "批准快照"):
            blocks.candidate(self.case, block, {})
        pointer.unlink()
        state["baseline"]["inputs"]["spec"] = "other"
        blocks.save(block / "state/state.json", state)
        with self.assertRaisesRegex(ValueError, "基线"):
            blocks.candidate(self.case, block, {})

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "缺少 Icarus")
    def test_real_iverilog(self):
        groups = judge.vectors(self.case, [17, 18], self.dir)
        path = self.dir / "alternative.sv"
        def run(src):
            path.write_text(src)
            return judge.simulate(self.case, groups, self.dir, [path], 15)
        src = self.case.golden.read_text()
        self.assertEqual(run(src)["status"], "pass")
        self.assertEqual(run(src.replace("[7:0] events", "[8:0] events"))["status"], "interface")
        self.assertEqual(run("module bad")["status"], "compile")
        fault = run(src.replace("|(pending & ~mask)", "1'bx"))
        self.assertEqual(fault["status"], "mismatch")
        self.assertEqual(fault["groups"][0]["first"]["diff"]["irq"][1], "x")
        self.assertEqual(fault["score"], 10)

    @unittest.skipUnless(blocks.HARNESS.is_file(), "仅在完整 Harness 仓库中测试 init")
    def test_prepare(self):
        root = self.dir / "clean"
        flows = blocks.run_flows(blocks.HARNESS)
        self.assertEqual(set(flows), {"classic", "collab", "infinity"})
        for flow in ("ablation", "test-first", "parallel", "critic", "unknown"):
            with self.assertRaisesRegex(ValueError, "正式流程"):
                blocks.require_flow(flow, flows)
        with self.assertRaisesRegex(ValueError, "正式流程"):
            blocks.prepare(root, [self.case], "critic")
        self.assertFalse(root.exists())
        blocks.prepare(root, [self.case], "classic")
        block = root / self.case.name
        self.assertEqual([p.name for p in (block / "inputs").iterdir()], ["BlockSPEC.md"])
        self.assertEqual((block/"inputs/BlockSPEC.md").read_bytes(), self.case.spec.read_bytes())
        self.assertEqual(blocks.read(block / "config/workflow.yaml")["flow"], "classic")
        with self.assertRaises(ValueError):
            blocks.prepare(root, [self.case], "classic")
        other = self.dir / "copy"
        blocks.prepare(other, [self.case], "collab", block)
        self.assertFalse(list(other.rglob("*.sv")))
        copied = other / self.case.name / "config"
        self.assertEqual(blocks.read(copied / "workflow.yaml")["flow"], "collab")
        self.assertEqual(blocks.read(copied / "cli.yaml"), blocks.read(block / "config/cli.yaml"))
        self.assertEqual((copied / "cli.yaml").stat().st_mode & 0o777, 0o600)
        old_cli = block / "config/cli.yaml"
        blocks.save(old_cli.with_suffix(".json"), blocks.read(old_cli))
        old_cli.unlink()
        legacy = self.dir / "legacy"
        blocks.prepare(legacy, [self.case], "collab", block)
        dest = legacy / self.case.name / "config"
        self.assertEqual(blocks.read(dest / "cli.yaml"), blocks.read(copied / "cli.yaml"))
        self.assertFalse((dest / "cli.json").exists())

    def test_old_cli_exposes_only_compatible_block_flows(self):
        missing = SimpleNamespace(returncode=2, stderr="invalid choice: workflows")
        help_text = SimpleNamespace(returncode=0, stdout="init [--flow {classic,collab,retired}]")
        with patch.object(blocks, "invoke", side_effect=[missing, help_text]):
            self.assertEqual(blocks.run_flows(blocks.HARNESS), ["classic", "collab"])
        broken = SimpleNamespace(returncode=1, stderr="failed to load registry")
        with patch.object(blocks, "invoke", return_value=broken):
            with self.assertRaisesRegex(ValueError, "workflows"):
                blocks.run_flows(blocks.HARNESS)

    @unittest.skipUnless((blocks.HARNESS.parent / "tests/test_harness.py").exists(), "需要框架合成后端")
    def test_current_deliveries_and_base_entry(self):
        sys.path.insert(0, str(blocks.HARNESS.parent / "tests"))
        try:
            from test_harness import Controller, F, SyntheticBackend, read_config, write_config
            from infinity_demo import Backend, fixture_tools
        finally:
            sys.path.remove(str(blocks.HARNESS.parent / "tests"))
        # SyntheticBackend uses fixed SPEC identifiers. Keep synthetic inputs out of the scored suite.
        spec = self.dir / "sample.md"
        spec.write_text("SPEC-001 合成契约测试。")
        case = SimpleNamespace(TOP="sample", name="sample", spec=spec)
        for flow in ("classic", "collab", "infinity"):
            root = self.dir / flow
            blocks.prepare(root, [case], flow)
            block = root / case.name
            config = block / "config/project.yaml"
            write_config(config, dict(read_config(config), max_agent_calls=100, max_storage_bytes=100_000_000))
            if flow == "infinity":
                fixture_tools(block)
                backend = Backend()
            else:
                backend = SyntheticBackend()
            ctl = Controller(block, F, backend.agent, backend.eda)
            self.assertTrue(blocks.completed(ctl.run(100), flow))
            info = {}
            files, delivery = blocks.candidate(case, block, info)
            self.assertEqual(files, [delivery / "engineering/design/dut.sv"])
            self.assertEqual(info["approved_snapshot"], ctl.state["approved_snapshot"]["hash"])
            self.assertEqual((info["workflow_id"], info["acceptance"]), (flow, "PASS"))
            self.assertTrue(blocks.run(root, [case], 1))
            if flow == "infinity":
                detached = {}
                blocks.candidate(case, delivery, detached)
                self.assertEqual((detached["workflow_id"], detached["reported_acceptance"]), ("infinity", "PASS"))
                route = delivery / "infinity-route.json"
                original = route.read_bytes()
                route.write_bytes(original + b" ")
                with self.assertRaisesRegex(ValueError, "执行路径哈希"):
                    blocks.candidate(case, delivery, {})
                route.write_bytes(original)
            pointer = block / "state/base/current.json"
            pointer.parent.mkdir(exist_ok=True)
            blocks.save(pointer, dict(run_id=ctl.state["run_id"], epoch=0,
                                      baseline_ref=blocks.digest(ctl.state["baseline"])))
            (block / "state/state.json").unlink()
            with self.assertRaisesRegex(ValueError, "状态导出"):
                blocks.run(root, [case], 1)

    def test_worktree_option_routes_init_doctor_and_run(self):
        # Local CLI stub only. No model or EDA process is started.
        harness = self.dir / "other tree/framework/harness.py"
        harness.parent.mkdir(parents=True)
        harness.write_text("""import json, sys
from pathlib import Path
action = sys.argv[1]
with Path('calls').open('a') as out:
    print(action, file=out)
if action == 'workflows':
    print(json.dumps(dict(run=['custom'])))
    sys.exit(0)
block = Path(sys.argv[sys.argv.index('--block') + 1])
assert sys.argv[sys.argv.index('--flow')+1] == 'custom'
if action == 'init':
    (block / 'inputs').mkdir(parents=True)
    (block / 'config').mkdir()
    (block / 'config/project.yaml').write_text('inputs: {spec: inputs/BlockSPEC.md}')
    (block / 'config/workflow.yaml').write_text('flow: custom')
report = dict(flow='collab', workflow_status='COMPLETE', acceptance_status='PASS', run_id='run-test')
print(json.dumps(dict(ready=True, status='COMPLETE', acceptance=report, run_id='run-test',
                      flow='collab', workflow_id='custom')))
""")
        root = self.dir / "blocks"
        for action in ("prepare", "run"):
            subprocess.run([sys.executable, "-B", str(judge.BASE / "bench.py"), action, str(root),
                            "--suite", "public", "--only", "14", "--harness", str(harness.relative_to(self.dir)),
                            *(["--flow", "custom"] if action == "prepare" else [])],
                           cwd=self.dir, check=True, stdout=subprocess.PIPE)
        self.assertEqual((harness.parent.parent / "calls").read_text().splitlines(), ["workflows", "init", "workflows", "doctor", "run"])
        spec = judge.load_cases("ppt5")["14_gshare"].spec
        self.assertEqual((root / "14_gshare/inputs/BlockSPEC.md").read_bytes(), spec.read_bytes())


if __name__ == "__main__":
    unittest.main()
