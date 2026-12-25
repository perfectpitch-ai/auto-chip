"""已发布 RTL 源文件的模块、端口和接线提取。"""
import hashlib
import unittest
from unittest.mock import patch

import rtl
import server
import test_server


class RTLTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(run_id="run-test", events=[dict(at="2026-01-01")], status="RUNNING",
                          tasks={"3.1": dict(attempt=2), "3.2": dict(attempt=1)}, artifacts={})
        self.files = {}
        self.reads = []

    def add(self, name, text, task="3.1", attempt=2):
        path = "engineering/" + ("design/" if task == "3.1" else "verification/") + name
        raw = text.encode() if isinstance(text, str) else text
        self.state["artifacts"][path] = dict(task_id=task, attempt=attempt, sha256=hashlib.sha256(raw).hexdigest())
        key = "runs/run-test/" + path
        self.files[key] = raw
        return key

    def read(self, path, limit):
        self.reads.append(path)
        if path not in self.files:
            raise OSError("private failure")
        return self.files[path][:limit]

    def scan(self):
        return rtl.collect(self.state, server.files_for(self.state), self.read)

    def test_real_file_layout_and_preview_ids(self):
        self.add("dut.sv", """`timescale 1ns/1ps
module top #(parameter int WIDTH=15) (
  input logic clk, rst_n,
  input logic [WIDTH-1:0] addr,
  output logic [7:0] result
);
  always_ff @(posedge clk or negedge rst_n) begin
    if (!rst_n) result <= 0;
    else result <= addr[7:0] | addr[8:1];
  end
  for (genvar i=0; i<4; ++i) begin : count
    logic flag;
    always_ff @(posedge clk) flag <= result[i];
  end
endmodule
""")
        data = self.scan()
        self.assertEqual(data["run_id"], "run-test")
        self.assertEqual(data["updated"], "2026-01-01")
        module, = data["modules"]
        self.assertEqual(data["warnings"], [])
        self.assertEqual(module["file_id"], server.files_for(self.state)[0]["id"])
        self.assertEqual([module["line"], module["end_line"]], [2, 15])
        self.assertEqual(module["instances"], [])
        self.assertEqual(module["ports"], [
            dict(name="clk", direction="input", line=3, width="", uses=[7, 13]),
            dict(name="rst_n", direction="input", line=3, width="", uses=[7, 8]),
            dict(name="addr", direction="input", line=4, width="[WIDTH-1:0]", uses=[9]),
            dict(name="result", direction="output", line=5, width="[7:0]", uses=[8, 9, 13])])

    def test_named_and_positional_across_definitions(self):
        self.add("src/top.sv", """module top(input wire [7:0] a, b, input d, output o);
    leaf #(.W(8), .USE(1)) left(.x({a[3:0],b[7:4]}),.d,.y(o)),
                          right(.x(b),.d(1'b0),.y());
    leaf third(a,,o);
    legacy fourth (d,a,o);
endmodule""")
        self.add("src/leaves.v", """module leaf #(parameter W=4, USE=0) (input [W-1:0] x,input d,output y);
endmodule
module legacy (clk, in_bus, dout);
output reg dout;
input [7:0] in_bus;
input clk;
endmodule""")
        data = self.scan()
        self.assertFalse(data["warnings"])
        top, leaf, old = data["modules"]
        self.assertEqual([p["name"] for p in old["ports"]], ["clk", "in_bus", "dout"])
        self.assertEqual(leaf["ports"][0]["width"], "[W-1:0]")
        self.assertEqual([p["width"] for p in top["ports"]], ["[7:0]", "[7:0]", "", ""])
        self.assertEqual(top["ports"][2]["uses"], [2, 5])
        self.assertEqual([i["name"] for i in top["instances"]], ["left", "right", "third", "fourth"])
        self.assertEqual([i["line"] for i in top["instances"]], [2, 3, 4, 5])
        self.assertEqual([[(c["port"], c["signal"]) for c in i["connections"]] for i in top["instances"]], [
            [("x", "{a[3:0],b[7:4]}"), ("d", "d"), ("y", "o")],
            [("x", "b"), ("d", "1'b0"), ("y", "")],
            [("x", "a"), ("d", ""), ("y", "o")],
            [("clk", "d"), ("in_bus", "a"), ("dout", "o")]])

    def test_noncode_and_scoped_declarations(self):
        self.add("unit.sv", """// module fake (a);
(* keep_hierarchy = "yes" *) module a(input bit s, output logic q);
  /* module hidden; endmodule
     dummy ignored(.a(s)); */
  initial $display("module hidden; endmodule s");
  function automatic logic fn(input logic y); return y; endfunction
  always @(*) q = fn(s);
  always_comb consume(s);
  if (1) begin : label
    real_leaf u (.s(q));
  end
endmodule
module real_leaf(input s); endmodule""")
        data = self.scan()
        self.assertFalse(data["warnings"])
        top, leaf = data["modules"]
        self.assertEqual(top["ports"][0]["uses"], [7, 8])
        self.assertEqual(top["ports"][1]["uses"], [7, 10])
        self.assertEqual(leaf["name"], "real_leaf")
        self.assertEqual([i["name"] for i in top["instances"]], ["u"])

    def test_no_include_or_execution(self):
        path = self.add("header.svh", """`include "not_a_design.sv"
`define EXPAND module hidden; endmodule
module root (input x);
  unknown u (x, 1'b0);
  unknown v (.*);
endmodule""")
        data = self.scan()
        self.assertEqual(self.reads, [path])
        root, = data["modules"]
        self.assertTrue(data["warnings"])
        one, two = root["instances"]
        self.assertEqual(one["connections"][0], dict(port="#1", signal="x"))
        self.assertEqual(two["connections"][0], dict(port="*", signal="*"))

    def test_packed_width_and_unpacked_bounds(self):
        self.add("array.sv", """module data_path(input logic [7:0] a [0:3], b, inout pin);
  always @(* ) run(b);
  (* keep = "1" *) wire unused = pin;
endmodule""")
        data = self.scan()
        self.assertEqual(data["warnings"], [])
        module, = data["modules"]
        self.assertEqual([p["width"] for p in module["ports"]], ["[7:0][0:3]", "[7:0]", ""])
        self.assertEqual(module["ports"][1]["uses"], [2])
        self.assertEqual(module["ports"][2]["direction"], "inout")

    def test_excludes_unpublished_and_changed_sources(self):
        self.add("tb.sv", "module test; endmodule", task="3.2", attempt=1)
        self.add("old.sv", "module stale; endmodule", attempt=1)
        self.add(".private.sv", "module private; endmodule")
        self.add("build.py", "module fake; endmodule")
        target = self.add("core.v", "module first; endmodule")
        self.files[target] = b"module replacement; endmodule"
        missing = self.add("more.sv", "module gone; endmodule")
        del self.files[missing]
        data = self.scan()
        self.assertEqual(self.reads, [target, missing])
        self.assertFalse(data["modules"])
        self.assertTrue(data["warnings"])
        self.assertNotIn("private", str(data))
        # 即使调用方传入伪造的路径也不能扩大读取范围。
        bad = [dict(path="engineering/design/../verification/tb.sv"), dict(path="delivery/rtl.v")]
        rtl.collect(self.state, bad, self.read)
        self.assertEqual(self.reads, [target, missing])

    def test_duplicate_unsupported_and_truncated_are_not_guessed(self):
        self.add("broken.sv", "module incomplete(input x; endmodule")
        self.add("ifc.sv", "module top(apb.slave p); endmodule")
        self.add("dup.v", "module dup; endmodule module dup; endmodule")
        self.add("long.v", "module too_big; endmodule" + (" " * rtl.MAX_FILE_BYTES))
        self.add("binary.v", b"module binary; endmodule\x00")
        self.add("good.vh", "module good; endmodule")
        data = self.scan()
        self.assertEqual([m["name"] for m in data["modules"]], ["good"])
        self.assertTrue(data["warnings"])

    def test_limits(self):
        self.add("a.sv", "module a(input wire pin);\n" + "assign x = pin;\n"*24 + "endmodule")
        self.add("b.sv", "module b; endmodule")
        with patch.object(rtl, "MAX_FILES", 1):
            result = self.scan()
            self.assertEqual(len(self.reads), 1)
            self.assertEqual(len(result["modules"][0]["ports"][0]["uses"]), 20)
            self.assertTrue(result["warnings"])
        with patch.object(rtl, "MAX_BYTES", 20):
            result = self.scan()
            self.assertEqual(result["modules"], [])
            self.assertTrue(result["warnings"])


class RTLServerTests(unittest.TestCase):
    setUp = test_server.MonitorTests.setUp
    request = test_server.MonitorTests.request
    get = test_server.MonitorTests.get

    def test_live_endpoint_reads_only_published_design_and_rechecks_digest(self):
        self.assertFalse(self.get("/api/rtl")["modules"])
        self.controller.run(100)
        before = self.controller.state_path.read_bytes()
        view = self.get("/api/rtl")
        module, = view["modules"]
        self.assertEqual(module["name"], "dut")
        status = self.get()
        self.assertEqual(view["updated"], status["updated"])
        self.assertEqual(module["file_id"], next(f["id"] for f in status["files"] if f["name"] == "dut.sv"))
        (self.controller.run_dir / "engineering/design/dut.sv").write_text("module edited; endmodule")
        stale = self.get("/api/rtl")
        self.assertFalse(stale["modules"])
        self.assertTrue(stale["warnings"])
        self.assertEqual(before, self.controller.state_path.read_bytes())


if __name__ == "__main__":
    unittest.main()
