"""运行 python3 -B -m unittest test_tb_replay，集成样例需要 iverilog 和 vvp。"""

import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tb_replay import _parse, replay


class ReplayTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.case = SimpleNamespace(
            __file__=str(self.root / "case.py"), TOP="sample",
            MUTATIONS=[(str(n), "3'd0", f"3'd{n}") for n in (1, 2, 4)])
        (self.root / "sample.sv").write_text("module sample(output wire [2:0] v); assign v = 3'd0; endmodule")
        self.delivery = self.root / "delivery"
        self.verify = self.delivery / "engineering/verification"
        self.verify.mkdir(parents=True)
        self.manifest = self.verify / "vcs.json"
        self.manifest.write_text(json.dumps(dict(top="tb", seed=7, dut_modules=["sample"],
                                                sources=["design/*.sv", "verification/tb.sv"])))
        (self.delivery / "documents").mkdir()
        (self.delivery / "documents/acceptance.json").write_text('{"required_checks":["A","B"]}')
        self.tb = self.verify / "tb.sv"
        self.tb.write_text("""module tb;
 wire [2:0] v; sample dut(.v(v));
 initial begin
   #1;
   if (!$test$plusargs("HARNESS_MODE=simulate") || !$test$plusargs("HARNESS_CONFIG=default")
       || !$test$plusargs("HARNESS_SEED=7") || !$test$plusargs("ntb_random_seed=7")) $fatal;
   if(v[0]) $display("HARNESS_CHECK A FAIL"); else $display("HARNESS_CHECK A PASS");
   if(v[1]) $display("HARNESS_CHECK B FAIL"); else $display("HARNESS_CHECK B PASS");
   $display("HARNESS_SCENARIO SC-001 A 1");
   $display("HARNESS_DONE simulate");
 end
endmodule""")

    def grade(self):
        return replay(self.case, self.delivery, "iverilog", 10)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "缺少 Icarus")
    def test_icarus(self):
        result = self.grade()
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["score"], 66.67)
        self.assertEqual([m["failed_checks"] for m in result["mutations"]], [["A"], ["B"], []])
        original = self.tb.read_text()
        self.tb.write_text(original.replace("if(v[0])", "if(!v[0])"))
        self.assertEqual(self.grade()["status"], "baseline_failed")
        self.tb.write_text(original.replace('$display("HARNESS_DONE', 'if (!v[0]) $display("HARNESS_DONE'))
        partial = self.grade()
        self.assertEqual((partial["status"], partial["score"], partial["killed"]), ("incomplete", None, 1))

    def test_evidence(self):
        events = ["HARNESS_CHECK A FAIL", "HARNESS_CHECK B PASS", "HARNESS_DONE simulate"]
        for bad in (events[:-1], events[1:], events + events, [events[0]] + events,
                    ["HARNESS_CHECK OTHER FAIL"] + events, ["FATAL: exit"] + events):
            with self.assertRaises(ValueError):
                _parse(bad, {"A", "B"}, 7, False)
        with self.assertRaises(ValueError):
            _parse(events, {"A", "B"}, 7, True)
        matrix = ["HARNESS_RUN default 7", "HARNESS_STIMULUS 42"] + events
        self.assertEqual(_parse(matrix, {"A", "B"}, 7, True), ["A"])
        marker = "HARNESS_SCENARIO SC-001 A 1"
        self.assertEqual(_parse([marker, *matrix], {"A", "B"}, 7, True), ["A"])
        for bad in (marker, marker.replace("A 1", "B 2"), marker.replace("A 1", "C 1"),
                    marker.replace("A 1", "A 0"), "HARNESS_SCENARIO other A 1"):
            with self.assertRaises(ValueError):
                _parse([marker, bad, *matrix], {"A", "B"}, 7, True)

    @patch("tb_replay.subprocess.run", side_effect=FileNotFoundError("iverilog"))
    def test_missing_tool_or_unsafe_sources(self, run):
        result = self.grade()
        self.assertEqual((result["status"], result["score"]), ("incomplete", None))
        run.assert_called_once()
        run.reset_mock()
        self.tb.unlink()
        self.assertEqual(self.grade()["status"], "missing")
        self.tb.symlink_to(self.root / "sample.sv")
        self.assertEqual(self.grade()["status"], "incomplete")
        self.manifest.write_text(self.manifest.read_text().replace("tb.sv", "../../sample.sv"))
        self.assertEqual(self.grade()["status"], "incomplete")
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
