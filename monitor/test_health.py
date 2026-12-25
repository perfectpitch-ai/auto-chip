"""进展、当前作业写入信号与应用层重试的独立口径。"""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

import health


def at(second):
    return f"2026-01-01T00:00:{second:02d}+00:00"


class HealthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name)
        self.state = dict(run_id="run-test", status="RUNNING", tasks={}, events=[],
                          baseline={"configs": {"project": {"max_agent_calls": 55}}},
                          counters={"steps": 1, "agent_calls": 1})
        self.events("run_started", "task_started:1", "task_boundary:1")

    def events(self, *names):
        rows = self.state["events"]
        for name in names:
            rows.append(dict(event=name, at=at(len(rows))))

    def write(self, name, data):
        path = self.block / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(data))
        return path

    def task(self, key, kind="agent"):
        self.state["tasks"][key] = dict(kind=kind, attempt=2, status="RUNNING")
        self.events("task_started:" + key)

    def test_empty_paused_and_ready(self):
        empty = health.collect({"status": "NOT_STARTED"}, self.block)
        self.assertEqual((empty["phase"], empty["agent_calls"], empty["last_signal_at"]), ("idle", None, None))
        self.task("2.1")
        self.events("paused")
        self.state["status"] = "PAUSED"
        paused = health.collect(self.state, self.block)
        self.assertEqual((paused["since"], paused["active"]), (at(4), []))
        self.events("human_resolution", "resumed")
        self.state["status"] = "READY"
        ready = health.collect(self.state, self.block)
        self.assertEqual((ready["since"], ready["human_waits"], ready["active"]), (at(6), 0, []))

    def test_parallel_tasks_and_last_signal_are_not_progress(self):
        self.task("2.1")
        self.task("2.2")
        self.write("state/jobs/agent/run-test-2.1-1.json", dict(state="TIMEOUT", finished_at=at(9)))
        running = self.write("state/jobs/agent/run-test-2.1-2.json",
                             dict(state="RUNNING", started_at=at(5), request="private-request"))
        log = running.with_suffix(".stdout")
        log.write_text("private-message")
        os.utime(log, (1767225608, 1767225608))
        other = self.write("state/jobs/agent/run-test-2.2-2.json", dict(state="QUEUED", created_at=at(6)))
        view = health.collect(self.state, self.block)
        self.assertEqual(view["phase"], "running")
        self.assertEqual([t["phase"] for t in view["active"]], ["running", "queued"])
        self.assertEqual((view["since"], view["last_progress_at"], view["last_signal_at"]), (at(3), at(2), at(8)))
        self.assertNotIn("private-", json.dumps(view))
        self.assertEqual(health.collect(self.state, self.block), view)
        self.write(other, dict(state="TIMEOUT", finished_at=at(10)))
        self.assertEqual(health.collect(self.state, self.block)["phase"], "timeout")

    def test_job_symlink_and_stale_logs_are_ignored(self):
        self.task("2.3.judge")
        previous = self.write("state/jobs/agent/run-test-2.3.judge-1.json", dict(state="FAILED", finished_at=at(9)))
        previous.with_name("run-test-2.3.judge-2.json").symlink_to(previous)
        view = health.collect(self.state, self.block)
        self.assertIsNone(view["last_signal_at"])
        self.assertEqual(view["phase"], "running")

    def test_eda_slurm_and_incremental_seeds(self):
        self.task("3.4", "eda")
        self.state.update(seed_extension=dict(config="default", seeds=[2]), additional_seeds={"default": [2]})
        plan = dict(regression_matrix=[dict(config="default", seeds=[1])])
        self.write("state/jobs/eda/run-test-3.4-a2-simulate-default-1.json", dict(state="TIMEOUT", finished_at=at(7)))
        path = "state/jobs/eda/run-test-3.4-a2-simulate-default-2.json"
        self.write(path, dict(state="CREATING", runtime="singularity", created_at=at(4)))
        self.assertEqual(health.collect(self.state, self.block, plan)["phase"], "starting")
        self.write(path, dict(state="RUNNING", slurm_id="321", started_at=at(5)))
        view = health.collect(self.state, self.block, plan)
        self.assertEqual((view["phase"], view["active"][0]["job_id"], view["last_signal_at"]),
                         ("running", "321", at(5)))
        self.write(path, dict(state="EXITED", exit_code=2, finished_at=at(9)))
        self.assertEqual(health.collect(self.state, self.block, plan)["phase"], "error")

    def test_verified_retry_vs_repair_and_supplemental_allocation(self):
        self.task("2.5.r1", "review")
        self.events("human_required")
        self.state["status"] = "NEEDS_HUMAN"
        self.state["tasks"]["2.5.r1"]["status"] = "WAITING"
        self.state["wait"] = dict(task_id="2.5.r1", category="review_execution", reason="private-cause")
        data = json.dumps(self.state).encode()
        digest = hashlib.sha256(data).hexdigest()
        self.write(f"history/objects/sha256/{digest[:2]}/{digest}", self.state)
        self.write("state/checkpoints/00000005.json", dict(run_id="run-test", state_hash=digest))
        self.events("task_boundary:2.5.r1")
        wait = health.collect(self.state, self.block)
        self.assertEqual((wait["phase"], wait["since"], wait["retries"]), ("human", at(4), 0))
        self.events("human_resolution", "resumed", "task_started:2.5.r1", "task_boundary:2.5.r1",
                    "task_started:2.5.r1", "task_boundary:2.5.r1", "supplemental_review_allocation")
        self.state["events"][-1].update(run_id="run-test", original_max_agent_calls=55, effective_max_agent_calls=56)
        self.state["status"] = "COMPLETE"
        view = health.collect(self.state, self.block)
        self.assertEqual((view["human_waits"], view["retries"], view["agent_limit"]), (1, 1, 56))
        self.assertNotIn("private-", json.dumps(view))

    def test_unknown_retry_count_without_checkpoint(self):
        self.events("human_required", "human_resolution", "resumed", "task_started:1")
        self.assertIsNone(health.collect(self.state, self.block)["retries"])
