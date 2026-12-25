"""只读质量汇总与真实调度器的衔接。"""
import hashlib
import json
import unittest

import quality
import server
import test_server


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.spec = dict(required_checks=["C1", "C2"],
                         requirements=[dict(id="R1", checks=["C1"]), dict(id="R2", checks=["C2"])],
                         regression_matrix=[dict(config="base", seeds=[1])],
                         coverage_targets=[dict(id="LINES", kind="code", config="base",
                                                requirement_id="R2", threshold=90)])
        self.rows = []
        self.state = dict(run_id="run-real", status="RUNNING",
                          tasks={"3.4": dict(status="DONE", result=dict(reports=self.rows))},
                          additional_seeds={"base": [2]})

    def add(self, seed, value, checks=("PASS", "PASS")):
        self.rows.append(dict(tool="simulate", result=dict(
            status="FAIL" if "FAIL" in checks else "PASS", seed=seed, config="base",
            checks=[dict(id="C" + str(i), status=status) for i, status in enumerate(checks, 1)])))
        self.rows.append(dict(tool="coverage", result=dict(status="PASS", seed=seed, config="base",
                         coverage=[dict(id="LINES", config="base", kind="code", value=value)])))

    def test_partial_then_complete_multi_seed(self):
        self.add(1, 100)
        partial = quality.collect(self.state, self.spec, None)
        self.assertEqual(partial["scope"]["pairs"], 2)
        self.assertIsNone(partial["checks"]["passed"])
        self.assertIsNone(partial["requirements"]["passed"])
        self.assertTrue(all(r["passed"] is None for r in partial["requirement_items"]))
        self.assertIsNone(partial["requirement_items"][0]["witnesses"])
        self.assertIsNone(partial["coverage"][1]["actual"])
        self.assertEqual(partial["checks"]["gaps"], [
            dict(config="base", seed=2, failed=[], missing=["C1", "C2"])])
        self.add(2, 0)
        result = quality.collect(self.state, self.spec, None)
        self.assertEqual(result["checks"]["passed"], 2)
        self.assertEqual(result["requirements"]["passed"], 1)
        first, second = result["requirement_items"]
        self.assertTrue(first["passed"])
        self.assertFalse(second["passed"])
        self.assertEqual(second["checks"], ["C2"])
        self.assertEqual(result["coverage"][1]["requirement_id"], second["id"])
        self.assertEqual(result["coverage"][1]["actual"], 0)
        self.assertFalse(result["coverage"][1]["passed"])

    def test_failed_and_missing_are_distinct(self):
        self.add(1, 100)
        self.add(2, 95, ("FAIL",))
        checks = quality.collect(self.state, self.spec, None)["checks"]
        self.assertEqual((checks["tested"], checks["passed"]), (1, 0))
        self.assertEqual((checks["failed"], checks["missing"]), (["C1"], ["C2"]))
        self.state["tasks"]["3.4"]["status"] = "PENDING"
        invalidated = quality.collect(self.state, self.spec, None)
        self.assertIsNone(invalidated["checks"]["tested"])
        self.assertIsNone(invalidated["coverage"][0]["actual"])

    def test_incremental_results_do_not_approve_full_requirement(self):
        self.add(2, 100)
        self.state["seed_extension"] = dict(config="base", seeds=[2])
        self.state["tasks"]["3.4"]["status"] = "RUNNING"
        result = quality.collect(self.state, self.spec, None)
        self.assertTrue(result["checks"]["incremental"])
        self.assertEqual(result["checks"]["passed"], 2)
        self.assertIsNone(result["requirements"]["passed"])
        self.assertTrue(all(row["passed"] is None for row in result["requirement_items"]))

    def test_only_count_manifest_bound_positive_observations(self):
        self.state.update(status="COMPLETE", approved_snapshot={"hash": "approved"})
        self.state["acceptance"] = dict(run_id="run-real", approved_snapshot="approved")
        good = dict(requirement="R1", check="C1", count=4, path="private-log")
        raw = json.dumps([dict(config="base", seed=1, observations=[
            good, good, dict(requirement="R2", check="C2", count=0), dict(good, check="OTHER")]),
                          dict(config="unplanned", seed=21, observations=[good])]).encode()
        files = {"delivery/run-real/witnesses.json": raw, "delivery/run-real/manifest.json": json.dumps(dict(
            run_id="run-real", approved_snapshot="approved",
            files={"witnesses.json": hashlib.sha256(raw).hexdigest()})).encode()}

        def observed():
            return quality.collect(self.state, self.spec, lambda path, limit: files[path][:limit])

        self.assertEqual(observed()["requirements"]["witnesses"], 1)
        first, second = observed()["requirement_items"]
        self.assertEqual(first["observations"], [dict(check="C1", config="base", seed=1, count=4)])
        self.assertEqual(first["witnesses"], 1)
        self.assertEqual(second["witnesses"], 0)
        self.assertEqual(second["observations"], [])
        self.state["approved_snapshot"]["hash"] = "other"
        self.assertIsNone(observed()["requirements"]["witnesses"])
        self.assertEqual(observed()["requirement_items"][0]["observations"], [])
        self.state["approved_snapshot"]["hash"] = "approved"
        files["delivery/run-real/witnesses.json"] = b"[]"
        self.assertIsNone(observed()["requirements"]["witnesses"])
        self.assertIsNone(observed()["requirement_items"][0]["witnesses"])

    def test_only_current_visible_unambiguous_plan_rows(self):
        self.spec["requirements"][0].update(source="spec", checks=["C1", "C2"])
        self.spec["requirements"][1].update(source="requirements")
        row = "| R1 | spec | C2, C1 | 时钟与复位 |\n"
        text = ("# 验证方案\n" + row + "| R2 | spec | C2 | 来源不符 |\n"
                "| R2 | requirements | C1 | 检查不符 |\n")

        def items(content, files):
            def read(path, limit):
                self.assertEqual(path, "runs/run-real/documents/验证方案.md")
                return content.encode()[:limit]
            return quality.collect(self.state, self.spec, read, server.public_path, files)["requirement_items"]

        plan = dict(path="documents/验证方案.md", sha=hashlib.sha256(text.encode()).hexdigest())
        self.assertIsNone(items(text, [])[0]["description"])
        first, second = items(text, [plan])
        self.assertEqual((first["plan_line"], first["description"]), (2, "时钟与复位"))
        self.assertIsNone(second["description"])
        self.assertIsNone(items(text + "changed", [plan])[0]["description"])
        plan["sha"] = hashlib.sha256((text + row).encode()).hexdigest()
        self.assertIsNone(items(text + row, [plan])[0]["plan_line"])

    def test_original_location_and_public_decisions_only(self):
        loc = dict(path="engineering/verification/tb.sv", line=812, column=7, rationale="private")
        issue = dict(group="3.5", resolved=True, target=dict(location=loc, config="base"),
                     dispatches=["3.2-a10", "private"], history=[
                         dict(status="disputed", attempt=1, verdict="private"),
                         dict(progress=False, before="private"),
                         dict(status="confirmed", attempt=2, verdict="verification", votes=["private"])])
        self.state["issues"] = {"ISSUE-1": issue}

        def item():
            return quality.collect(self.state, self.spec, None, server.public_path)["issues"]["items"][0]

        self.assertEqual(item()["location"], dict(path=loc["path"], line=812, column=7))
        self.assertEqual(item()["dispatches"], ["3.2-a10"])
        self.assertEqual(item()["history"], [
            dict(status="disputed", attempt=1, verdict=None, split=False),
            dict(status="confirmed", attempt=2, verdict="verification", split=False)])
        self.assertNotIn("private", json.dumps(item()))
        loc["path"] = "feedback/3.2-a10-repair.json"
        self.assertIsNone(item()["location"])
        loc["path"] = "docs/验证方案.md"
        self.assertEqual(item()["location"]["path"], "documents/验证方案.md")
        loc["line"] = True
        self.assertIsNone(item()["location"])

    def test_unlocked_reviews_and_raw_remarks_are_private(self):
        task = dict(role="result-2", status="DONE", model_audit=dict(
            actual_model="example", expected_model="example", source="gateway_https_responses", status="confirmed"),
            record=dict(packet=dict(review=dict(rationale="secret"))))
        self.state["tasks"].update({"3.5.r2": task, "3.5": dict(status="RUNNING")})
        self.state["decisions"] = [dict(stage="3.5", action="advance", minority=["result-2"], valid_votes=[
            dict(role="result-2", verdict="verification", scores=dict(reasoning=2, evidence=1, traceability=2))])]
        self.state["issues"] = {"ISSUE-1": dict(group="3.5", resolved=True, history=[
            dict(status="rejected", minority=["result-2"], rationale="secret")], check_ids=["C2"])}
        self.assertEqual(quality.collect(self.state, self.spec, None)["review"]["votes"], [])
        self.state["tasks"]["3.5"]["status"] = "DONE"
        result = quality.collect(self.state, self.spec, None)
        vote, = result["review"]["votes"]
        self.assertEqual((vote["score"], vote["model"], vote["minority"]), (5, "example", True))
        self.assertTrue(result["issues"]["items"][0]["split"])
        self.assertEqual(result["issues"]["closed"], 1)
        self.assertNotIn("secret", json.dumps(result))
        task["model_audit"]["status"] = "unverified"
        self.assertIsNone(quality.collect(self.state, self.spec, None)["review"]["votes"][0]["model"])

    def test_dual_waiting_diagnosis_does_not_reuse_previous_decision_or_private_data(self):
        self.state.update(flow="dual", decisions=[dict(stage="3.5", action="repair", verdict="design")],
                          issues={"ISSUE-1": dict(group="3.5", check_ids=["blocked:3.1", "private text"],
                                                   history=[dict(status="confirmed", attempt=1, verdict="design",
                                                                 diagnosis=dict(rationale="private"))])})
        self.state["tasks"].update({"3.5.check": dict(status="DONE", attempt=2),
                                    "3.5": dict(status="WAITING", attempt=2)})
        result = quality.collect(self.state, self.spec, None)
        report = result["review"]
        self.assertIsNone(report["action"])
        self.assertIsNone(report["verdict"])
        self.assertEqual(report["diagnosis"]["repairs"], 1)
        self.assertEqual(report["diagnosis"]["status"], "WAITING")
        self.assertEqual(result["issues"]["items"][0]["checks"], ["blocked:3.1"])
        self.assertNotIn("private", json.dumps(result))


