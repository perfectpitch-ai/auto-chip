"""分层流程的公开摘要及父子运行边界。"""
import json
from pathlib import Path
import tempfile
import unittest

import collab
import comparison
import hierarchy
import loops
import metrics
import server


class HierarchyTests(unittest.TestCase):
    def test_prestart_configuration_and_legacy_flows(self):
        with tempfile.TemporaryDirectory() as directory:
            block = Path(directory)
            (block / "config").mkdir()
            path = block / "config/workflow.yaml"
            for flow in ("collab", "classic", "hierarchical"):
                path.write_text(json.dumps(dict(flow=flow)))
                view = server.snapshot(block)
                self.assertFalse(view["retired"])
                self.assertEqual(view["flow"], flow)
                self.assertEqual("hierarchy" in view, flow == "hierarchical")
                self.assertEqual("collab" in view, flow in collab.FLOWS)
                nodes = [n["id"] for n in view["nodes"]]
                report = metrics.Metrics(None, server.TASK_STEP).collect(server.load_state(block))
                steps = [s["id"] for stage in report["stages"] for s in stage["steps"]]
                for key in ("2.split", "2.units"):
                    self.assertEqual(key in nodes, flow == "hierarchical")
                    self.assertEqual(key in steps, flow == "hierarchical")
                if flow == "hierarchical":
                    self.assertEqual(nodes, ["1", "2.split", "2.units", *list(collab.STEPS)[1:]])
                    self.assertEqual(view["hierarchy"]["units"], [])
                    self.assertEqual(nodes, steps)
                    self.assertEqual([n["parts"][0]["actor"] for n in view["nodes"][1:3]], ["planner", "scheduler"])
            self.assertFalse((block / "state").exists())

    def test_parent_is_authoritative_child_only_supplies_live_steps(self):
        row = dict(id="mod_a", status="RUNNING", revision=2, agent_calls=5, step="1", run_id="child",
                   summary="读端口", requirements=["REQ-1", "../私有"], interface="私有", notes="私有",
                   audit=dict(verdict="FAIL", passed=1, total=2, notes="私有"))
        routes = [dict(unit="mod_a", route="module", reason="边界缺失", issue_id="I-1", round=2, notes="私有",
                       batch_id="B2", difficulty="complex"),
                  dict(unit="", route="integration", reason="顶层连接", issue_id="I-2", round=2),
                  dict(unit="../私有", route="module", issue_id="I-3", round=2)]
        book = dict(top="top", units=[row, dict(row, id="../私有")], routes=routes,
                    integration_requirements=["REQ-2"], scenarios=["同时读写"], notes="私有")
        state = dict(flow="hierarchical", status="RUNNING", run_id="parent", epoch=3,
                     tasks={"2.units": dict(status="RUNNING")}, hierarchy=book)
        marker = dict(parent="parent", id="mod_a", epoch=3, revision=2)
        child = dict(flow="collab", run_id="child", unit_context=marker, status="RUNNING", notes="私有",
                     counters=dict(agent_calls=999),
                     tasks={key: dict(status="RUNNING") for key in ("3.1", "3.2", "私有")})

        def read(path, limit):
            self.assertEqual(path, "units/parent/e3/mod_a/state/state.json")
            return json.dumps(child).encode()

        public = hierarchy.summary(state, read)
        self.assertNotIn("私有", json.dumps(public, ensure_ascii=False))
        unit, = public["units"]
        self.assertEqual(unit["flow"], "collab")
        self.assertEqual((unit["step"], unit["agent_calls"], unit["revision"]), ("3.1/3.2", 5, 2))
        self.assertEqual(unit["audit"], dict(verdict="FAIL", passed=1, total=2))
        self.assertEqual([r["unit"] for r in public["routes"]], ["mod_a", ""])
        self.assertEqual((public["routes"][0]["batch_id"], public["routes"][0]["difficulty"]), ("B2", "complex"))
        self.assertEqual(row["step"], "1")
        for changes in ({"run_id": "other"}, {"flow": "classic"}, {"status": "COMPLETE"},
                        dict(unit_context=dict(marker, revision=1)), dict(unit_context=dict(marker, epoch=2))):
            def stale(path, limit):
                return json.dumps(dict(child, **changes)).encode()
            self.assertEqual(hierarchy.summary(state, stale)["units"][0]["step"], "1")
        self.assertEqual(hierarchy.summary(state, lambda p, n: b"{")["units"][0]["step"], "1")
        state["tasks"]["2.units"]["status"] = "DONE"
        self.assertEqual(hierarchy.summary(state, lambda *_: self.fail("不再读取子线"))["units"][0]["step"], "1")

    def test_live_steps_match_the_bound_child_workflow_and_profile(self):
        row = dict(id="dma", status="READY", revision=1, step="1", run_id="child")
        state = dict(flow="hierarchical", status="RUNNING", run_id="parent", epoch=2,
                     tasks={"2.units": dict(status="RUNNING")}, hierarchy=dict(units=[row]))
        marker = dict(parent="parent", id="dma", epoch=2, revision=1)
        for flow, profile, step in [("classic", "classic", "2.4.r2"), ("infinity", "collab", "2.inf.e0.s033.plan"),
                                    ("classic", "classic", "3.5.r1"), ("infinity", "collab", "3.exit.gpt")]:
            row["flow"] = flow
            child = dict(run_id="child", flow=profile, workflow_id=flow, unit_context=marker, status="RUNNING",
                         tasks={step: dict(status="RUNNING"), "private": dict(status="RUNNING")})
            def projected(**changes):
                read = lambda *_: json.dumps(dict(child, **changes)).encode()
                return hierarchy.summary(state, read)["units"][0]
            self.assertEqual((projected()["flow"], projected()["step"]), (flow, step))
            self.assertEqual(projected(workflow_id="collab")["step"], "1")
            self.assertEqual(projected(flow="hierarchical")["step"], "1")
            self.assertEqual(projected(unit_context=dict(marker, flow="collab"))["step"], "1")
        row["flow"] = "untrusted"
        self.assertFalse(hierarchy.summary(state)["units"])

    def test_parent_view_hides_private_unit_wait_and_raw_contracts(self):
        blocked = dict(id="read_unit", status="NEEDS_HUMAN", step="3.sync", agent_calls=7, revision=1)
        state = dict(flow="hierarchical", status="NEEDS_HUMAN", run_id="parent", epoch=2,
                     tasks={"2.units": dict(status="WAITING", attempt=1)},
                     hierarchy=dict(units=[blocked]), wait=dict(task_id="2.units", reason="私有说明"),
                     artifacts={name: dict(attempt=1, task_id="2.units", sha256="a"*64) for name in (
                         "docs/人工介入说明.md", "docs/分层集成报告.md", "modules/read_unit/docs/详细设计方案.md",
                         "contracts/module-plan.json", "contracts/integration-tests.json", "integration/routing.json",
                         "integration/modules.json", "integration/scenarios.json")})
        with tempfile.TemporaryDirectory() as directory:
            block = Path(directory)
            (block / "state").mkdir()
            (block / "state/state.json").write_text(json.dumps(state))
            view = server.snapshot(block)
        self.assertEqual([f["name"] for f in view["files"]], ["分层集成报告.md"])
        self.assertNotIn("私有说明", json.dumps(view, ensure_ascii=False))
        self.assertIn("read_unit", view["wait"])
        self.assertTrue(view["hierarchy"]["legacy"])
        self.assertNotIn("resume --unit", view["wait"])
        self.assertIn("原发布版本", view["wait"])
        self.assertIn("resume --unit", hierarchy.wait_message(state["wait"], [blocked]))
        blocked.update(status="COMPLETE", verdict="FAIL")
        self.assertNotIn("resume --unit", hierarchy.wait_message(state["wait"], [blocked]))

    def test_unit_waves_exclude_pause_and_child_calls(self):
        names = [(0, "run_started"), (1, "task_started:2.split"), (1, "agent_budget_reserved:2.split"),
                 (3, "task_boundary:2.split"), (4, "task_started:2.units"), (5, "unit_wave_started"),
                 (6, "task_boundary:2.units"), (7, "unit_wave_started"), (9, "task_boundary:2.units"),
                 (9, "step_limit_reached"), (14, "unit_wave_started"), (17, "task_boundary:2.units")]
        state = dict(flow="hierarchical", run_id="parent", status="READY", counters=dict(agent_calls=21),
                     hierarchy=dict(units=[dict(id="rx", agent_calls=20)]),
                     tasks={key: dict(attempt=1, status="DONE") for key in collab.UNIT_STEPS},
                     events=[dict(at=f"2026-01-01T00:00:{t:02d}Z", event=name) for t, name in names])
        result = metrics.Metrics(None, server.TASK_STEP).collect(state)
        self.assertEqual(result["usage"]["jobs"], 1)
        self.assertFalse(result["timing_incomplete"])
        stage = result["stages"][1]
        self.assertEqual((stage["id"], stage["active_ms"]), ("2", 10000))
        split, units = stage["steps"]
        self.assertEqual(split["tasks"][0]["actor"], "planner")
        self.assertEqual((units["active_ms"], units["usage"]["jobs"]), (8000, 0))
        self.assertEqual([t["active_ms"] for t in units["tasks"]], [5000, 3000])

    def test_repair_route_follows_actual_dispatch(self):
        state = dict(flow="hierarchical", decisions=[
            dict(stage="3.5", at="00", action="repair", batch_id="B1",
                 batches={"design": ["I1"], "verification": ["I1"]}),
            dict(stage="3.5", at="14", action="advance")])
        for module in (True, False):
            steps = (["2.units"] if module else []) + ["3.1", "3.2", "3.sync", "3.3", "3.4", "3.5.audit", "3.5"]
            state["events"] = [dict(event="task_started:" + key, at=f"{i:02d}") for i, key in enumerate(steps, 1)]
            loop, = loops.traces(state)
            self.assertTrue(loop.row["closed"])
            self.assertEqual(loop.row["edges"], [["3.5", "2.units"]] if module else
                             [["3.5", "3.1"], ["3.5", "3.2"]])
            self.assertEqual("回派子模块" in comparison._reason(loop), module)
