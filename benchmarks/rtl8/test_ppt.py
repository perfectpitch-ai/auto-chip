"""PPTBench extension contract, pinning and simulation regression tests."""
from pathlib import Path
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import bench
import blocks
import judge
import ppt_source
import report


class ExtensionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.cases = judge.load_cases("ppt5")

    def test_pack(self):
        self.assertEqual(list(judge.load_cases("public")), [*judge.load_cases(), *self.cases])
        self.assertEqual(len(self.cases), 5)
        self.assertEqual(bench.select(self.cases, "09,14")[1].name, "14_gshare")
        with self.assertRaises(ValueError):
            bench.select(judge.load_cases(), "09")
        entries = blocks.read(ppt_source.manifest("ppt5"))["problems"]
        self.assertEqual({case.SOURCE for case in self.cases.values()}, set(entries))
        self.assertEqual(sum(len(e["tests"]) for e in entries.values()), 5)
        for case in self.cases.values():
            entry = entries[case.SOURCE]
            self.assertEqual(sum(case.weights.values()), 100)
            self.assertIn(entry["golden"], entry["sha256"])
            for test in entry["tests"]:
                for name in test["files"]:
                    self.assertIn("tb/directed/" + name, entry["sha256"])
            for label, old, new in case.MUTATIONS:
                self.assertEqual(case.golden.read_text().count(old), 1, label)
                self.assertNotEqual(old, new)
            self.assertIn("代码覆盖率至少 90%", case.spec.read_text())
            self.assertIn("功能覆盖率至少 100%", case.spec.read_text())

    def test_local_pack_is_optional_and_never_changes_public_set(self):
        self.assertTrue(all(e["classification"] == "public" for e in
                            blocks.read(ppt_source.manifest("public"))["problems"].values()))
        with patch.object(judge, "BASE", self.work):
            for suite in ("ppt6", "all"):
                with self.assertRaisesRegex(ValueError, "授权题包"):
                    judge.load_cases(suite)
            self.assertEqual(len(judge.suite_names("public")), 13)
        if ppt_source.manifest("ppt6").exists():
            self.assertEqual(len(judge.load_cases("ppt6")), 6)
            self.assertEqual(len(judge.load_cases("all")), 14)

    def test_pin(self):
        case = self.cases["09_second"]
        f = self.work / "problems" / case.SOURCE / "spec/L2.md"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"version1")
        entry = dict(sha256={"spec/L2.md":judge.sha(f.read_bytes())})
        self.assertEqual(ppt_source.checked_files(self.work, case, entry)["spec/L2.md"], b"version1")
        f.write_bytes(b"version2")
        with self.assertRaisesRegex(ValueError, "固定版本"):
            ppt_source.checked_files(self.work, case, entry)

    def test_directed_requires_evidence(self):
        classify = ppt_source.classify
        self.assertEqual(classify({}, 0, "DIRECTED PASS\n"), "pass")
        self.assertEqual(classify({}, 0, "DIRECTED FAIL\nDIRECTED PASS"), "fail")
        for code, text in [(1, "DIRECTED PASS"), (0, "TIMEOUT\nDIRECTED PASS"),
                           (0, "FATAL: issue"), (0, "start\n")]:
            self.assertEqual(classify({}, code, text), "incomplete")
        test = blocks.read(ppt_source.manifest("ppt5"))["problems"][self.cases["14_gshare"].SOURCE]["tests"][0]
        for actual, samples, status in [(0,0,"incomplete"), (0,1,"pass"), (10,50,"fail")]:
            self.assertEqual(classify(test, 0, f"{actual} mismatches over {samples} vectors"), status)

    def test_combination_dimensions(self):
        rows = [dict(status="pass", score=100, level=c.LEVEL, harness={}, groups=[],
                     dimensions=dict.fromkeys(c.weights, 100)) for c in self.cases.values()]
        rows[0]["dimensions"]["reset"] = 0
        rows.insert(2, dict(status="pass", score=100, level=2, harness={}, groups=[],
                            dimensions=dict.fromkeys(judge.COMB_WEIGHTS, 100)))
        # Only five sequential problems, one reset failure.
        self.assertEqual(report.summarize(rows, 6)["dimensions"]["reset"], 80)
        self.assertEqual(report.summarize(rows, 6)["dimensions"]["timing"], 100)
        self.assertNotIn("reset", rows[2]["dimensions"])

    def test_comparison_rejects_other_suite_or_changed_replay(self):
        base = dict(mode="score", seeds=[1], suite="v", weights=judge.WEIGHTS,
                    iverilog="test", tb_backend=None, verilator=None, timeout=1,
                    selection="ppt6", replay_upstream=False)
        a, b = self.work / "a.json", self.work / "b.json"
        blocks.save(a, base)
        for changed in [dict(selection="all"), dict(replay_upstream=True)]:
            blocks.save(b, dict(base, **changed))
            with self.assertRaisesRegex(ValueError, "题集"):
                bench.compare(a, b, self.work)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "Icarus")
    def test_clockless_signed_ports(self):
        case = SimpleNamespace(name="comb", TOP="invert", combo=True, weights=judge.COMB_WEIGHTS,
                               SIGNED=["y"], INPUTS={"x": 4}, OUTPUTS={"y": 4})
        case.trace = lambda seed: ((k, (2,), None, (13,)) for k in case.weights if k != "interface")
        groups = judge.vectors(case, [1], self.work)
        changed = self.work / "invert.sv"
        rtl = "module invert(input [3:0] x, output signed [3:0] y); assign y = ~x; endmodule"
        changed.write_text(rtl)
        self.assertEqual(judge.simulate(case, groups, self.work, [changed], 10)["status"], "pass")
        changed.write_text(rtl.replace("signed ", ""))
        result = judge.simulate(case, groups, self.work, [changed], 10)
        self.assertEqual(result["status"], "interface")
        self.assertIn("signed", result["detail"])

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "Icarus")
    def test_gshare_only_compares_valid_predictions(self):
        case = self.cases["14_gshare"]
        groups = judge.vectors(case, [1], self.work)
        changed = self.work / case.golden.name
        for condition, verdict in [("predict_valid", "pass"), ("!predict_valid", "mismatch")]:
            changed.write_text(case.golden.read_text().replace("predict_valid ? history : {n{1'b0}}",
                                                               condition + " ? history : 7'bx"))
            self.assertEqual(judge.simulate(case, groups, self.work, [changed], 10)["status"], verdict)
