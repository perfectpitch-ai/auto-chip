"""多 Block 注册、工位聚合、故障隔离以及子模块登记边界。"""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import server
import progress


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
        return progress.Progress({"a": self.a, "b": self.b}, server.open_file, server.job_activity)

    def serve(self):
        app = server.create_server([self.a, self.b, self.a], port=0)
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

    def test_page_exposes_only_progress_and_local_assets(self):
        app = self.serve()
        code, raw = self.request("/api/progress")
        self.assertEqual(code, 200)
        a, b = json.loads(raw)["flows"]
        self.assertNotEqual(a["key"], b["key"])
        self.assertEqual(a["name"], b["name"])
        self.assertNotIn(str(self.a).encode(), raw)
        self.assertEqual(len(app.progress.blocks), 2)
        self.assertEqual(self.request("/api/progress?focus=unregistered")[0], 404)
        for path in ("/api/status", "/api/files/"+"a"*64, "/api/interactions", "/api/metrics", "/api/atlas",
                     "/api/tower", "/server.py", "/progress.py", "/test_progress.py", "/canvas.js"):
            self.assertEqual(self.request(path)[0], 404)
        for path, (file, _) in server.STATIC.items():
            self.assertEqual(self.request(path), (200, (server.ROOT / file).read_bytes()))
        conn = HTTPConnection(*self.addr, timeout=5)
        try:
            conn.request("POST", "/api/progress", body=b"{}")
            self.assertIn(conn.getresponse().status, (405, 501))
        finally:
            conn.close()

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

    def test_paused_ready_and_reused_are_not_running(self):
        tasks = {"3.1": task(), "3.2": task("SKIPPED", "verify", outcome="REUSED"),
                 "3.5.audit": task("DONE", "audit", outcome="BLOCKED")}
        for workflow, expected in (("PAUSED", "PAUSED"), ("READY", "READY"), ("RUNNING", "RUNNING")):
            a, b, c = progress.nodes(state(status=workflow, tasks=tasks))
            self.assertEqual([r["status"] for r in (a, b, c)], [expected, "REUSED", "BLOCKED"])

    def test_only_changed_documents_parsed_and_failed_source_isolated(self):
        panel = self.panel()
        with patch.object(progress.json, "load", wraps=json.load) as reader:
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

    def test_thousand_seats_in_a_single_request(self):
        blocks = {}
        for i in range(100):
            path = self.root / str(i)
            tasks = {f"step.{k}": task(base=f"worker-{k}") for k in range(10)}
            save(path, state(tasks=tasks, run=f"r-{i}"))
            blocks[str(i)] = path
        panel = progress.Progress(blocks, server.open_file, server.job_activity)
        first = panel.collect()
        self.assertEqual(sum(len(b["agents"]) for b in first["flows"]), 1000)
        with patch.object(progress.json, "load", side_effect=AssertionError):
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
