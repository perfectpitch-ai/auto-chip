"""Trusted adapter boundary tests without launching model or EDA containers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from plugins import runtime_worker as worker, bundle, catalog
from capabilities.agents import agent_auth, agent_runner
from capabilities import artifacts as a
from capabilities.eda import eda_runner
from engine.scheduler import Workflow
from engine.authorization import check_workspace


def fake_docker():
    """A temporary docker executable. Exercise native process boundaries without real tools."""
    import test_harness as fixtures

    command = sys.argv[1]
    name = sys.argv[3] if command == "create" else sys.argv[-1]
    block = Path(os.environ["HARNESS_BASE_BLOCK"])
    path = Path(os.environ["HOME"])/name
    if command == "create":
        assert not path.exists() and os.environ["HARNESS_TEST_API_KEY"] not in repr(sys.argv)
        mounts = {}
        for arg in sys.argv:
            if arg.startswith("type=bind,"):
                source, target = arg.split(",")[1:3]
                mounts[target[4:]] = source[4:]
        a.write_json(path, dict(Id=name, State=dict(Status="created"), mounts=mounts))
        print(name)
    elif command == "inspect":
        if not path.exists():
            sys.exit(1)
        print(json.dumps([a.read_json(path)]))
    elif command == "logs":
        print(json.dumps(dict(type="thread.started", thread_id=name)))
    elif command == "start":
        info = a.read_json(path)
        paths = {k: Path(v) for k, v in info["mounts"].items()}
        state = a.read_json(block/"state/state.json")
        backend = fixtures.SyntheticBackend()
        if "/input" in paths:
            assert sys.stdin.readline().strip() == os.environ["HARNESS_TEST_API_KEY"]
            task = state["tasks"][a.read_json(paths["/input"]/"task.json")["id"]]
            with patch.object(fixtures, "prepare", return_value=(paths["/input"].parent, paths["/outbox"])):
                packet, _ = backend.agent(block, FRAMEWORK, state, task)
            if task["id"] in ("3.1", "3.2"):
                design = task["id"] == "3.1"
                args = ["send", "sample at rising edge"] if design else ["wait", "--after", "0"]
                reply = json.loads(subprocess.check_output(
                    [sys.executable, "-B", str(paths["/input"]/"collab.py"), *args, "--timeout", "12"],
                    timeout=15))
                if design:
                    assert reply["n"] == 1 and reply["ok"]
                else:
                    assert reply["events"][0]["text"] == "sample at rising edge"
                side = "design" if design else "verification"
                sync = paths["/outbox"]/"contracts"/(side+"-sync.json")
                a.write_json(sync, dict(a.read_json(sync), seen_seq=reply["seq"]))
            a.write_json(paths["/outbox"]/"submission.json", packet)
        else:
            tool = a.read_json(paths["/job"]/"job.json")["tool"]
            task = state["tasks"]["3.3" if tool in ("build", "verification_selftest") else "3.4"]
            aggregate, _ = backend.eda(block, FRAMEWORK, state, task)
            result = next(row["result"] for row in aggregate["reports"] if row["tool"] == tool)
            a.write_json(paths["/work"]/"result.json", result)
            for log in ("tool.stdout.log", "tool.stderr.log", "coverage.log", "tool.log"):
                (paths["/work"]/log).write_text("synthetic evidence")
        info["State"] = dict(Status="exited", ExitCode=0)
        a.write_json(path, info)
    elif command != "wait":
        sys.exit(1)


class WorkerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.owner = Path(temp.name).resolve()
        self.block = self.owner/"unit"
        self.agents = a.read_config(FRAMEWORK/"config/agents.yaml")
        self.agents.update(auth_mode="api_key", api_key_env="HARNESS_TEST_API_KEY",
                           model="fixture", allow_secret_mount=True, timeout_seconds=30)
        configs = dict(agents=self.agents, project=dict(max_submission_bytes=1000, max_evidence_bytes=10000))
        self.state = dict(run_id="run-one", epoch=1, sessions={}, artifacts={}, tasks={},
                          baseline=dict(configs=configs), flow="classic")
        env = patch.dict(os.environ, HARNESS_BASE_BLOCK=str(self.block), HARNESS_BASE_OWNER=str(self.owner),
                         HARNESS_TEST_API_KEY="fixture-agent-credential", GEMINI_API_KEY="fixture-review")
        env.start()
        self.addCleanup(env.stop)

    @unittest.skipIf(os.getuid() == 0, "Production Docker profiles reject root")
    def test_cli_reopens_base_and_completes_collab_with_fake_docker(self):
        tool = self.owner/"docker"
        tool.write_text('#!/bin/sh\nexec "$PYTHON" -B -c "from test_base_worker import fake_docker; fake_docker()" "$@"\n')
        tool.chmod(0o700)
        secret = "fixture-agent-credential"
        env = dict(PATH=str(self.owner), HOME=str(self.owner), PYTHON=sys.executable,
                   PYTHONPATH=os.pathsep.join([str(FRAMEWORK/"tests"), str(Path(yaml.__file__).resolve().parents[1])]),
                   HARNESS_TEST_API_KEY=secret)

        def invoke(cmd, *args):
            result = subprocess.run([sys.executable, "-B", "harness.py", cmd, "--block", str(self.block), *args],
                                    cwd=FRAMEWORK, env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)

        invoke("init", "--name", "synthetic", "--flow", "collab")
        (self.block/"inputs/BlockSPEC.md").write_text("SPEC-001 合成控制测试。")
        config = self.block/"config"
        workflow = config/"workflow.yaml"
        a.write_config(workflow, dict(a.read_config(workflow), paired_reviews=False))
        project = a.read_config(config/"project.yaml")
        a.write_config(config/"project.yaml", dict(project, max_agent_calls=20, max_storage_bytes=100_000_000))
        image = "fixture@sha256:" + "a"*64
        a.write_config(config/"agents.yaml", dict(self.agents, image=image, network="fixture", network_reviewed=True))
        tools = a.read_config(config/"tools.yaml")
        for item in tools["tools"].values():
            if item["enabled"]:
                item.update(command=["synthetic"], timeout_seconds=30)
        a.write_config(config/"tools.yaml", dict(tools, image=image))
        invoke("run", "--max-steps", "1")
        self.assertEqual(invoke("run", "--max-steps", "30")["status"], "COMPLETE")
        self.assertTrue((self.block/"state/base/current.json").is_file())
        indexed = invoke("evidence", "--tool", "simulate", "--kind", "log", "--verify")
        self.assertGreater(indexed["verified"], 0)
        self.assertTrue(indexed["current"])
        self.assertEqual(invoke("evidence", "--tool", "simulate", "--kind", "log", "--verify", "--rebuild"),
                         indexed)
        state = a.read_json(self.block/"state/state.json")
        events = state["collab"]["workspace"]["events"]
        self.assertEqual([(e["side"], e["text"]) for e in events], [("design", "sample at rising edge")])
        self.assertEqual(state["collab"]["messages"][0]["verification"]["seen_seq"], 1)
        for kind in ("agent", "eda"):
            jobs = list((self.block/"state/jobs"/kind).glob("*.json"))
            self.assertEqual(len(jobs), 4)
            self.assertTrue(all(a.read_json(path)["exit_code"] == 0 for path in jobs))
        self.assertFalse(any(secret.encode() in p.read_bytes() for p in self.block.rglob("*") if p.is_file()))

    def begin(self, name):
        task = Workflow("classic").tasks[name]
        task.update(role=task["role_base"]+"-e1", status="RUNNING", attempt=2, basis_hash="a"*64)
        if agent_runner.independent(task):
            task["role"] += "-a2"
        self.state["tasks"][name] = task
        a.write_json(self.block/"state/state.json", self.state)
        if task["kind"] != "eda":
            self.base = a.task_workspace(self.block, task)
            for name in ("outbox", "work", "input"):
                (self.base/name).mkdir(parents=True)
            self.source = self.base/"input/task.json"
            a.write_json(self.source, task)
        return task

    def request(self, task, kind, slot, payload):
        key = dict(run_id="run-one", epoch=1, task_id=task["id"], attempt=2, slot=slot)
        spec = dict(key=key, capability=kind+".run@1", basis_hash=task["basis_hash"],
                    profile=kind+"@1", input_ref="b"*64)
        if kind == "agent":
            mounts = {"input": self.base/"input"}
        else:
            base = eda_runner.workspace(self.block, self.state, task)
            mounts = {"job": base/slot/"job", "source": base/"source"}
        rows = [dict(area=area, name=name, ref=a.digest(data))
                for area, name, data in bundle.files(self.block, mounts)]
        return dict(spec=spec, bundle=dict(files=rows), payload=payload)

    def execute(self, task, kind, slot, payload, files):
        self.assertTrue(list(files))
        self.assertEqual(set(payload), {"input_sha256"})
        self.assertNotIn("fixture-agent-credential", repr(payload))
        self.last = self.request(task, kind, slot, payload)
        return worker.dispatch(kind, self.last)

    def test_agent_rebuilds_session_mounts_and_credentials(self):
        task = self.begin("1")

        def container(config, path, mounts, command, timeout, env, *, api_key):
            self.assertEqual(api_key, "fixture-agent-credential")
            self.assertNotIn(api_key, repr((config, mounts, command, env)))
            self.assertEqual([(dst, ro) for _, dst, ro in mounts],
                             [("/input", True), ("/work", False), ("/outbox", False), ("/codex", False)])
            self.assertEqual(path, self.block/"state/jobs/agent/run-one-1-2.json")
            a.atomic_write(path.with_suffix(".stdout"), '{"type":"thread.started","thread_id":"fixture-1"}')
            a.write_json(self.base/"outbox/submission.json", {"done": True})
            return {"exit_code": 0}

        with patch("capabilities.runtime.current", return_value=self), \
                patch.object(agent_runner, "prepare", return_value=(self.base, self.base/"outbox")), \
                patch.object(agent_runner, "_preflight", return_value=([], "local-only")), \
                patch.object(agent_runner, "execute", side_effect=container):
            packet, _ = agent_runner.run(self.block, FRAMEWORK, self.state, task, owner=self.owner, authorize=check_workspace)
        self.assertTrue(packet["done"])
        self.assertEqual(list(self.state["sessions"].values()), ["fixture-1"])

    def test_nonisolated_agent_is_reauthorized_before_preflight_and_worker_credentials(self):
        task = self.begin("1")
        task['sources'].append('engineering/design:*')
        a.write_json(self.block/'state/state.json', self.state)
        req = self.request(task, 'agent', 'agent', dict(input_sha256=a.digest(self.source.read_bytes())))
        with patch.object(agent_runner, '_preflight') as preflight, patch.object(agent_auth, 'credential') as credential:
            with self.assertRaisesRegex(a.NeedsHuman, '本侧授权'):
                agent_runner.run(self.block, FRAMEWORK, self.state, task, authorize=check_workspace)
            with self.assertRaisesRegex(a.NeedsHuman, '本侧授权'):
                worker.dispatch('agent', req)
            preflight.assert_not_called()
            credential.assert_not_called()

    def test_worker_uses_parent_credentials_for_selected_reviewer(self):
        a.write_config(self.owner/"config/cli.yaml", a.read_config(FRAMEWORK/"config/cli.ppaibb-gemini.yaml.example"))
        self.agents.update(runtime="singularity")
        agent_auth.apply_cli_config(self.owner, self.agents)
        task = self.begin("2.4.r3")
        req = self.request(task, "agent", "agent", dict(input_sha256=a.digest(self.source.read_bytes())))
        with patch.object(agent_runner, "require_probe") as proof, patch.object(agent_runner, "execute") as launch:
            worker.dispatch("agent", req)
            proof.assert_called_once_with(self.owner, FRAMEWORK, self.agents)
            self.assertEqual(launch.call_args.kwargs["api_key"], "fixture-review")
            self.assertEqual(launch.call_args.args[0]["model"], "gemini-4-neon")
            self.assertEqual(launch.call_args.args[0]["reviewer_wire_api"], "chat_completions")
            self.assertNotIn("resume", launch.call_args.args[3])

    def test_relative_auth_file_is_resolved_from_cli_directory(self):
        self.agents.update(auth_mode="auth_file", auth_file="fixture.json", api_key_env=None)
        a.write_json(self.owner/"fixture.json", {"fixture": True})
        task = self.begin("1")
        req = self.request(task, "agent", "agent", dict(input_sha256=a.digest(self.source.read_bytes())))
        with patch.dict(os.environ, HARNESS_BASE_CWD=str(self.owner)), patch.object(agent_runner, "execute") as launch:
            worker.dispatch("agent", req)
            self.assertIsNone(launch.call_args.kwargs["api_key"])
            mounts = launch.call_args.args[2]
            home = next(src for src, dst, _ in mounts if dst == "/codex")
            self.assertEqual(a.read_json(home/"auth.json"), {"fixture": True})

    def test_worker_rejects_extra_parameters_stale_tasks_and_changed_input(self):
        task = self.begin("1")
        payload = dict(input_sha256=a.digest(self.source.read_bytes()))
        req = self.request(task, "agent", "agent", payload)
        with patch.object(agent_runner, "execute") as launch:
            with self.assertRaises(a.HarnessError):
                worker.dispatch("agent", dict(req, payload=dict(payload, command=["unexpected"])))
            with self.assertRaises(a.HarnessError):
                worker.dispatch("agent", dict(req, spec=dict(req["spec"], basis_hash="c"*64)))
            (self.base/"input/AGENTS.md").write_text("unexpected extra instructions")
            with self.assertRaisesRegex(a.HarnessError, "只读输入区"):
                worker.dispatch("agent", req)
            a.write_json(self.source, dict(task, role="another"))
            with self.assertRaises(a.HarnessError):
                worker.dispatch("agent", req)
            launch.assert_not_called()
        result = subprocess.run([sys.executable, "-B", "-m", "plugins.runtime_worker", "agent"],
                                cwd=FRAMEWORK, capture_output=True, text=True, input=json.dumps(req), check=True)
        self.assertEqual(set(json.loads(result.stdout)), {"worker_error"})
        self.assertNotIn("fixture-agent-credential", result.stdout + result.stderr)

    @unittest.skipUnless('dc' in catalog.names(FRAMEWORK), 'optional DC bundle absent')
    def test_static_plugin_crosses_the_worker_boundary_only_with_matching_frozen_files(self):
        cfg = self.state['baseline']['configs']
        cfg.update(workflow={}, tools=dict(tools={
            'simulate': dict(enabled=True, command=['simulation'], timeout_seconds=1),
            'coverage': dict(enabled=True, command=['coverage'], timeout_seconds=1),
            'check_synthesis': dict(enabled=True, command=[], timeout_seconds=10, plugin='dc')}))
        catalog.bind(cfg, FRAMEWORK)
        plan = dict(required_tools=list(cfg['tools']['tools']), coverage_targets=[])
        sha = a.Store(self.block).put(json.dumps(plan))
        self.state['artifacts']['contracts/acceptance.json'] = {'sha256': sha}
        task = self.begin('3.4')
        base = eda_runner.workspace(self.block, self.state, task)
        job = base/'check_synthesis/job'
        with patch('capabilities.runtime.current', return_value=self), \
                patch.object(eda_runner, 'preflight', return_value=[]), \
                patch.object(eda_runner, 'allowed_sources', return_value={}), \
                patch.object(eda_runner, 'collect_tool', return_value=(dict(status='PASS'), {})), \
                patch.object(eda_runner, 'execute', return_value={'exit_code':0}) as launch:
            aggregate, _ = eda_runner.run(self.block, FRAMEWORK, self.state, task)
            self.assertEqual(aggregate['status'], 'PASS', aggregate)
            self.assertEqual(launch.call_count, 3)
            self.assertIn((job, '/job', True), launch.call_args.args[2])
            self.assertEqual(a.read_json(job/'job.json')['plugin_sha256'], cfg['plugin_pins']['dc'])
            self.assertFalse((base/'simulate/job/plugin').exists())
            self.assertEqual({r['name'] for r in self.last['bundle']['files']},
                             {'job.json', 'plugin/adapter.py', 'plugin/synth.tcl'})
            (job/'plugin/synth.tcl').write_text('tampered')
            with self.assertRaises(a.HarnessError):
                worker.dispatch('eda', self.last)
            # A rewritten bundle digest alone cannot override the selected release.
            refreshed = self.request(task, 'eda', 'check_synthesis', self.last['payload'])
            with self.assertRaisesRegex(a.HarnessError, '插件执行文件'):
                worker.dispatch('eda', refreshed)
            self.assertEqual(launch.call_count, 3)

    def test_eda_seed_extension_only_mounts_matching_simulation(self):
        tools = {t: dict(enabled=True, timeout_seconds=10, command=["python3", "/adapters/vcs_adapter.py"])
                 for t in ("simulate", "coverage")}
        self.state["baseline"]["configs"]["tools"] = dict(tools=tools)
        acceptance = dict(required_tools=list(tools), regression_matrix=[dict(config="c", seeds=[1])],
                          coverage_targets=[dict(config="c", kind=k) for k in ("code", "functional")])
        sha = a.Store(self.block).put(json.dumps(acceptance))
        self.state["artifacts"]["contracts/acceptance.json"] = {"sha256":sha}
        self.state.update(seed_extension=dict(config="c", seeds=[2]), additional_seeds={"c":[2]})
        task = self.begin("3.4")
        result = dict(status="PASS", config="c", seed=2, stimulus_sha256="d"*64)
        with patch("capabilities.runtime.current", return_value=self), \
                patch.object(eda_runner, "preflight", return_value=[]), \
                patch.object(eda_runner, "allowed_sources", return_value={}), \
                patch.object(eda_runner, "collect_tool", return_value=(result, {})), \
                patch.object(eda_runner, "execute", return_value={"exit_code":0}) as launch:
            aggregate, _ = eda_runner.run(self.block, FRAMEWORK, self.state, task, combinations=[("c", 2)])
            self.assertEqual(aggregate["status"], "PASS", aggregate)
            self.assertEqual(launch.call_count, 2)
            _, path, mounts, command, timeout, _ = launch.call_args.args
            self.assertEqual(path.name, "run-one-3.4-a2-coverage-c-2.json")
            self.assertEqual(command, ["python3", "/harness-tools/tool_driver.py"])
            self.assertEqual(timeout, 40)
            base = eda_runner.workspace(self.block, self.state, task)
            self.assertIn((base/"simulate-c-2/work", "/upstream/simulate", True), mounts)
            job = base/"coverage-c-2/job/job.json"
            a.write_json(job, dict(a.read_json(job), command=["unapproved"]))
            self.last["payload"]["input_sha256"] = a.digest(job.read_bytes())
            with self.assertRaises(a.HarnessError):
                worker.dispatch("eda", self.last)
            self.last["spec"]["key"]["slot"] = "coverage-c-1"
            with self.assertRaisesRegex(a.HarnessError, "矩阵"):
                worker.dispatch("eda", self.last)
            self.assertEqual(launch.call_count, 2)
