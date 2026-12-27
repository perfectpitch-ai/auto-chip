"""Offline adapter tests. Temporary binaries emulate process and report formats only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from adapters import vcs_adapter
from capabilities.eda.eda_runner import collect_tool

ADAPTER = FRAMEWORK / "adapters/vcs_adapter.py"
SUMMARY = """Total Coverage Summary
SCORE  LINE   COND   TOGGLE BRANCH GROUP
99.11  96.43  --     100.00 100.00 100.00
"""
FIXTURE = r'''
import os, shutil, sys
from pathlib import Path
tool = Path(sys.argv[0]).name
case = os.environ["FIXTURE"]
print("offline fixture", tool)
if tool == "vcs":
    if case != "no-binary":
        shutil.copy(sys.argv[0], "simv")
    if "-cm" in sys.argv:
        Path("simv.vdb").mkdir()
        Path("simv.vdb/db").write_text("compile")
elif tool == "simv":
    mode = next(a.split("=")[1] for a in sys.argv if a.startswith("+HARNESS_MODE="))
    if mode in ("positive", "simulate"):
        print("HARNESS_CHECK CHK-1", "FAIL" if case == "failed-check" else "PASS")
        if mode == "simulate" and case != "no-data":
            Path("simv.vdb/db").write_text("coverage")
    else:
        name = next(a.split("=")[1] for a in sys.argv if a.startswith("+HARNESS_SELFTEST="))
        if case != "no-injection":
            print("HARNESS_INJECT", name)
        print("HARNESS_DETECTED", "WRONG" if case == "wrong-checker" else "CHK-1")
    if case != "truncated":
        print("HARNESS_DONE", mode)
elif tool == "urg":
    Path("urgReport").mkdir()
    Path("urgReport/dashboard.txt").write_text(os.environ["DASHBOARD"])
if case == tool + "-failure":
    sys.exit(17)
'''


class VcsAdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("vcs", "urg"):
            executable = self.bin / name
            executable.write_text("#!" + sys.executable + "\n" + FIXTURE)
            executable.chmod(0o700)
        self.engineering = self.source / "engineering"
        paths = ["design/dut.sv", "verification/tb.sv"]
        for name in paths:
            path = self.engineering / name
            path.parent.mkdir(parents=True)
            path.write_text("module " + path.stem + "; endmodule\n")
        self.manifest = self.engineering / "verification/vcs.json"
        self.config = dict(top="tb", sources=paths, dut_modules=["dut"])
        self.manifest.write_text(json.dumps(self.config))
        self.matrix = dict(required_checks=["CHK-1"], required_selftests=[
            dict(id="test-" + mode, mode=mode, expected_checker="CHK-1") for mode in vcs_adapter.MODES],
            coverage_targets=[dict(id="cov-" + kind, config="default", kind=kind, threshold=90)
                              for kind in ("code", "functional")])
        self.fingerprint = "a" * 64
        self.sim = self.root / "unavailable"

    def invoke(self, tool, case="", status="PASS"):
        work = Path(tempfile.mkdtemp(dir=self.root))
        job = dict(tool=tool, acceptance=self.matrix, source_fingerprint=self.fingerprint, timeout_seconds=30)
        (work / "job.json").write_text(json.dumps(job))
        env = dict(HOME=str(self.root), PATH=str(self.bin), FIXTURE=case, DASHBOARD=SUMMARY,
                   HARNESS_SOURCE=str(self.source), HARNESS_SIMULATE_WORK=str(self.sim),
                   HARNESS_JOB=str(work / "job.json"), HARNESS_RESULT=str(work / "result.json"))
        with (work / "tool.stdout.log").open("wb") as out, (work / "tool.stderr.log").open("wb") as err:
            result = subprocess.run([sys.executable, "-B", str(ADAPTER), "--tool", tool], cwd=work,
                                    env=env, stdout=out, stderr=err, timeout=40)
        self.assertEqual(result.returncode, 0 if status == "PASS" else 1, (work / "tool.stderr.log").read_text())
        report, evidence = collect_tool(work, FRAMEWORK, 1_000_000)
        self.assertEqual(report["status"], status, report)
        self.assertIn("vcs/commands.json", evidence)
        if tool == "simulate":
            self.sim = work
        return report, evidence

    def test_four_steps_and_real_urg_column_layout(self):
        self.invoke("build")
        result, _ = self.invoke("verification_selftest")
        self.assertEqual([t["detected"] for t in result["selftests"]], [False, True, True])
        result, logs = self.invoke("simulate")
        self.assertEqual(result["checks"][0]["id"], "CHK-1")
        self.assertEqual(logs["vcs/coverage.hier"], b"-module tb\n+module dut\n")
        self.assertIn("vcs/completed.json", logs)
        result, logs = self.invoke("coverage")
        self.assertEqual({c["kind"]: c["value"] for c in result["coverage"]}, {"code": 96.43, "functional": 100})
        self.assertEqual(logs["vcs/urgReport/dashboard.txt"], SUMMARY.encode())

    def test_infinity_reopens_the_adapter_receipts_even_without_a_seed_matrix(self):
        from capabilities import artifacts as a
        from capabilities.eda import execution_matrix
        slot = dict(enabled=True, command=["python3", "/adapters/vcs_adapter.py"], timeout_seconds=30)
        tools, artifacts = {}, {}
        state = dict(workflow_id="infinity", artifacts=artifacts, baseline=dict(configs=dict(tools=dict(tools=tools))))
        store = a.Store(self.root)
        for tool in ("build", "verification_selftest", "simulate", "coverage"):
            task = "3.3" if tool in execution_matrix.INTEGRATION else "3.4"
            result, files = self.invoke(tool)
            tools[tool] = slot
            prefix = f"evidence/raw/{task}-a1/{tool}/"
            job = dict(tool=tool, command=slot["command"], acceptance=self.matrix,
                       source_fingerprint=self.fingerprint, timeout_seconds=slot["timeout_seconds"])
            files["job.json"] = a.canonical(job)
            files["result.json"] = a.canonical(result)
            for key, content in files.items():
                artifacts[prefix + key] = dict(task_id=task, attempt=1, sha256=store.put(content))
            entry = dict(tool=tool, evidence_prefix=prefix, result=result)
            execution_matrix.check_binding(task, entry, None, self.matrix, self.fingerprint, state, store)
        artifacts[prefix + "vcs/urgReport/dashboard.txt"]["sha256"] = store.put(SUMMARY.replace("96.43", "100.0"))
        with self.assertRaisesRegex(a.HarnessError, "URG"):
            execution_matrix.check_binding(task, entry, None, self.matrix, self.fingerprint, state, store)

    def test_flat_design_set_includes_children_in_build_coverage_and_binding(self):
        self.config["sources"][0] = "design/*.sv"
        self.manifest.write_text(json.dumps(self.config))
        design = self.engineering / "design"
        child = design / "accum.sv"
        child.write_text("`default_nettype none\nmodule accum; endmodule\n`default_nettype wire\n")
        (design / "notes.md").write_text("Not HDL")
        (design / "metadata.json").write_text("{}")
        config, staged, _ = vcs_adapter.project(self.source.resolve(), None)
        self.assertEqual(config["sources"], ["design/accum.sv", "design/dut.sv", "verification/tb.sv"])
        self.assertEqual(staged, ["src_0000.sv", "src_0001.sv", "src_0002.sv"])
        self.assertEqual(config["dut_modules"], ["dut", "accum"])
        _, logs = self.invoke("simulate")
        self.assertEqual(logs["vcs/coverage.hier"], b"-module tb\n+module dut\n+module accum\n")
        self.invoke("coverage")
        child.write_text("module accum; endmodule\n")
        self.invoke("coverage", status="INFRA_ERROR")
        child.write_text('module accum; initial $system("blocked"); endmodule')
        with self.assertRaisesRegex(ValueError, "unsupported HDL"):
            vcs_adapter.project(self.source.resolve(), None)

    def test_design_set_is_a_single_restricted_token(self):
        token, tb = "design/*.sv", "verification/tb.sv"
        manifest = dict(self.config, sources=[token, tb])
        for edit in (dict(dut_modules=[]), dict(dut_modules=["missing"]),
                     dict(sources=[token, token, tb]), dict(sources=[token, "design/dut.sv", tb]),
                     dict(sources=["design/**/*.sv", tb]), dict(sources=[token, "verification/*.sv"])):
            self.manifest.write_text(json.dumps(dict(manifest, **edit)))
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                vcs_adapter.project(self.source.resolve(), None)
        self.manifest.write_text(json.dumps(manifest))
        design = self.engineering / "design"
        for name in ("bad-name.sv", "other.v", "tb.sv", "extra.svh", "sub/child.sv"):
            path = design / name
            path.parent.mkdir(exist_ok=True)
            path.write_text("module child; endmodule")
            with self.subTest(name=name), self.assertRaises(ValueError):
                vcs_adapter.project(self.source.resolve(), None)
            path.unlink()
            if path.parent != design:
                path.parent.rmdir()
        (design / "child.sv").symlink_to(design / "dut.sv")
        with self.assertRaises(ValueError):
            vcs_adapter.project(self.source.resolve(), None)
        (design / "child.sv").unlink()
        (design / "dut.sv").unlink()
        with self.assertRaises(ValueError):
            vcs_adapter.project(self.source.resolve(), None)

    def test_nonzero_tool_exit_even_with_success_markers_or_report(self):
        self.invoke("simulate")
        for tool, case in (("build", "vcs-failure"), ("coverage", "urg-failure"), ("simulate", "simv-failure")):
            with self.subTest(tool=tool):
                _, logs = self.invoke(tool, case, "FAIL")
                self.assertEqual(json.loads(logs["vcs/commands.json"])[-1]["exit_code"], 17)

    def test_below_threshold_preserves_measured_value(self):
        self.matrix["coverage_targets"][0]["threshold"] = 100
        self.invoke("simulate")
        result, _ = self.invoke("coverage", status="FAIL")
        self.assertEqual(result["coverage"][0]["value"], 96.43)

    def test_missing_or_conflicting_evidence_stops_execution(self):
        self.invoke("build", "no-binary", "INFRA_ERROR")
        self.invoke("simulate", "no-data", "INFRA_ERROR")
        for case in ("truncated", "failed-check"):
            self.invoke("simulate", case, "FAIL")
        for case in ("wrong-checker", "no-injection"):
            result, _ = self.invoke("verification_selftest", case, "FAIL")
            self.assertEqual(result["selftests"][-1]["status"], "FAIL")
        self.matrix["required_checks"].append("CHK-2")
        self.invoke("simulate", status="FAIL")

    def test_coverage_cannot_use_stale_or_modified_simulation(self):
        self.invoke("coverage", status="INFRA_ERROR")
        self.invoke("simulate")
        self.fingerprint = "b" * 64
        self.invoke("coverage", status="INFRA_ERROR")
        self.fingerprint = "a" * 64
        self.matrix["coverage_targets"][0]["threshold"] = 91
        self.invoke("coverage", status="INFRA_ERROR")
        self.matrix["coverage_targets"][0]["threshold"] = 90
        for name in ("vcs/simv.vdb/db", "vcs/commands.json", "vcs/completed.json", "vcs/simulate.log",
                     "vcs/coverage.hier", "vcs/build.log", "result.json"):
            with self.subTest(name=name):
                path = self.sim / name
                raw = path.read_bytes()
                path.write_text("{}")
                _, logs = self.invoke("coverage", status="INFRA_ERROR")
                self.assertEqual(json.loads(logs["vcs/commands.json"]), [])
                path.write_bytes(raw)

    def test_unsupported_urg_reports_never_imply_zero_or_pass(self):
        path = self.root / "dashboard.txt"
        for body in (SUMMARY.replace("GROUP", "OTHER"), SUMMARY.replace("96.43", "--"),
                     SUMMARY.replace("96.43", "101"), SUMMARY + SUMMARY, "SCORE LINE GROUP\n100 100 100"):
            path.write_text(body)
            with self.assertRaises(ValueError):
                vcs_adapter.dashboard(path)

    def test_project_cannot_supply_commands_or_unrestricted_paths(self):
        for edit in (dict(top="tb; echo"), dict(flags=["-f", "Makefile"]), dict(seed="1 +opt"),
                     dict(dut_modules=["bad\n-module tb"]), dict(sources=["design/../dut.sv"]),
                     dict(sources=["design/Makefile", "verification/tb.sv"])):
            self.manifest.write_text(json.dumps({**self.config, **edit}))
            with self.assertRaises(ValueError):
                vcs_adapter.project(self.source.resolve(), None)
        self.manifest.write_text(json.dumps(self.config))
        dut = self.engineering / "design/dut.sv"
        for text in ('module dut; initial $system("blocked"); endmodule', 'import "DPI-C" function int foo();'):
            dut.write_text(text)
            with self.assertRaises(ValueError):
                vcs_adapter.project(self.source.resolve(), None)
        dut.rename(self.root / "outside.sv")
        dut.symlink_to(self.root / "outside.sv")
        _, logs = self.invoke("build", status="INFRA_ERROR")
        self.assertEqual(json.loads(logs["vcs/commands.json"]), [])
