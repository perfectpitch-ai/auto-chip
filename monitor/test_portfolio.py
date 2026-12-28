"""多 Block 注册、节点统计、故障隔离以及子模块登记边界。"""
from http.client import HTTPConnection
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import server
import portfolio


def task(status="RUNNING", base="design", **more):
    return dict(status=status, kind="agent", attempt=1, role_base=base, **more)


def state(name="same-name", run="same-run", **changes):
    value = dict(run_id=run, flow="collab", tasks={"3.1": task()}, artifacts={}, events=[],
                 baseline=dict(configs=dict(project=dict(block_id=name))), status="RUNNING")
    return {**value, **changes}


def save(path, obj):
    (path / "state").mkdir(exist_ok=True, parents=True)
    tmp = path / "state/new"
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    tmp.replace(path / "state/state.json")


class ProgressTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.a, self.b = self.root / "block A", self.root / "block B"
        save(self.a, state())
        save(self.b, state(tasks={"3.2": task("WAITING", "verify")}))

    def panel(self):
        return portfolio.Portfolio({"a": self.a, "b": self.b}, server.open_file, server.TASK_STEP, server.job_activity)

    def serve(self):
        app = server.create_server(self.a, port=0, extra_blocks=[self.b, self.a])
        self.addCleanup(app.server_close)
        thread = threading.Thread(target=app.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(app.shutdown)
        self.addr = app.server_address
        return app

    def request(self, path):
        conn = HTTPConnection(*self.addr, timeout=5)
        try:
            conn.request("GET", path)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_list_only_adds_explicit_blocks_in_order(self):
        listing = self.root / "blocks.txt"
        listing.write_text("\ufeff# two blocks\nblock B\n\n./block A\nblock B\n", encoding="utf-8")
        self.assertEqual(server.block_paths([], listing), [self.b.resolve(), self.a.resolve()])
        self.assertEqual(server.block_paths([self.a], listing), [self.a.resolve(), self.b.resolve()])
        with self.assertRaises(ValueError):
            server.block_paths([])
        with self.assertRaises(ValueError):
            server.block_paths([self.root])
        (self.root / "state").symlink_to(self.a / "state")
        with self.assertRaises(ValueError):
            server.block_paths([self.root])

    def test_independent_block_queries_and_canvas_assets(self):
        app = self.serve()
        code, raw = self.request("/api/atlas")
        self.assertEqual(code, 200)
        a, b = json.loads(raw)["flows"]
        self.assertNotEqual(a["key"], b["key"])
        self.assertEqual(a["name"], b["name"])
        self.assertNotIn(str(self.a).encode(), raw)
        self.assertIsNot(app.views[a["key"]].metrics, app.views[b["key"]].metrics)
        self.assertEqual(app.views[a["key"]].block, self.a.resolve())
        with patch.object(server, "snapshot", lambda block: {"id": block.name}):
            for path, block in (("/api/status", self.a), ("/api/status?block="+a["key"], self.a),
                                ("/api/status?block="+b["key"], self.b)):
                code, raw = self.request(path)
                self.assertEqual((code, json.loads(raw)["id"]), (200, block.name))
            for suffix in ("", "../", "%2Fetc", "unregistered", a["key"]+"&block="+b["key"]):
                for path in ("/api/status", "/api/metrics", "/api/rtl", "/api/files/"+"a"*64):
                    self.assertEqual(self.request(path+"?block="+suffix)[0], 404)
        for k in ("fleet.js", "atlas.js", "atlas.css", "panorama.js"):
            self.assertEqual(self.request("/"+k)[0], 200)
        for path in ("/portfolio.py", "/api/atlas/", "/api/atlas?focus=unknown", "/api/orders", "/api/progress"):
            self.assertEqual(self.request(path)[0], 404)

    def test_independent_tasks_exclude_tools_and_private_context(self):
        tasks = {"2.1": task("DONE"), "2.3.offer": task(), "3.1": task("PENDING"),
                 "3.2": task("WAITING", "verification"),
                 "3.3": dict(task(), kind="eda"), "3.5": dict(task(), kind="decision")}
        for i in range(1, 4):
            key = f"2.4.r{i}"
            tasks[key] = dict(task(base=f"private-role-{i}"), kind="review")
        save(self.a, state(flow="classic", tasks=tasks, notes="private", sessions={"a": "private"},
                           wait=dict(reason="private"), artifacts={"private": {}}, events=[{"raw": "private"}]))
        rows = self.panel().collect()["flows"]
        self.assertNotIn("private", json.dumps(rows))
        people = rows[0]["agents"]
        self.assertEqual(len(people), 7)
        self.assertEqual([a["task"] for a in people[:3]], ["2.1", "2.3.offer", "3.1"])
        self.assertEqual([a["id"] for a in rows[0]["gates"]], ["3.3", "3.5"])
        self.assertEqual((rows[0]["done"], rows[0]["total"]), (1, 9))
        self.assertEqual(sum(a["status"] == "RUNNING" for a in people), 4)
        self.assertEqual(sum(a["role"] == "designReview" for a in people), 3)

    def test_same_name_blocks_only_show_their_own_external_score(self):
        sources = {"dut.sv": "frozen-rtl"}
        cases = []
        for block, run, score in ((self.a, "run-1", 80), (self.b, "run-2", 100)):
            record = state(run=run, status="COMPLETE", tasks={})
            record["baseline"]["inputs"] = {"spec": "spec"}
            record["approved_snapshot"] = dict(run_id=run, hash=run+"-frozen", artifacts={
                "engineering/design/dut.sv": dict(sha256=sources["dut.sv"])})
            record["acceptance"] = dict(run_id=run, acceptance_status="PASS", approved_snapshot=run+"-frozen")
            save(block, record)
            h = dict(run_id=run, spec_verified=True, approved_snapshot=run+"-frozen", flow="collab",
                     workflow_id="collab", acceptance="PASS", sources=sources)
            cases.append(dict(name="02_event_csr", spec_hash="spec", status="pass" if score==100 else "mismatch",
                              score=score, harness=h, detail="private"))
        report = self.root / "scores.json"
        report.write_text(json.dumps(dict(mode="score", suite="f"*64, cases=cases)))
        with server.create_server(self.a, port=0, extra_blocks=[self.b], scores=report) as app:
            rows = app.portfolio.collect()["flows"]
            self.assertEqual([r["external_score"]["score"] for r in rows], [80, 100])
            self.assertEqual([r["verdict"] for r in rows], ["PASS", "PASS"])
            self.assertNotIn("private", json.dumps(rows))
            save(self.a, state(run="run-next"))
            self.assertIsNone(app.portfolio.collect()["flows"][0]["external_score"])
        report.write_text(json.dumps(dict(mode="selftest", cases=cases)))
        with self.assertRaisesRegex(ValueError, "scores"):
            server.create_server(self.a, port=0, scores=report)

    def test_paused_ready_and_reused_are_not_running(self):
        tasks = {"3.1": task(), "3.2": task("SKIPPED", "verify", outcome="REUSED"),
                 "3.5.audit": task("DONE", "audit", outcome="BLOCKED")}
        for workflow, expected in (("PAUSED", "PAUSED"), ("READY", "READY"), ("RUNNING", "RUNNING")):
            a, b, c = portfolio.nodes(state(status=workflow, tasks=tasks), server.TASK_STEP)
            self.assertEqual([r["status"] for r in (a, b, c)], [expected, "REUSED", "BLOCKED"])

    def test_partition_is_bound_to_the_frozen_run_and_exports_no_other_configuration(self):
        row = state(workflow_id="custom", tasks={"x": task("DONE", deps=[]), "y": task(deps=["x"])})
        save(self.a, row)
        folder = self.a / "runs" / row["run_id"]
        folder.mkdir(parents=True)
        path = folder / "config.snapshot.json"
        workflow = dict(flow="custom", phases={"检查输入": ["x"], "实现": ["y"]}, credentials="private")
        path.write_text(json.dumps(dict(workflow=workflow, extra="private")))
        got = self.panel().collect()["flows"][0]
        self.assertEqual(got["phases"], [dict(name=k, tasks=v) for k, v in workflow["phases"].items()])
        self.assertNotIn("private", json.dumps(got))
        self.assertEqual(got["agents"][1]["deps"], ["x"])
        self.assertEqual(portfolio.phases(self.a, dict(row, run_id="../same-run"), server.open_file), [])
        self.assertEqual(portfolio.phases(self.a, dict(row, workflow_id="other"), server.open_file), [])
        save(self.a, dict(row, run_id="replacement"))
        self.assertEqual(self.panel().collect()["flows"][0]["phases"], [])

    def test_incomplete_or_untrusted_partition_cannot_hide_the_actual_graph(self):
        row = state(tasks={"x": task("DONE", deps=[]), "y": task(deps=["x"])})
        save(self.a, row)
        folder = self.a / "runs" / row["run_id"]
        folder.mkdir(parents=True)
        path = folder / "config.snapshot.json"
        for table in (None, [], {"": ["x", "y"]}, {"partial": ["x"]}, {"unknown": ["x", "y", "bad"]},
                      {"a": ["x", "x"], "b": ["y"]}, {"a": ["x", None]}, {"a": "xy"},
                      {"a\n": ["x", "y"]}, {"a": ["x", "y"], "b": []}):
            path.write_text(json.dumps(dict(workflow=dict(flow="collab", phases=table))))
            got = self.panel().collect()["flows"][0]
            self.assertEqual(got["phases"], [])
            self.assertEqual([a["id"] for a in got["agents"]], ["x", "y"])
        path.write_text('{"workflow": {"flow":"collab","phases":{"valid":["x","y"]}}}')
        moved = path.rename(folder / "untrusted.json")
        path.symlink_to(moved)
        self.assertEqual(self.panel().collect()["flows"][0]["phases"], [])

    def test_only_changed_documents_parsed_and_failed_source_isolated(self):
        panel = self.panel()
        with patch.object(portfolio.json, "load", wraps=json.load) as reader:
            panel.collect()
            panel.collect()
            self.assertEqual(reader.call_count, 2)
            save(self.a, state(run="run-next"))
            self.assertEqual(panel.collect()["flows"][0]["run"], "run-next")
            self.assertEqual(reader.call_count, 3)
        path = self.a / "state/state.json"
        path.write_bytes(b"{")
        broken, healthy = panel.collect()["flows"]
        self.assertEqual((broken["status"], broken["agents"]), ("UNAVAILABLE", []))
        self.assertEqual(healthy["agents"][0]["role"], "verification")
        path.unlink()
        self.assertEqual(panel.collect()["flows"][0]["status"], "UNAVAILABLE")
        self.assertEqual(panel.collect()["flows"][0]["status"], "UNAVAILABLE")
        self.assertEqual(self.panel().collect()["flows"][0]["status"], "NOT_STARTED")
        path.symlink_to(self.b / "state/state.json")
        self.assertEqual(panel.collect()["flows"][0]["status"], "UNAVAILABLE")
        save(self.a, state(run="restored"))
        self.assertEqual(panel.collect()["flows"][0]["run"], "restored")

    def test_base_pointer_invalidates_cached_summary_and_single_view(self):
        record = state(epoch=1, workflow_id="my-collab")
        save(self.a, record)
        pointer = self.a / "state/base/current.json"
        pointer.parent.mkdir()
        raw = json.dumps(record["baseline"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        entry = dict(run_id=record["run_id"], epoch=1, baseline_ref=hashlib.sha256(raw.encode()).hexdigest())
        pointer.write_text(json.dumps(entry))
        panel = self.panel()
        self.assertEqual(panel.collect()["flows"][0]["workflow_id"], "my-collab")
        self.assertEqual(server.load_state(self.a), record)
        pointer.write_text(json.dumps(dict(entry, epoch=2)))
        self.assertEqual(panel.collect()["flows"][0]["status"], "UNAVAILABLE")
        with self.assertRaises(ValueError):
            server.load_state(self.a)
        (self.a / "state/state.json").unlink()
        self.assertEqual(self.panel().collect()["flows"][0]["status"], "UNAVAILABLE")
        with self.assertRaises(ValueError):
            server.load_state(self.a)
        save(self.a, dict(record, epoch=2))
        self.assertEqual(panel.collect()["flows"][0]["status"], "RUNNING")

    def test_units_require_exact_epoch_revision_run_and_parent(self):
        panel = self.panel()
        unit = dict(run_id="child", revision=2, id="dma")
        parent = state(run="top", flow="hierarchical", epoch=3,
                       tasks={"2.units": dict(task(), kind="decision"), "3.1": task("PENDING")},
                       hierarchy=dict(units=[unit, unit, dict(unit, id="../other")]))
        save(self.a, parent)
        folder = self.a / "units/top/e3/dma"
        marker = dict(id="dma", epoch=3, parent="top", revision=2)
        def report():
            return panel.collect()["flows"][0]
        self.assertEqual(report()["missing_units"], 1)
        for wrong in ({"parent": "another"}, {"id": "other"}, {"epoch": 4}, {"revision": 1}):
            save(folder, state(run="child", unit_context=dict(marker, **wrong)))
            self.assertEqual(len(report()["agents"]), 1)
        save(folder, state(run="different", unit_context=marker))
        self.assertEqual(report()["missing_units"], 1)
        save(folder, state(run="child", unit_context=marker, notes="private"))
        a, b = report()["agents"]
        self.assertEqual((a.get("unit"), b["unit"], b["status"]), (None, "dma", "RUNNING"))
        self.assertNotIn("private", json.dumps(report()))
        save(self.a, dict(parent, status="PAUSED"))
        self.assertEqual(report()["agents"][1]["status"], "PAUSED")
        save(self.a, dict(parent, epoch=4))
        self.assertEqual(len(report()["agents"]), 1)

    def test_hierarchical_preview_and_mixed_flow_children(self):
        panel = self.panel()
        (self.a / "state/state.json").unlink()
        (self.a / "config").mkdir()
        (self.a / "config/workflow.yaml").write_text("flow: hierarchical\n")
        preview = panel.collect()["flows"][0]
        self.assertEqual((preview["status"], preview["workflow_id"]), ("NOT_STARTED", "hierarchical"))
        units = [dict(id=key, run_id="child-"+key, revision=1, flow=flow) for key, flow in
                 (("mask", "collab"), ("port", "classic"), ("dma", "infinity"))]
        parent = state(run="top", flow="hierarchical", epoch=0,
                       tasks={"2.units": dict(task(), kind="decision")}, hierarchy=dict(units=units))
        save(self.a, parent)
        for row, key in zip(units, ["3.1", "2.5.r2", "2.inf.e0.s002.plan"]):
            name, flow = row["id"], row["flow"]
            marker = dict(id=name, epoch=0, parent="top", revision=1, flow=flow)
            child = state(run=row["run_id"], unit_context=marker, workflow_id=flow, tasks={key: task()},
                          flow="collab" if flow == "infinity" else flow, notes="private")
            save(self.a / "units/top/e0" / name, child)
        view = panel.collect()["flows"][0]
        self.assertEqual(view["missing_units"], 0)
        self.assertEqual([(n["unit_flow"], n["role"]) for n in view["agents"]],
                         [("collab", "design"), ("classic", "verifyReview"), ("infinity", "planner")])
        self.assertNotIn("private", json.dumps(view))
        units[-1]["flow"] = "collab"  # Same profile cannot stand in for an Infinity checkpoint.
        save(self.a, parent)
        mismatch = panel.collect()["flows"][0]
        self.assertEqual(mismatch["missing_units"], 1)
        self.assertEqual([n["unit"] for n in mismatch["agents"]], ["mask", "port"])

    def test_thousand_nodes_in_a_single_request(self):
        blocks = {}
        for i in range(100):
            path = self.root / str(i)
            tasks = {f"step.{k}": task(base=f"worker-{k}") for k in range(10)}
            save(path, state(tasks=tasks, run=f"r-{i}"))
            blocks[str(i)] = path
        panel = portfolio.Portfolio(blocks, server.open_file, server.TASK_STEP, server.job_activity)
        first = panel.collect()
        self.assertEqual(sum(len(b["agents"]) for b in first["flows"]), 1000)
        with patch.object(portfolio.json, "load", side_effect=AssertionError):
            self.assertEqual(first, panel.collect())
        self.assertLess(len(json.dumps(first)), 290000)


    def test_focus_signals_are_ephemeral_and_bounded(self):
        panel = self.panel()
        folder = self.a / "state/jobs/agent"
        folder.mkdir(parents=True)
        path = folder / "same-run-3.1-1"
        Path(str(path)+".json").write_text(json.dumps(dict(state="RUNNING", runtime="singularity")))
        log = Path(str(path)+".stdout")
        log.write_bytes(b'{"type":"item.started","item":{"type":"file_change","private":"never"}}\n')
        picked = panel.collect(("a", "", "3.1"))
        self.assertEqual(picked["flows"][0]["agents"][0]["activity"], "writing")
        self.assertNotIn("never", json.dumps(picked))
        self.assertNotIn("activity", panel.collect()["flows"][0]["agents"][0])
        log.write_bytes(b'{"type":"turn.completed"}\n')
        self.assertEqual(panel.collect(("a", "", "3.1"))["flows"][0]["agents"][0]["activity"], "collecting")
        save(self.a, state(tasks={f"step.{i}": task() for i in range(1000)}))
        with patch.object(panel, "activity", return_value="thinking") as probe:
            rows = panel.collect(("a", "", "step.999"))["flows"][0]["agents"]
            self.assertEqual(probe.call_count, 20)
            self.assertEqual(rows[-1]["activity"], "thinking")
            self.assertNotIn("activity", rows[0])

    def test_done_does_not_mean_pass_and_skip_does_not_inflate_progress(self):
        tasks = {"1": task("DONE"), "3.4": dict(task("DONE", outcome="FAIL"), kind="eda"),
                 "3.5.debug": task("SKIPPED"), "4": dict(task("DONE"), kind="acceptance")}
        save(self.a, state(tasks=tasks, status="COMPLETE", acceptance=dict(acceptance_status="FAIL")))
        f = self.panel().collect()["flows"][0]
        self.assertEqual((f["done"], f["total"], f["verdict"]), (3, 3, "FAIL"))
        self.assertEqual(f["gates"][0]["status"], "FAIL")
        self.assertEqual(len(f["agents"]), 2)

    def test_project_groups_and_anonymous_paths(self):
        path = self.root / "blocks.txt"
        path.write_text("[Memory]\nblock A\n[DMA]\nblock B\n")
        projects = {}
        self.assertEqual(len(server.block_paths([], path, projects)), 2)
        self.assertEqual(projects[self.a.resolve()], "Memory")
        path.write_text("[a]\nblock A\n[b]\nblock A\n")
        with self.assertRaises(ValueError):
            server.block_paths([], path, {})


if __name__ == "__main__":
    unittest.main()
