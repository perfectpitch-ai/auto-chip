"""只使用合成凭据、内存网关和临时作业，不连接模型、启动容器或宣称部署已验收。"""
from contextlib import nullcontext
from email.message import Message
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capabilities.agents import agent_auth, agent_probe, agent_runner, model_proxy
from capabilities.artifacts import HarnessError, NeedsHuman, atomic_write, configs, read_config, read_json, task_key, write_config, write_json
from engine.controller import Controller, definitions
from engine.authorization import check_workspace
from test_harness import SyntheticBackend

KEY = "offline-routing-test-only"
GEMINI_KEY = "offline-separate-test-only"
NAMES = ["vendor-A/v1", "model-B.2", "model-C-3"]


def fake_probe(config, path, mounts, command, timeout, env, *, isolation_probe):
    """模拟两份可核对的作业收据。只用于测试校验器和调度路径。"""
    spec = json.loads(command[-1])
    if not isolation_probe or spec["variable"] not in os.environ or env != {"CODEX_HOME": "/codex"}:
        raise AssertionError("探针环境不符合约定")
    if any(not Path(p).is_file() for p in spec["forbidden"].values()):
        raise AssertionError("缺少负向标记")
    for local, dst, ro in mounts:
        if not ro:
            (local / spec["marker"]).write_text(spec["role"])
    write_json(path, dict(state="EXITED", exit_code=0))
    atomic_write(path.with_suffix(".stdout"), "BOUNDARY_PROBE_PASS %s %s\n" % (spec["marker"], spec["role"]))


class RoutingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name).resolve() / "block"
        self.controller = Controller(self.block, ROOT)
        self.controller.initialize("offline", flow="classic")
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 synthetic.")
        self.cli = self.block / "config/cli.yaml"
        self.private = dict(cli="codex", api_base_url="https://offline.example.invalid", api_key=KEY,
                            model="author", reviewer_models=NAMES)
        write_config(self.cli, self.private)
        self.directory = self.block / "state/probes/agent"
        self.config = dict(configs(self.block)["agents"], runtime="singularity", timeout_seconds=30)
        self.state = dict(run_id="offline", flow="classic", epoch=0, sessions={},
                          tasks=definitions("classic"), artifacts={},
                          baseline=dict(configs=dict(agents=self.config, project=dict(max_submission_bytes=512))))
        self.calls = []

    def test_private_config_and_recheck_on_dispatch(self):
        self.assertEqual(self.config["reviewer_models"], NAMES)
        self.assertNotIn(KEY, json.dumps(self.config))
        self.assertEqual(agent_auth.credential(self.config, block=self.block), KEY)
        for models in (None, "xyz", [], NAMES[:2], NAMES+["extra"], ["x", "X", "z"],
                       ["ok", "with spaces", "z"], ["a", "--flag", "z"], ["a", "b", 3], ["a", "b", KEY]):
            with self.subTest(models=models), self.assertRaises(HarnessError) as exc:
                write_config(self.cli, dict(self.private, reviewer_models=models))
                configs(self.block)
            self.assertNotIn(KEY, str(exc.exception))
        for change in (dict(self.private, reviewer_models=NAMES[::-1]),
                       {k: v for k, v in self.private.items() if k != "reviewer_models"}):
            write_config(self.cli, change)
            with self.assertRaises(ValueError):
                agent_auth.credential(self.config, block=self.block)
        self.assertTrue(any("Fastone" in x for x in agent_runner.preflight(
            dict(self.config, runtime="docker"), agent=True, block=self.block)))

    def test_only_three_review_gates_are_routed(self):
        count = 0
        for task in self.state["tasks"].values():
            effective = agent_runner.task_config(self.config, task)
            if task["kind"] == "review":
                count += 1
                self.assertEqual(effective["model"], NAMES[int(task["id"][-1])-1])
            else:
                self.assertEqual(effective["model"], "author")
        self.assertEqual(count, 9)

    def test_classic_rejects_two_models_before_dispatch_or_rebase(self):
        self.controller.start()
        baseline = self.controller.state["baseline"]["hash"]
        write_config(self.cli, dict(self.private, reviewer_models=["gpt-a", "gemini-b"]))
        with self.assertRaisesRegex(NeedsHuman, "reviewer_models"):
            self.controller.resume(accept_changes=True)
        self.assertEqual(self.controller.state["baseline"]["hash"], baseline)
        config = configs(self.block)["agents"]
        for seat in ("2.4.r1", "2.5.r2", "3.5.r3"):
            with self.subTest(seat=seat), self.assertRaisesRegex(NeedsHuman, "reviewer_models"):
                agent_runner.task_config(config, self.state["tasks"][seat])

    def personal_home(self):
        env = patch.dict(os.environ, HOME=str(self.block.parent), clear=True)
        env.start()
        self.addCleanup(env.stop)
        home = Path.home() / ".config/auto-chip"
        home.mkdir(parents=True, mode=0o700)
        return home

    def inline_ppaibb_profile(self):
        profile = read_config(ROOT / "config/cli.ppaibb-gemini.yaml.example")
        profile.pop("api_key_source")
        return dict(profile, api_key=KEY)

    def test_ppaibb_profile_routes_and_verifies_one_gemini_per_gate(self):
        home = self.personal_home()
        block = self.block.parent / "new"
        # 隔离 HOME 后，子进程仍需能导入测试解释器所用的 PyYAML。
        env = dict(os.environ, PYTHONPATH=str(Path(yaml.__file__).resolve().parents[1]))
        result = subprocess.run([sys.executable, "-B", str(ROOT / "harness.py"), "init",
                                 "--block", str(block), "--name", "new", "--assured",
                                 "--cli-profile", "ppaibb-gemini"], env=env, check=True, capture_output=True)
        self.assertEqual(json.loads(result.stdout)["status"], "INITIALIZED_NOT_READY")
        path = block / "config/cli.yaml"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        profile = read_config(path)
        self.assertIsNone(profile["api_key"])
        self.assertEqual(profile["api_key_source"], "ppaibb_personal")
        self.assertEqual(profile["api_base_url"], "https://ppaibb.space/v1")
        self.assertEqual(configs(block)["agents"]["api_key_source"], "ppaibb_personal")
        atomic_write(home / "ppaibb-api-key", KEY)
        atomic_write(home / "gemini-api-key", GEMINI_KEY)
        write_config(self.cli, profile)
        self.controller.start()
        self.config.update(configs(self.block)["agents"], runtime="singularity", timeout_seconds=30)
        self.assertEqual(agent_auth.credential(self.config, block=self.block), KEY)
        models = ["openai.gpt-6.3-astra", "openai.gpt-6.2-sol", "gemini-4-neon"]
        responses = ["global." + models[0], "global." + models[1], models[2]]
        self.assertEqual(self.config["model"], models[0])
        self.assertEqual(self.config["reviewer_models"], models)
        self.assertEqual(self.config["reviewer_api_key_env"], {models[2]: "GEMINI_API_KEY"})
        self.prove()

        def gateway(config, *args, **kwargs):
            result = self.fake_agent(config, *args, **kwargs)
            result["model_audit"]["actual_model"] = responses[models.index(config["model"])]
            return result

        self.assertEqual(self.dispatch("1", backend=gateway)["requested_model"], models[0])
        for gate in ("2.4", "2.5", "3.5"):
            for i in (2, 0, 1):
                audit = self.dispatch(gate + ".r" + str(i+1), backend=gateway)
                self.assertEqual((audit["requested_model"], audit["expected_model"], audit["status"]),
                                 (models[i], responses[i], "confirmed"))
        responses[2] = "global.gemini-4-neon"
        with self.assertRaises(NeedsHuman):
            self.dispatch("3.5.r3", attempt=2, backend=gateway)
        self.assertEqual(self.state["tasks"]["3.5.r3"]["model_audit"]["status"], "unavailable")
        self.assertEqual(self.dispatch("3.5.r3", attempt=3)["requested_model"], models[2])
        for secret in (KEY, GEMINI_KEY):
            self.assertNotIn(secret, json.dumps(self.state))
            self.assertNotIn(secret, repr(self.calls))
            for artifact in self.block.rglob("*"):
                if artifact.is_file():
                    self.assertNotIn(secret.encode(), artifact.read_bytes(), str(artifact))

    def test_personal_ppaibb_key_is_lazy_scoped_and_rotatable(self):
        home = self.personal_home()
        profile = read_config(ROOT / "config/cli.ppaibb-gemini.yaml.example")
        write_config(self.cli, profile)
        with patch.object(agent_auth, "_personal_key", side_effect=AssertionError("配置读取不应加载密钥")):
            cfg = configs(self.block)["agents"]
        first, second, gemini = cfg["reviewer_models"]
        # 主凭据不读取环境变量。两种密钥可以独立缺失，不能互相替代。
        os.environ.update(OPENAI_API_KEY="unused-openai", PPAIBB_API_KEY="unused-ppaibb",
                          HARNESS_API_KEY="unused-harness")
        gemini_path = home / "gemini-api-key"
        atomic_write(gemini_path, GEMINI_KEY)
        for model in (None, first, second):
            with self.assertRaises(ValueError):
                agent_auth.credential(cfg, block=self.block, reviewer_model=model)
        errors = agent_runner.preflight(cfg, agent=True, block=self.block)
        self.assertTrue(any("ppaibb-api-key" in error for error in errors))
        with patch.object(agent_auth, "_personal_key", wraps=agent_auth._personal_key) as reader:
            self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=gemini), GEMINI_KEY)
            reader.assert_called_once_with("gemini-api-key", "GEMINI_API_KEY")
        gemini_path.unlink()
        path = home / "ppaibb-api-key"
        for suffix, mode in (("", 0o600), ("\n", 0o400), ("\r\n", 0o600)):
            value = KEY + "-" + str(len(suffix))
            atomic_write(path, value + suffix)
            path.chmod(mode)
            for model in (None, first, second):
                self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=model), value)
            with self.assertRaisesRegex(ValueError, "GEMINI_API_KEY"):
                agent_auth.credential(cfg, block=self.block, reviewer_model=gemini)
            self.assertEqual(configs(self.block)["agents"], cfg)
            self.assertNotIn(KEY, json.dumps(cfg))
        write_config(self.cli, self.inline_ppaibb_profile())
        with self.assertRaisesRegex(ValueError, "基线"):
            agent_auth.credential(cfg, block=self.block)
        inline = configs(self.block)["agents"]
        self.assertEqual(agent_auth.credential(inline, block=self.block), KEY)
        write_config(self.cli, profile)
        with self.assertRaisesRegex(ValueError, "基线"):
            agent_auth.credential(inline, block=self.block)

    def test_personal_ppaibb_source_rejects_other_destinations_and_unbound_models(self):
        home = self.personal_home()
        atomic_write(home / "ppaibb-api-key", KEY)
        profile = read_config(ROOT / "config/cli.ppaibb-gemini.yaml.example")
        # 去掉 Gemini 绑定和模型前缀，单独验证主凭据的网关与模型限制。
        ordinary = dict(profile, reviewer_models=["openai.a", "openai.b", "openai.c"])
        del ordinary["reviewer_api_key_env"], ordinary["response_model_prefixes"]
        write_config(self.cli, ordinary)
        self.assertEqual(agent_auth.credential(configs(self.block)["agents"], block=self.block), KEY)
        for change in (dict(api_key=KEY), dict(api_key=""), dict(api_key_source="other"),
                       dict(api_key_source="/arbitrary/file"), dict(api_key_source=False),
                       dict(api_base_url="https://ppaibb.space.example.invalid/v1"),
                       dict(api_base_url="https://ppaibb.space/other/v1"),
                       dict(model="gemini-4-neon"), dict(model="openai-fake"),
                       dict(reviewer_models=["openai.a", "vendor/model", "openai.b"]),
                       dict(reviewer_models=profile["reviewer_models"])):
            with self.subTest(change=change), self.assertRaises(HarnessError) as err:
                write_config(self.cli, dict(ordinary, **change))
                configs(self.block)
            self.assertNotIn(KEY, str(err.exception))

    def test_ppaibb_reviewer_credential_scope_rotation_and_failure(self):
        private = self.inline_ppaibb_profile()
        write_config(self.cli, private)
        cfg = configs(self.block)["agents"]
        first, second, gemini = cfg["reviewer_models"]
        with patch.dict(os.environ, HOME=str(self.block.parent), clear=True):
            for model in (None, first, second):
                self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=model), KEY)
            with self.assertRaisesRegex(ValueError, "GEMINI_API_KEY"):
                agent_auth.credential(cfg, block=self.block, reviewer_model=gemini)
            errors = agent_runner.preflight(cfg, agent=True, block=self.block)
            self.assertTrue(any("GEMINI_API_KEY" in error for error in errors))
            for value in (GEMINI_KEY, GEMINI_KEY + "-rotated"):
                os.environ["GEMINI_API_KEY"] = value
                self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=gemini), value)
                self.assertEqual(configs(self.block)["agents"], cfg)
                self.assertNotIn(value, json.dumps(cfg))
            os.environ["GEMINI_API_KEY"] = GEMINI_KEY + "\n"
            with self.assertRaises(ValueError) as err:
                agent_auth.credential(cfg, block=self.block, reviewer_model=gemini)
            self.assertNotIn(GEMINI_KEY, str(err.exception))
        write_config(self.cli, {k: v for k, v in private.items() if k != "reviewer_api_key_env"})
        with self.assertRaisesRegex(ValueError, "基线"):
            agent_auth.credential(cfg, block=self.block, reviewer_model=gemini)
        for change in (dict(api_base_url="https://ppaibb.space.example.invalid"),
                       dict(api_base_url="https://ppaibb.space/other"),
                       dict(reviewer_api_key_env={gemini: "OTHER_API_KEY"}),
                       dict(reviewer_api_key_env={first: "GEMINI_API_KEY"}),
                       dict(reviewer_models=NAMES), dict(reviewer_api_key_env={})):
            write_config(self.cli, dict(private, **change))
            with self.assertRaises(HarnessError):
                configs(self.block)

    def test_personal_gemini_key_is_scoped_and_reads_updates(self):
        write_config(self.cli, self.inline_ppaibb_profile())
        cfg = configs(self.block)["agents"]
        first, second, gemini = cfg["reviewer_models"]
        with patch.dict(os.environ, HOME=str(self.block.parent), clear=True):
            path = Path.home() / ".config/auto-chip/gemini-api-key"
            path.parent.mkdir(parents=True, mode=0o700)
            for suffix, mode in (("", 0o600), ("\n", 0o400), ("\r\n", 0o600)):
                value = GEMINI_KEY + "-" + str(len(suffix))
                atomic_write(path, value + suffix)
                path.chmod(mode)
                self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=gemini), value)
                for model in (None, first, second):
                    self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=model), KEY)
                self.assertEqual(configs(self.block)["agents"], cfg)
                self.assertNotIn(GEMINI_KEY, json.dumps(cfg))
                self.assertNotIn("GEMINI_API_KEY", os.environ)
            errors = agent_runner.preflight(cfg, agent=True, block=self.block)
            self.assertNotIn(GEMINI_KEY, str(errors))
            self.assertFalse(any("GEMINI_API_KEY" in error for error in errors))
            os.environ["GEMINI_API_KEY"] = GEMINI_KEY + "-override"
            self.assertEqual(agent_auth.credential(cfg, block=self.block, reviewer_model=gemini),
                             GEMINI_KEY + "-override")
            os.environ["GEMINI_API_KEY"] = ""
            with self.assertRaises(ValueError):
                agent_auth.credential(cfg, block=self.block, reviewer_model=gemini)

    def test_personal_keys_reject_unsafe_files_and_redact_errors(self):
        home = self.personal_home()
        write_config(self.cli, read_config(ROOT / "config/cli.ppaibb-gemini.yaml.example"))
        cfg = configs(self.block)["agents"]

        def rejected():
            with self.assertRaises(ValueError) as err:
                agent_auth.credential(cfg, block=self.block, reviewer_model=model)
            self.assertNotIn(secret, str(err.exception))

        for filename, model, secret in (("ppaibb-api-key", None, KEY),
                                        ("gemini-api-key", cfg["reviewer_models"][2], GEMINI_KEY)):
            path = home / filename
            for content in (b"", b"\xff", b"A" * 8193, (secret + "\n\r\n").encode(),
                            (secret + "\nsecond").encode(), (" " + secret).encode()):
                atomic_write(path, content)
                rejected()
            atomic_write(path, secret)
            path.chmod(0o640)
            rejected()
            path.chmod(0o600)
            # 单独测试个人文件的属主，避免先触发 cli.yaml 的属主检查。
            with patch("os.getuid", return_value=path.stat().st_uid + 1):
                with self.assertRaises(ValueError):
                    agent_auth._personal_key(filename, "test")
            original = path.with_suffix(".orig")
            path.rename(original)
            os.link(original, path)
            rejected()
            path.unlink()
            path.symlink_to(original)
            rejected()
            path.unlink()
            os.mkfifo(path, mode=0o600)
            rejected()
            path.unlink()

    def test_profile_cannot_replace_existing_private_file(self):
        for ext in ("yaml", "json"):
            with self.subTest(extension=ext):
                block = self.block.parent / ("existing-" + ext)
                path = block / ("config/cli." + ext)
                write_config(path, self.private)
                with self.assertRaises(HarnessError):
                    Controller(block, ROOT).initialize("existing", cli_profile="ppaibb-gemini")
                self.assertEqual(read_config(path), self.private)
                self.assertFalse((block / "config/project.yaml").exists())

    def test_response_prefixes_are_pinned_and_checked_before_dispatch(self):
        private = dict(self.private, response_model_prefixes={NAMES[0]: "global."})
        write_config(self.cli, private)
        original = configs(self.block)["agents"]
        write_config(self.cli, dict(private, response_model_prefixes={NAMES[1]: "global."}))
        with self.assertRaises(ValueError):
            agent_auth.credential(original, block=self.block)
        for prefixes in (None, {}, "global.", {"unknown": "global."}, {NAMES[0]: None},
                         {NAMES[0]: ".*"}, {NAMES[0]: KEY+"."}, {KEY: "global."}):
            with self.subTest(prefixes=prefixes), self.assertRaises(HarnessError) as err:
                write_config(self.cli, dict(private, response_model_prefixes=prefixes))
                configs(self.block)
            self.assertNotIn(KEY, str(err.exception))
        for change in (dict(response_model_prefix="global."),
                       dict(reviewer_models=[NAMES[0], "GLOBAL." + NAMES[0], NAMES[2]])):
            write_config(self.cli, dict(private, **change))
            with self.assertRaises(HarnessError):
                configs(self.block)

    def test_pinned_gateway_namespace(self):
        for prefix in ("", ".*", "invalid prefix.", "bad..", None, KEY+"."):
            write_config(self.cli, dict(self.private, response_model_prefix=prefix))
            with self.assertRaises(HarnessError):
                configs(self.block)
        write_config(self.cli, dict(self.private, response_model_prefix="global."))
        with self.assertRaises(ValueError):
            agent_auth.credential(self.config, block=self.block)
        self.config.update(configs(self.block)["agents"], runtime="singularity", timeout_seconds=30)
        self.prove()
        def mapped(*args, **kwargs):
            result = self.fake_agent(*args, **kwargs)
            result["model_audit"]["actual_model"] = "global." + args[0]["model"]
            return result
        for i, name in enumerate(NAMES, 1):
            audit = self.dispatch("2.4.r"+str(i), backend=mapped)
            self.assertEqual(audit["actual_model"], "global."+name)
            self.assertEqual(audit["status"], "confirmed")
        with self.assertRaises(NeedsHuman):
            self.dispatch("2.5.r1")
        for model in ("global.model", "model", "other.model", "global.another"):
            row = model_proxy.new_audit("model", prefix="global.")
            event = dict(type="response.completed", response=dict(model=model, status="completed"))
            model_proxy._completion(row, json.dumps(event), [], KEY, stream=True)
            self.assertEqual(row["error"] is None, model=="global.model")
        for task in (dict(id="2.4.r4", kind="review", review_group="2.4"),
                     dict(id="2.4.r1", kind="agent"), dict(id="3.5.r1", kind="review", review_group="2.4")):
            with self.assertRaises(NeedsHuman):
                agent_runner.task_config(self.config, task)
        self.assertEqual(self.config["model"], "author")

    def prove(self):
        with patch.object(agent_runner, "execute", side_effect=fake_probe) as executor:
            proof = agent_runner.probe(self.config, self.directory)
        self.assertEqual(executor.call_count, 2)
        self.assertNotIn(KEY, str(executor.call_args_list))
        self.assertNotIn(GEMINI_KEY, str(executor.call_args_list))
        return proof

    def test_probe_is_bound_to_deployment_roles_and_jobs(self):
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, ROOT, self.config)
        proof = self.prove()
        self.assertEqual(proof["status"], "PASS")
        for _ in range(2):
            agent_runner.require_probe(self.block, ROOT, self.config)
        for change in (dict(model="different"), dict(reviewer_models=NAMES[::-1]), dict(image="new"),
                       dict(response_model_prefixes={NAMES[1]: "global."}),
                       dict(network="new"), dict(role_files={}), dict(codex_sha256="b"*64)):
            with self.assertRaises(NeedsHuman):
                agent_runner.require_probe(self.block, ROOT, dict(self.config, **change))
        stdout = self.directory / proof["attempt"] / "design/probe.stdout"
        stdout.write_text(stdout.read_text() + "tampered\n")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, ROOT, self.config)
        self.prove()
        with patch.object(agent_runner, "execute", side_effect=NeedsHuman("failed")), self.assertRaises(NeedsHuman):
            agent_runner.probe(self.config, self.directory)
        self.assertEqual(read_json(self.directory / "latest.json")["status"], "FAILED")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, ROOT, self.config)

    def test_actual_probe_program_aborts_on_visible_foreign_marker_or_environment(self):
        bait = self.block / "canary"
        bait.write_text("test-only")
        spec = dict(variable="PROBE_TEST", marker="marker", role="design",
                    forbidden={"other_role": str(bait)})
        for addition, check in (({}, "other_role"), ({"PROBE_TEST": "visible"}, "host_environment")):
            run = subprocess.run([sys.executable, "-I", "-c", agent_probe._PROGRAM, json.dumps(spec)],
                                 env=dict(CODEX_HOME="/codex", **addition),
                                 capture_output=True, text=True, timeout=10)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("ISOLATION_FAILED " + check, run.stderr)

    def test_changing_role_contents_invalidates_same_path(self):
        framework = self.block.parent / "framework"
        atomic_write(framework / "AGENTS.md", "common")
        atomic_write(framework / "workflows/collab.yaml", "recipe 1")
        worker = framework / "plugins/runtime_worker.py"
        atomic_write(worker, "worker 1")
        atomic_write(framework / "plugins/bundle.py", "bundle 1")
        atomic_write(framework / "plugins/catalog.py", "catalog 1")
        atomic_write(framework / "capabilities/methods.yaml", "methods 1")
        atomic_write(framework / "contracts/contract.schema.json", "contract 1")
        guide = framework / agent_probe.RTL_GUIDE
        atomic_write(guide, "guide 1")
        role = framework / "roles/design.md"
        atomic_write(role, "scope 1")
        helper = framework / "tools/collab.py"
        atomic_write(helper, "helper 1")
        schema = framework / "schemas/spec-audit.schema.json"
        atomic_write(schema, "schema 1")
        for name in ("collab-review", "module-plan", "integration-tests", "integration-routing",
                     "criteria", "scenario-map", "mutants"):
            atomic_write(framework / ("schemas/" + name + ".schema.json"), "schema 1")
        builtins = ("collab_criteria", "collab_mutants", "plan_judge", "plan_auditor", "module_planner",
                    "collab_design", "collab_verification", "collab_debug", "collab_audit", "collab_plan_review", "collab_exit_review")
        for name in builtins:
            atomic_write(framework / ("roles/" + name + ".md"), name)
        config = dict(self.config, role_files={"design_plan": "roles/design.md"})
        with patch.object(agent_runner, "execute", side_effect=fake_probe):
            agent_runner.probe(config, self.directory, framework=framework)
        agent_runner.require_probe(self.block, framework, config)
        atomic_write(worker, "worker 2")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, framework, config)
        atomic_write(worker, "worker 1")
        atomic_write(framework / "workflows/collab.yaml", "recipe 2")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, framework, config)
        atomic_write(framework / "workflows/collab.yaml", "recipe 1")
        atomic_write(role, "scope 2")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, framework, config)
        atomic_write(role, "scope 1")
        atomic_write(guide, "guide 2")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, framework, config)
        atomic_write(guide, "guide 1")
        atomic_write(helper, "helper 2")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, framework, config)
        atomic_write(helper, "helper 1")
        atomic_write(schema, "schema 2")
        with self.assertRaises(NeedsHuman):
            agent_runner.require_probe(self.block, framework, config)
        atomic_write(schema, "schema 1")
        for name in builtins:
            with self.subTest(role=name):
                path = framework / ("roles/" + name + ".md")
                atomic_write(path, "changed role")
                with self.assertRaises(NeedsHuman):
                    agent_runner.require_probe(self.block, framework, config)
                atomic_write(path, name)

    def fake_agent(self, config, path, mounts, command, timeout, env, *, api_key):
        self.assertEqual(api_key, GEMINI_KEY if config["model"] == "gemini-4-neon" else KEY)
        for secret in (KEY, GEMINI_KEY):
            self.assertNotIn(secret, repr((config, mounts, command, env)))
        self.assertEqual(config["model"], command[command.index("--model")+1])
        paths = {dst: src for src, dst, ro in mounts}
        self.calls.append((paths["/codex"], command))
        atomic_write(path.with_suffix(".stdout"), '{"type":"thread.started","thread_id":"thread-%d"}\n' % len(self.calls))
        write_json(paths["/outbox"] / "submission.json", dict(status="COMPLETE"))
        return dict(exit_code=0, model_audit=dict(model_proxy.new_audit(config["model"],
                                                  wire_api=config.get("reviewer_wire_api", "responses")),
                                                  actual_model=config["model"], requests=2, completed=2))

    def dispatch(self, name, attempt=1, repair=False, backend=None):
        item = self.state["tasks"][name]
        item.update(attempt=attempt, role=item["role_base"] + "-e0", basis_hash="a"*64)
        if repair:
            item.update(mode="repair")
        if item["kind"] == "review":
            item["role"] += "-a" + str(attempt)

        def prepare(block, framework, state, task):
            path = agent_runner.task_workspace(block, task)
            for folder in ("input", "work", "outbox"):
                (path / folder).mkdir(parents=True, exist_ok=True)
            return path, path / "outbox"

        def preflight(config, agent, *, block, reviewer_model):
            self.assertIs(config, self.config)
            self.assertTrue(agent)
            return [], agent_auth.credential(config, block=block, reviewer_model=reviewer_model)

        with patch.object(agent_runner, "prepare", side_effect=prepare), \
                patch.object(agent_runner, "_preflight", side_effect=preflight), \
                patch.object(agent_runner, "execute", side_effect=backend or self.fake_agent):
            agent_runner.run(self.block, ROOT, self.state, item, authorize=check_workspace)
        item.update(status="DONE", record=dict(model_audit=item["model_audit"]))
        return item["model_audit"]

    def test_roles_sessions_repair_and_review_attempts(self):
        with self.assertRaises(NeedsHuman):
            self.dispatch("1")
        self.assertFalse(self.calls)
        self.prove()
        for name in ("2.1", "2.2", "2.3.offer", "3.1"):
            self.assertEqual(self.dispatch(name)["requested_model"], "author")
        self.assertIn("thread-1", self.calls[2][1])
        self.assertNotIn("resume", self.calls[1][1])
        self.assertEqual(self.calls[0][0], self.calls[2][0])
        self.dispatch("3.1", attempt=2, repair=True)
        self.assertNotEqual(self.calls[-1][0], self.calls[-2][0])
        self.assertNotIn("resume", self.calls[-1][1])
        sessions = dict(self.state["sessions"])
        for name in ("2.4.r1", "2.4.r2", "2.4.r3"):
            audit = self.dispatch(name)
            self.assertEqual(audit["actual_model"], NAMES[int(name[-1])-1])
            self.assertEqual(audit["status"], "confirmed")
            self.assertTrue(audit["probe"])
        self.dispatch("2.4.r1", attempt=2)
        self.assertEqual(len({path for path, _ in self.calls[-4:]}), 4)
        self.assertFalse(any("resume" in cmd for _, cmd in self.calls[-4:]))
        self.assertEqual(self.state["sessions"], sessions)
        self.assertNotIn(KEY, json.dumps(self.state))

    def test_no_silent_fallback_or_duplicate_identity(self):
        self.prove()
        for i, changes in enumerate((dict(actual_model="author"), dict(actual_model=None),
                                     dict(requests=3), dict(error="gateway_http_429")), 1):
            def unavailable(*args, **kwargs):
                result = self.fake_agent(*args, **kwargs)
                result["model_audit"].update(changes)
                return result
            with self.assertRaises(NeedsHuman):
                self.dispatch("3.5.r1", attempt=i, backend=unavailable)
            self.assertEqual(self.state["tasks"]["3.5.r1"]["model_audit"]["status"], "unavailable")
        self.assertEqual(len(self.calls), 4)
        self.dispatch("3.5.r1", attempt=5)["actual_model"] = NAMES[1]
        with self.assertRaises(NeedsHuman):
            self.dispatch("3.5.r2")

    def test_repair_cannot_mount_the_other_side(self):
        self.prove()
        for foreign in ("engineering/verification:*", "feedback/3.2-a1-repair.json"):
            self.state["tasks"]["3.1"]["sources"] = ["docs/详细设计方案.md", foreign]
            with self.assertRaisesRegex(NeedsHuman, "本侧"):
                self.dispatch("3.1", repair=True)
        self.assertFalse(self.calls)

    def test_gate_retries_only_failed_seat_and_locks_gateway_evidence(self):
        # 六席全发，保证 r3 已启动，核实它不会因同组 r2 失败而重发。
        workflow=self.block/'config/workflow.yaml'
        write_config(workflow,dict(read_config(workflow),max_parallel_agents=6))
        self._check_retry(all_started=True)

    def test_interleaved_retry_keeps_all_returned_ballots(self):
        self._check_retry(all_started=False)

    def _check_retry(self, all_started):
        project = self.block / "config/project.yaml"
        write_config(project, dict(read_config(project), max_agent_calls=60, max_storage_bytes=100_000_000,
                                 assurance=dict(multi_model=True)))
        agents = self.block / "config/agents.yaml"
        write_config(agents, dict(read_config(agents), runtime="singularity", timeout_seconds=30))
        backend = SyntheticBackend()
        self.controller.eda_backend = backend.eda
        local = threading.local()
        runner = agent_runner.run

        def run_with_context(block, framework, state, task, **kwargs):
            # 模拟容器只能读取本次派发副本，不能在调度线程收票时遍历全局成果。
            local.state = state
            try:
                return runner(block, framework, state, task, **kwargs)
            finally:
                del local.state

        def execute(config, path, mounts, command, timeout, env, *, api_key):
            state = local.state
            inputs = next(src for src, dst, _ in mounts if dst == "/input")
            task = state["tasks"][read_json(inputs / "task.json")["id"]]
            result = self.fake_agent(config, path, mounts, command, timeout, env, api_key=api_key)
            packet, outbox = backend.agent(self.block, ROOT, state, task)
            write_json(outbox / "submission.json", packet)
            if task["id"] == "2.4.r2" and task["attempt"] == 1:
                result.pop("model_audit")
            return result

        self.prove()
        with patch.object(agent_runner, "run", run_with_context), \
                patch.object(agent_runner, "_preflight", return_value=([], KEY)), \
                patch.object(agent_runner, "execute", side_effect=execute):
            result = self.controller.run(100)
            self.assertEqual(result["status"], "NEEDS_HUMAN", result)
            self.assertEqual(result["wait"]["task_id"], "2.4.r2", result)
            locked_seats={k:t["submission_hash"] for k,t in self.controller.state["tasks"].items()
                          if t["kind"]=="review" and t["status"]=="DONE"}
            self.assertTrue({"2.4.r1","2.5.r1"} <= set(locked_seats))
            if all_started:
                self.assertEqual(len(locked_seats),5)
                self.assertIn("2.4.r3",locked_seats)
            self.assertFalse((self.controller.run_dir / "tasks/2.4.r2-a1/submission.json").exists())
            self.controller.resume("gateway restored in fixture", retry=True)
            result = self.controller.run(100)
            self.assertEqual(result["status"], "COMPLETE", result)
            self.assertEqual(result["acceptance"]["acceptance_status"], "PASS")
        self.assertEqual(backend.agent_calls.count("2.4.r1"), 1)
        self.assertEqual(backend.agent_calls.count("2.4.r2"), 2)
        self.assertEqual(backend.agent_calls.count("2.4.r3"), 1)
        for seat, digest in locked_seats.items():
            self.assertEqual(backend.agent_calls.count(seat),1)
            self.assertEqual(self.controller.state["tasks"][seat]["submission_hash"], digest)
        for seat in ("2.4.r2", "2.5.r2", "3.5.r2"):
            key = task_key(self.controller.state["tasks"][seat])
            locked = read_json(self.controller.run_dir / "tasks" / key / "submission.json")
            self.assertEqual(locked["model_audit"]["actual_model"], NAMES[1])
        self.assertNotIn(KEY, json.dumps(self.controller.state))


