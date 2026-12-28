"""按实际同步与派发恢复协作视图，区分交流轮次、返修批次和任务版本。"""
import json
from pathlib import Path
import tempfile
import unittest

import collab
import comparison
import interactions
import loops
import metrics
import quality
import server


class CollabTests(unittest.TestCase):
    def test_human_control_timeline_has_no_private_resolution_or_implicit_approval(self):
        events = [
            dict(event="human_required", at="t1"),
            dict(event="human_resolution", at="t2", reason="私有反馈", route="replan-both", input_changed=True),
            dict(event="resumed", at="t3"),
            dict(event="paused", at="t4"),
            dict(event="human_resolution", at="t5", reason=None, route="私有路径"),
            dict(event="resumed", at="t6"),
            dict(event="human_required", at="t7"),
        ]
        controls = interactions._controls(events, {"task_id": "3.plan"}, {"3.plan"})
        self.assertEqual([e["kind"] for e in controls],
                         ["human_required", "human_resolution", "paused", "human_resolution", "human_required"])
        self.assertEqual(controls[1], dict(kind="human_resolution", at="t2", recorded=True,
                                           route="replan-both", changed=True))
        self.assertFalse(controls[3]["recorded"])
        self.assertNotIn("task", controls[0])
        self.assertEqual(controls[-1]["task"], "3.plan")
        self.assertNotIn("私有", json.dumps(controls, ensure_ascii=False))

    def test_earlier_regression_verdict_is_bound_to_attempt_and_checkpoint(self):
        from unittest.mock import patch
        client = interactions.Interactions(None, {"3.4": "3.4"}, None)
        saved = {"tasks": {"3.4": dict(attempt=1, outcome="FAIL", private="secret")}}
        with patch.object(interactions, "checkpoint", return_value=saved) as archive:
            self.assertEqual(client.execution("run", 3, "ts", "3.4", 1), "FAIL")
            archive.assert_called_once_with(None, "run", 3, "task_boundary:3.4", "ts")
            self.assertIsNone(client.execution("run", 3, "ts", "3.4", 2))
            saved["tasks"]["3.4"]["outcome"] = "secret"
            self.assertIsNone(client.execution("next", 3, "ts", "3.4", 1))

    def test_paired_uses_severity_without_disclosing_private_evidence(self):
        issue = dict(severity="P1", category="empirical", scenario_id="SC-901",
                     requirement_id="SPEC-1", check_ids=["HALT"], evidence_refs=["私有"])
        reports = {name: dict(task_id="3.plan." + name, attempt=1, verdict="PASS", issues=[])
                   for name in collab.REVIEWERS}
        reports["gpt"]["issues"].append(issue)
        row = dict(stage="plan", round=1, verdict="PASS", reports=reports, issues=[dict(issue, reviewer="gpt")])
        state = dict(flow="collab", tasks=dict.fromkeys(collab.REVIEW_STEPS, {}), collab=dict(reviews=[row]))
        self.assertNotIn("2.criteria", collab.steps(state))  # Old paired run.
        review, = collab.reviews(state)
        self.assertEqual(review["verdict"], "PASS")
        self.assertEqual(review["issues"][0]["disposition"], "required")
        self.assertIsNone(collab.summary(state)["review_status"])
        self.assertEqual(review["issues"][0]["scenario_id"], "SC-901")
        self.assertNotIn("私有", json.dumps(review, ensure_ascii=False))
        row["stage"] = "exit"
        for family in reports:
            reports[family]["task_id"] = "3.exit." + family
        for severity, category, result in [("P1", "empirical", "FAIL"), ("P1", "missing_check", "FAIL"),
                                             ("P0", "spec_conflict", "FAIL"), ("P2", "enhancement", "PASS"),
                                             ("P2", "私有", "FAIL")]:
            issue.update(severity=severity, category=category)
            row["issues"] = [dict(issue, reviewer="gpt")]
            review, = collab.reviews(state)
            self.assertEqual(review["verdict"], result)
            self.assertEqual(review["issues"][0]["disposition"],
                             "advisory" if category == "enhancement" else "required")
            self.assertNotIn("私有", json.dumps(review, ensure_ascii=False))

    def test_new_dispositions_do_not_relax_report_validation(self):
        issue = dict(scenario_id="SC-001", category="enhancement", severity="P2", disposition="advisory")
        report = dict(task_id="3.plan.gpt", attempt=1, verdict="PASS", issues=[issue])
        row = dict(stage="plan", round=1, verdict="PASS", reports={"gpt": report}, issues=[])
        state = dict(flow="collab", collab=dict(reviews=[row]))
        for change, verdict, disposition in [
                ({}, "PASS", "advisory"),
                (dict(scenario_id=None), "PASS", "advisory"),
                (dict(scenario_id="../私有"), "FAIL", "required"),
                (dict(scenario_id="SC-001"), "PASS", "advisory"),
                (dict(disposition="私有"), "FAIL", "required"),
                (dict(severity="P0", category="missing_function", disposition="advisory"), "FAIL", "required"),
                (dict(severity="P1", category="empirical", disposition="required"), "PASS", "required")]:
            issue.update(change)
            row["issues"] = [dict(issue, reviewer="gpt")]
            review, = collab.reviews(state)
            self.assertEqual(review["verdict"], verdict)
            self.assertEqual(review["issues"][0]["disposition"], disposition)
            self.assertNotIn("私有", json.dumps(review, ensure_ascii=False))
        self.assertFalse(collab._nonblocking(dict(category="enhancement", severity="P2", scenario_id=None), "plan"))
        raw = dict(category="enhancement", severity="P2", scenario_id=None, requirement_id="SPEC-001")
        report["issues"] = [raw]
        row["issues"] = [dict(raw, reviewer="gpt", disposition="advisory")]
        self.assertEqual(collab.reviews(state)[0]["verdict"], "PASS")
        raw["requirement_id"] = "SPEC-002"
        self.assertEqual(collab.reviews(state)[0]["verdict"], "FAIL")

    def test_review_stop_id_tracks_wait_not_poll_or_collaboration_count(self):
        tasks = {key: dict(status="DONE", attempt=5) for key in collab.REVIEW_STEPS if not key.endswith(".gemini")}
        tasks["3.exit"]["status"] = "WAITING"
        rounds = [dict(round=r, attempt=r, basis="私有") for r in (1, 3, 5)]
        wait = dict(task_id="3.exit", category="review_limit", reason="仍有必修问题", at="t1",
                    review_round=3, review_limit=3, private="私有")
        state = dict(flow="collab", run_id="run-A", status="NEEDS_HUMAN", wait=wait, tasks=tasks,
                     collab=dict(round=5, review_rounds=rounds), artifacts={})
        with tempfile.TemporaryDirectory() as d:
            block = Path(d)
            (block / "state").mkdir()
            (block / "state/state.json").write_text(json.dumps(state))
            view = server.snapshot(block)
        status = view["collab"]["review_status"]
        self.assertEqual((status["round"], status["limit"]), (3, 3))
        self.assertEqual(view["wait"], wait["reason"])
        self.assertNotIn("私有", json.dumps(view, ensure_ascii=False))
        self.assertEqual(collab.review_status(state), status)
        self.assertNotEqual(collab.review_status(dict(state, run_id="run-B"))["stop_id"], status["stop_id"])
        wait["at"] = "t2"
        self.assertNotEqual(collab.review_status(state)["stop_id"], status["stop_id"])
        wait["category"] = "spec"
        self.assertEqual(collab.review_status(state), dict(round=3, limit=3))
        rounds.pop()
        self.assertEqual(collab.review_status(state), dict(round=2, limit=3))
        state["baseline"] = dict(configs=dict(workflow=dict(max_review_rounds=2)))
        self.assertEqual(collab.review_status(state), dict(round=2, limit=2))
        self.assertIsNone(collab.review_status(dict(state, unit_context={"id": "u1"})))
        self.assertIsNone(collab.review_status(dict(state, flow="hierarchical")))

    def test_assurance_repair_loops_close_only_when_the_next_step_starts(self):
        tasks = dict.fromkeys([*collab.REVIEW_STEPS, *collab.ASSURANCE_STEPS], {})
        tasks["3.mutation"] = dict(status="DONE", result=dict(results=[
            dict(id="M1", status="KILLED"), dict(id="M2", status="SURVIVED", reason="私有")]))
        history = [dict(round=1, stage="scenarios", passed=False, failures=["私有"])]
        state = dict(flow="collab", tasks=tasks, collab=dict(assurance=history), events=[], decisions=[])
        self.assertEqual(collab.summary(state)["assurance"],
                         [dict(round=1, stage="scenarios", passed=False, failures=1)])
        failed = collab.progress(state, "3.mutation", "FAIL")
        self.assertEqual(failed["verdict"], "FAIL")
        self.assertEqual(failed["summary"], "检出 1/2")
        self.assertEqual(quality._review(state)["mutation"],
                         dict(detected=1, total=2, missed=["M2"], invalid=0, errors=0))
        tasks["3.mutation"]["status"] = "PENDING"
        self.assertIsNone(quality._review(state)["mutation"])
        for gate, step in (("3.4", "3.mutants"), ("3.mutation", "3.5.audit")):
            state["decisions"] = [dict(stage=gate, at="10", action="repair")]
            keys = ["3.1", "3.2", "3.sync", "3.4"]
            if gate == "3.mutation":
                keys += ["3.mutants", "3.mutation"]
            state["events"] = [dict(event="task_started:"+key, at=str(11+i)) for i, key in enumerate(keys)]
            loop, = loops.history(state)
            self.assertFalse(loop["closed"])
            self.assertEqual(loop["edges"], [[gate, "3.1"], [gate, "3.2"]])
            state["events"].append(dict(at="20", event="task_started:"+step))
            closed, = loops.history(state)
            self.assertTrue(closed["closed"])
            self.assertEqual(closed["steps"][-1], [gate])

    def test_gpt_review_progress_matches_only_current_attempt(self):
        tasks = {key: dict(status="DONE", verdict="PASS", attempt=2) for key in collab.REVIEW_STEPS
                 if not key.endswith(".gemini")}
        report = dict(task_id="3.plan.gpt", attempt=2, verdict="PASS", issues=[])
        row = dict(stage="plan", round=3, verdict="PASS", reports={"gpt": report}, issues=[])
        state = dict(flow="collab", tasks=tasks, collab=dict(round=3, reviews=[row]))
        self.assertTrue(collab.paired(state))
        self.assertEqual(collab.progress(state, "3.plan", "DONE")["summary"], "GPT 通过")
        self.assertNotIn("Gemini", collab.goal(state, "3.5"))
        report["attempt"] = 1
        self.assertIsNone(collab.progress(state, "3.plan", "DONE")["verdict"])
        report["attempt"] = 2
        tasks["3.plan.gpt"]["status"] = "PENDING"
        self.assertEqual(collab.progress(state, "3.plan", "PENDING")["summary"], "已收报告 0/1")
        self.assertIsNone(collab.progress(state, "3.plan", "DONE")["verdict"])
        # A missing historical report is not an authorization to alter the old policy.
        for gate in collab.REVIEW_GATES:
            tasks[gate+".gemini"] = dict(status="PENDING")
        self.assertEqual(collab.summary(state)["reviews"], [])
        self.assertEqual(collab.progress(state, "3.plan", "PENDING")["summary"], "已收报告 0/2")
        self.assertIn("Gemini", collab.goal(state, "3.5"))

    def test_paired_history_and_incomplete_or_unconfirmed_receipts(self):
        tasks = {key: dict(status="DONE", verdict="PASS", attempt=2) for key in collab.REVIEW_STEPS}
        reports = {name: dict(task_id="3.plan." + name, attempt=2, verdict="PASS", issues=[])
                   for name in collab.REVIEWERS}
        row = dict(stage="plan", round=3, verdict="PASS", reports=reports, issues=[])
        state = dict(flow="collab", tasks=tasks, collab=dict(round=3, reviews=[row]))
        self.assertEqual(collab.progress(state, "3.plan", "DONE")["verdict"], "PASS")
        reports["gemini"]["verdict"] = "FAIL"
        self.assertEqual(collab.progress(state, "3.plan", "DONE")["verdict"], "FAIL")
        reports["gemini"].update(attempt=3, verdict="PASS")
        self.assertIsNone(collab.progress(state, "3.plan", "DONE")["verdict"])
        tasks["3.plan.gemini"].update(attempt=3, status="PENDING")
        self.assertIsNone(collab.progress(state, "3.plan", "DONE")["verdict"])
        tasks["3.plan.gemini"].update(status="DONE")
        state["collab"]["round"] += 1
        self.assertIsNone(collab.progress(state, "3.plan", "DONE")["verdict"])
        for change in (dict(status="unverified"), dict(completed=0), dict(actual_model="other"),
                       dict(source="self_report"), dict(error="timeout")):
            audit = dict(source="gateway_https_responses", requests=1, completed=1, status="confirmed",
                         expected_model="gpt-fixture", actual_model="gpt-fixture")
            tasks["3.plan.gpt"]["record"] = dict(model_audit=dict(audit, **change))
            self.assertIsNone(collab.progress(state, "3.plan.gpt", "DONE")["model"])
        del reports["gpt"]
        self.assertEqual(collab.summary(state)["reviews"], [])
        for legacy in (dict(state, flow="hierarchical"), dict(state, tasks={"3.sync": {}})):
            self.assertNotIn("reviews", collab.summary(legacy))
            self.assertNotIn("3.plan", collab.steps(legacy))

    def test_live_only_for_current_author_round_and_nondecreasing_sequence(self):
        saved = dict(round=2, batch_id="B1", seq=5, events=[], pool=[], board={}, blocked=[])
        state = dict(flow="collab", status="RUNNING", run_id="test", epoch=1,
                     tasks={"3.2": dict(status="RUNNING")},
                     collab=dict(round=2, active_batch="B1", workspace=saved))
        current = dict(saved, seq=6, events=[dict(seq=6, op="send", side="design", text="公开消息",
                                                  private="私有", round=2)])
        live = dict(run_id="test", epoch=1, round=2, batch_id="B1", workspace=current, receipts=["私有"])

        def view(payload):
            def read(path, limit):
                self.assertEqual(path, "runs/test/collab/live.json")
                self.assertEqual(limit, collab.LIVE_LIMIT+1)
                return payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            return collab.summary(state, read)["workspace"]

        result = view(live)
        self.assertTrue(result["live"])
        self.assertEqual(result["events"][0]["text"], "公开消息")
        self.assertNotIn("私有", json.dumps(result, ensure_ascii=False))
        self.assertTrue(view(dict(live, workspace=saved))["live"])
        for change in [dict(run_id="other"), dict(epoch=0), dict(round=1), dict(batch_id="B2"),
                       dict(workspace=dict(current, seq=4)), dict(workspace=dict(current, batch_id="B2")),
                       dict(checksum="tampered"), dict(workspace=None)]:
            self.assertFalse(view(dict(live, **change))["live"])
        for invalid in (b"{", b" " * (collab.LIVE_LIMIT+1)):
            self.assertEqual(view(invalid)["seq"], 5)
        state["status"] = "PAUSED"
        self.assertFalse(view(live)["live"])
        state["status"] = "RUNNING"
        state["tasks"] = {"3.2": dict(status="DONE"), "3.5.debug": dict(status="RUNNING")}
        self.assertFalse(view(live)["live"])

    def test_pool_owner_is_distinct_from_suggestion_and_receipt(self):
        issue = dict(issue_id="I1", batch_id="B1", check_ids=["C1"], ledger_ids=["I1"],
                     suggested_side="verification", owners=["design"], status="claimed",
                     root_cause="时序不符", evidence_refs=["私有"], notes="私有")
        work = dict(seq=2, round=2, batch_id="B1", pool=[issue],
                    events=[dict(seq=1, op="claim", issue_id="I1", side="design", batch_id="B1", notes="私有"),
                            dict(seq=2, op="private", side="design", text="私有")],
                    board={"接口": dict(version=2, confirmed=["verification"], author="verification",
                                      text="已更新", notes="私有")}, blocked=["白板待确认 接口 v2"])
        tasks = {k: dict(attempt=2, repair_origin="B1", pool_ids=["I1"], issue_ids=[]) for k in collab.AUTHORS}
        state = dict(flow="collab", tasks=tasks, collab=dict(round=2, workspace=work))
        visible = collab.workspace(state, None)
        self.assertNotIn("私有", json.dumps(visible, ensure_ascii=False))
        self.assertEqual(visible["pool"][0]["owners"], ["design"])
        self.assertEqual(visible["board"]["接口"]["confirmed"], ["verification"])
        self.assertEqual(len(visible["events"]), 1)
        self.assertIn("认领 1/1", collab.progress(state, "3.1", "RUNNING", visible)["summary"])
        self.assertIn("认领 0/1", collab.progress(state, "3.2", "RUNNING", visible)["summary"])
        self.assertEqual(comparison._dispatch(state, "task_started:3.2"), ("3.2-a2", {"I1"}, "B1"))
        issue["owners"].append("verification")
        self.assertEqual(collab.workspace(state, None)["pool"][0]["owners"], ["design", "verification"])

    def test_yaml_prestart_flow_precedence_and_locked_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            block = Path(d)
            (block / "config").mkdir()
            project = block / "config/project.yaml"
            workflow = block / "config/workflow.yaml"
            project.write_text("assurance:\n  multi_model: true  # 独立评审\n")
            self.assertEqual(server.load_state(block)["flow"], "classic")
            workflow.write_text("max_auto_steps: 100\n")
            self.assertEqual(server.load_state(block)["flow"], "classic")
            project.write_text("assurance:\n  multi_model: false\n")
            self.assertEqual(server.load_state(block)["flow"], "collab")
            workflow.write_text("flow: hierarchical\n")
            self.assertEqual(server.load_state(block)["flow"], "hierarchical")
            workflow.write_text("flow: dual\n")
            self.assertTrue(server.load_state(block)["retired"])
            self.assertFalse((block / "state").exists())
            (block / "state").mkdir()
            (block / "state/state.json").write_text(json.dumps(dict(
                status="READY", run_id="test", flow="hierarchical", tasks={}, artifacts={})))
            self.assertEqual(server.load_state(block)["flow"], "hierarchical")

    def test_default_flow_and_untagged_checkpoint(self):
        with tempfile.TemporaryDirectory() as d:
            block = Path(d)
            (block / "config").mkdir()
            (block / "config/workflow.yaml").write_text("{}")
            project = block / "config/project.yaml"
            project.write_text("{}")
            view = server.snapshot(block)
            self.assertEqual(view["flow"], "collab")
            nodes = {n["id"]: n for n in view["nodes"]}
            self.assertTrue({"3.plan", "3.plan.gpt", "3.exit", "3.exit.gpt"} <= nodes.keys())
            self.assertNotIn("gemini", json.dumps(view, ensure_ascii=False).lower())
            self.assertEqual(nodes["3.exit"]["progress"]["summary"], "已收报告 0/1")
            self.assertTrue(collab.ASSURANCE_STEPS.keys() <= {n["id"] for n in view["nodes"]})
            workflow = block / "config/workflow.yaml"
            workflow.write_text("paired_reviews: false\nmax_review_rounds: 1\n")
            view = server.snapshot(block)
            self.assertEqual(view["collab"]["review_status"], dict(round=0, limit=1))
            self.assertEqual([n["id"] for n in view["nodes"]], list(collab.STEPS))
            self.assertFalse((block / "state").exists())
            project.write_text('{"assurance":{"multi_model":true}}')
            self.assertEqual(server.snapshot(block)["flow"], "classic")
            project.write_text("{}")
            (block / "state").mkdir()
            (block / "state/state.json").write_text(json.dumps(dict(
                status="READY", run_id="test", tasks={}, artifacts={})))
            self.assertEqual(server.snapshot(block)["flow"], "classic")
            (block / "state/state.json").write_text(json.dumps(dict(
                status="READY", run_id="test", flow="collab", tasks={"3.5.debug": dict(status="SKIPPED")},
                artifacts={})))
            self.assertNotIn("3.5.audit", [n["id"] for n in server.snapshot(block)["nodes"]])

    def test_audit_whitelist_and_skipped_recheck(self):
        row = dict(id="F1", requirement_id="R1", verdict="FAIL", reason="原" * 1700,
                   behavior="值" * 900, suggested_side="both", check_ids=["C:1", "非法/编号"],
                   spec_ref="sources/BlockSPEC.md#L7", design_ref="docs/详细设计方案.md#L1",
                   rtl_ref="engineering/design/../私有.sv#L1", verification_ref="/私有/验证方案.md#L1",
                   stimulus_ref="engineering/verification/tb.sv#L7", tb_ref="engineering/verification/tb.sv#L12",
                   evidence_ref="evidence/raw/3.4-a7/simulate-base-1/vcs/simulate.log#L1", notes="私有",
                   suggestion="可补充随机用例")
        record = dict(round=3, attempt=7, points=[row], verdict="FAIL", batch_id="B1", notes="私有")
        task = dict(status="DONE", attempt=7)
        state = dict(flow="collab", run_id="test", tasks={"3.5.audit": task},
                     events=[dict(event="agent_budget_reserved:3.5.audit")], collab=dict(audits=[record]))
        public, = collab.summary(state)["audits"]
        self.assertNotIn("私有", json.dumps(public, ensure_ascii=False))
        point, = public["points"]
        self.assertEqual(point["suggestion"], "可补充随机用例")
        self.assertEqual((len(point["behavior"]), len(point["reason"])), (800, 1600))
        self.assertEqual(point["check_ids"], ["C:1"])
        for key in collab.AUDIT_REFS:
            self.assertEqual(point[key], "" if key in ("rtl_ref", "verification_ref") else row[key])
        self.assertEqual(quality._review(state)["audit"]["failed"], 1)
        self.assertIn("审查未通过", collab.progress(state, "3.5.audit", "DONE")["summary"])
        task.update(status="SKIPPED", attempt=8)
        self.assertEqual(quality._review(state)["audit"], dict(calls=1, status="SKIPPED", job=None,
                                                               verdict=None, points=None, failed=None))
        self.assertEqual(collab.summary(state)["audits"], [public])

    def test_exchange_and_public_files_hide_private_submission(self):
        msg = dict(ready=True, message="本轮同步", notes="私有说明",
                   actions=[dict(issue_id="BUG-A", action="no_change", reason="本侧不变", notes="私有说明")])
        batch = dict(batch_id="B-01", issues=[dict(issue_id="BUG-A", evidence_refs=["私有说明"])],
                     deferred=["F-2"])
        note = dict(round=1, batch_id=None, design=msg, verification=dict(msg, ready=False))
        state = dict(flow="collab", collab=dict(round=2, messages=[note], batches=[batch]),
                     run_id="test", status="READY", tasks={"3.2": dict(attempt=1)},
                     artifacts={key: dict(task_id="3.2", attempt=1, sha256="a"*64)
                                for key in (*collab.OUTPUTS, "docs/验证方案.md", "contracts/acceptance.json")})
        public = collab.summary(state)
        self.assertNotIn("私有说明", json.dumps(public, ensure_ascii=False))
        self.assertEqual(public["messages"][0]["design"], dict(message="本轮同步", ready=True,
                         actions=[dict(issue_id="BUG-A", action="no_change", reason="本侧不变")]))
        self.assertEqual(public["batches"][0]["issues"][0]["ledger_ids"], ["BUG-A"])
        self.assertEqual(public["batches"][0]["deferred"], ["F-2"])
        self.assertEqual(collab.progress(state, "3.2", "DONE")["summary"], "第 2 轮 · 已提交，待同步")
        files = server.files_for(state)
        self.assertEqual({f["name"] for f in files}, {"验证方案.md", "acceptance.json"})
        self.assertTrue(all(f["node"] == "3.2" for f in files))

    def test_discussions_in_a_batch_and_same_issue_in_another_batch(self):
        repair = dict(stage="3.5", at="00", action="repair", batch_id="B-01",
                      batches={"design": ["BUG-A"], "verification": ["BUG-A"]})
        discuss = dict(stage="3.sync", at="04", action="discuss")
        ready = dict(stage="3.sync", at="08", action="advance")
        done = dict(stage="3.5", at="12", action="advance")
        seq = [(1, "3.1"), (2, "3.2"), (3, "3.sync"), (5, "3.1"), (6, "3.2"), (7, "3.sync"),
               (9, "3.3"), (10, "3.4"), (11, "3.5")]
        events = [dict(event="task_started:"+key, at=f"{i:02d}") for i, key in seq]
        state = dict(flow="collab", events=events, decisions=[discuss, ready])
        self.assertEqual(loops.history(state), [])
        self.assertIn("继续协作", interactions._decision(discuss))
        state["decisions"] = [repair, discuss, ready, done]
        loop, = loops.traces(state)
        self.assertEqual(loop.row["batch_id"], "B-01")
        self.assertTrue(loop.row["closed"])
        self.assertEqual(loop.row["edges"], [["3.5", "3.1"], ["3.5", "3.2"]])
        self.assertEqual(loop.row["steps"], [["3.1", "3.2"], ["3.sync"], ["3.1", "3.2"], ["3.sync"],
                                              ["3.3"], ["3.4"], ["3.5"]])

        def snapshot(index):
            attempt = 2 if index < 4 else 3
            batch = "B-02" if index == 5 else "B-01"
            task = dict(attempt=attempt, repair_origin=batch, issue_ids=["BUG-A"])
            dispatch = comparison._dispatch(dict(flow="collab", tasks={seq[index-1][1]: task}),
                                            events[index-1]["event"])
            return {}, {}, dispatch

        service = comparison.Comparisons(None, None, server.public_path)
        link, = service._issue_links(loop, {}, [], {"BUG-A": False}, {"BUG-A": True}, snapshot,
                                     None, [(key, None) for _, key in seq])
        self.assertEqual(link["dispatches"], ["3.1-a2", "3.2-a2", "3.1-a3"])
        self.assertTrue(link["closed"])

    def test_debug_is_independent_and_skipping_does_not_create_a_call(self):
        state = dict(flow="collab", run_id="test", status="READY", tasks={})
        state["tasks"]["3.5.debug"] = dict(status="SKIPPED", attempt=1)
        state["tasks"]["3.5"] = dict(status="DONE")
        state["decisions"] = [dict(stage="3.5", action="advance")]
        self.assertEqual(quality._review(state)["diagnosis"]["status"], "SKIPPED")
        meter = metrics.Metrics(None, server.TASK_STEP)
        self.assertEqual(meter.collect(state)["usage"]["jobs"], 0)
        state["tasks"]["3.5.debug"].update(status="DONE")
        state["events"] = [dict(event=op + ":3.5.debug")
                           for op in ("task_started", "agent_budget_reserved", "task_boundary")]
        data = meter.collect(state)
        self.assertEqual([s["id"] for s in data["stages"]], ["1", "3", "4"])
        self.assertEqual([s["id"] for stage in data["stages"] for s in stage["steps"]],
                         [key for key in collab.STEPS if key != "3.5.audit"])
        self.assertNotIn("audit", quality._review(state))
        self.assertEqual({a["actor"]:a["usage"]["jobs"] for a in data["actors"]},
                         {"design":0, "verification":0, "debug":1, "input_check":0})
        self.assertEqual(quality._review(state)["diagnosis"]["job"], "3.5.debug-a1")