class QualityServerTests(unittest.TestCase):
    setUp = test_server.MonitorTests.setUp
    request = test_server.MonitorTests.request
    get = test_server.MonitorTests.get

    def test_dual_diagnosis_tracks_dispatches_without_votes(self):
        self.backend.fail_rounds = 1
        self.controller.run(100, until_stage='2', flow='dual')
        test_server.MonitorTests.through(self, '3.5.check')
        pending = self.get('/api/quality')['review']
        self.assertIsNone(pending['action'])
        self.assertEqual(pending['diagnosis']['job'], '3.5.check-a1')
        self.assertEqual(pending['diagnosis']['decisions'], 0)
        self.controller.run(1)
        retry = self.get('/api/quality')['review']
        self.assertIsNone(retry['diagnosis']['job'])
        self.assertIsNone(retry['action'])
        self.assertEqual(retry['diagnosis']['repairs'], 1)
        self.controller.run(100)
        result = self.get('/api/quality')
        report = result['review']
        self.assertEqual(result['acceptance'], 'PASS')
        self.assertEqual(report['votes'], [])
        self.assertIsNone(report['approved'])
        self.assertEqual(report['action'], 'advance')
        self.assertEqual(report['diagnosis'], dict(job='3.5.check-a2', status='DONE', decisions=2, repairs=1, revisions=0))
        jobs = {row['id'] for row in self.get('/api/interactions')['items']}
        self.assertIn(report['diagnosis']['job'], jobs)
        issue, = result['issues']['items']
        self.assertEqual(issue['dispatches'], ['3.1-a2'])
        self.assertTrue(issue['closed'])
        self.assertEqual([h['status'] for h in issue['history']], ['confirmed', 'verified'])
        self.assertNotIn('rationale', json.dumps(result))

    def test_initial_and_frozen_results(self):
        empty = self.get("/api/quality")
        self.assertIsNone(empty["run_id"])
        self.assertIsNone(empty["checks"]["total"])
        self.assertIsNone(empty["issues"]["total"])
        self.assertEqual(empty["requirement_items"], [])
        self.controller.run(100)
        before = self.controller.state_path.read_bytes()
        q = self.get("/api/quality")
        self.assertEqual(q["run_id"], self.controller.state["run_id"])
        self.assertEqual(q["acceptance"], "PASS")
        self.assertEqual(q["requirements"]["passed"], q["requirements"]["total"])
        self.assertEqual(len(q["requirement_items"]), q["requirements"]["total"])
        self.assertTrue(all(row["passed"] for row in q["requirement_items"]))
        self.assertGreater(q["checks"]["passed"], 0)
        self.assertEqual(q["review"]["approved"], 3)
        self.assertEqual(q["issues"]["open"], 0)
        self.assertEqual(before, self.controller.state_path.read_bytes())