class GatewayTests(unittest.TestCase):
    def forward(self, audit, payload, stream=False, header=None):
        # 用内存响应覆盖 HTTPSConnection，不使用 DNS、真实网关或模型。
        mime = "text/event-stream" if stream else "application/json"
        data = json.dumps(payload).encode()
        if stream:
            data = b'data: {"type":"response.created"}\n\n' + b"data: " + data + b"\n\ndata: [DONE]\n\n"
        headers = Message()
        headers["Content-Type"] = mime
        if header is not None:
            headers["OpenAI-Model"] = header
        reply = io.BytesIO(data)
        reply.headers, reply.status, reply.length = headers, 200, None
        handler = object.__new__(model_proxy._Responses)
        handler.server = SimpleNamespace(audit=audit, target=SimpleNamespace(hostname="example.invalid", port=443,
                                        path="/team/v1"), key=KEY, limit=60, tls=None,
                                        stopped=SimpleNamespace(is_set=lambda: False))
        handler._headers = Mock()
        handler.wfile = io.BytesIO()
        with patch.object(model_proxy.http.client, "HTTPSConnection") as https:
            https.return_value.getresponse.return_value = nullcontext(reply)
            handler._forward(b"{}", mime)

    def test_gateway_json_and_stream_completion_identity(self):
        audit = model_proxy.new_audit(NAMES[0])
        response = dict(model=NAMES[0], model_version="v3", status="completed",
                        usage=dict(input_tokens=5, output_tokens=7, cost_usd=0.125), output="untrusted private text")
        self.forward(audit, response, header=NAMES[0])
        self.forward(audit, dict(type="response.completed", response=response), stream=True)
        self.assertEqual(audit["requests"], audit["completed"])
        self.assertEqual((audit["input_tokens"], audit["output_tokens"]), (10, 14))
        self.assertEqual(audit["cost"], {"currency": "USD", "value": 0.25})
        self.assertIsNone(audit["error"])
        self.assertNotIn("untrusted", str(audit))
        self.assertNotIn(KEY, str(audit))
        self.forward(audit, dict(response, model_version="v4"))
        self.assertEqual(audit["error"], "model_changed")

    def test_malformed_conflicting_and_missing_evidence(self):
        for response, header in (({}, None), (dict(status="completed"), None),
                                 (dict(status="completed", model=KEY), None),
                                 (dict(status="completed", model="alias"), None),
                                 (dict(status="completed", model=NAMES[0]), "different")):
            audit = model_proxy.new_audit(NAMES[0])
            self.forward(audit, response, header=header)
            self.assertTrue(audit["error"])
            self.assertNotIn(KEY, str(audit))


if __name__ == "__main__":
    unittest.main()
