"""直接配置认证测试。所有配置、合成密钥和运行记录仅存在于临时目录。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from capabilities.agents import agent_auth, agent_runner
from capabilities.artifacts import HarnessError, configs, read_config, read_json, snapshot, write_config, write_json
from engine.controller import Controller
from harness import doctor

KEY = "synthetic-config-test-key"
GATEWAY = "https://gateway.example.invalid"


class ConfigCredentialsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"HOME": temp.name}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.block = Path(temp.name) / "block"
        self.controller = Controller(self.block, FRAMEWORK)
        self.controller.initialize("config-auth-test")
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 合成测试。")
        self.path = self.block / "config/cli.yaml"
        self.cli = dict(cli="codex", api_base_url=GATEWAY, api_key=KEY, model="test-model")

    def test_old_explicit_policy_and_minimal_config_produce_the_same_baseline(self):
        baseline = configs(self.block)
        fixed = {
            "workflow": dict(reviewers=3, minimum_score=5, majority=2, max_supplement_rounds=1,
                             stagnant_repair_limit=2, total_repair_limit=3),
            "retention": dict(policy="preserve_referenced", evidence_days=None, max_bytes=None,
                              automatic_evidence_deletion=False),
        }
        for group, defaults in fixed.items():
            path = self.block / "config" / (group + ".yaml")
            minimal = read_config(path)
            self.assertFalse(defaults.keys() & minimal.keys())
            self.assertEqual(baseline[group], dict(minimal, **defaults))
            for name, value in defaults.items():
                # bool 等于整数 0/1，但在配置中不能混用。
                bad = True if value == 1 else 0
                write_config(path, {**minimal, name: bad})
                with self.subTest(name=name), self.assertRaises(HarnessError):
                    configs(self.block)
            write_config(path, baseline[group])
        self.assertEqual(configs(self.block), baseline)

    def test_tool_names_and_entries_are_both_checked(self):
        path = self.block / "config/tools.yaml"
        cfg = read_config(path)
        tools = cfg["tools"]
        optional = tools.pop("check_rdc")
        write_config(path, cfg)
        self.assertEqual(configs(self.block)["tools"], cfg)
        for bad in (dict(tools, unknown=optional), dict(tools, check_rdc=dict(optional, extra=1)),
                    dict(tools, build=dict(optional, timeout_seconds=0)),
                    {k: v for k, v in tools.items() if k != "build"}):
            write_config(path, dict(cfg, tools=bad))
            with self.assertRaises(HarnessError):
                configs(self.block)

    def test_blank_template_and_override_of_legacy_configuration(self):
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(read_config(self.path), dict(cli="codex", api_base_url=None, api_key=None, model=None))
        blank = configs(self.block)["agents"]
        self.assertNotEqual(blank["auth_mode"], "config")
        with self.assertRaises(ValueError):
            agent_auth.credential(blank, block=self.block)
        legacy = self.block / "config/agents.yaml"
        write_config(legacy, dict(read_config(legacy), auth_mode="api_key", api_key_env="HARNESS_API_KEY",
                                api_base_url="https://old.invalid", model="old-model", allow_secret_mount=True))
        fallback = configs(self.block)["agents"]
        self.assertEqual((fallback["auth_mode"], fallback["model"]), ("api_key", "old-model"))
        write_config(self.path, self.cli)
        agent = configs(self.block)["agents"]
        self.assertEqual((agent["cli"], agent["auth_mode"], agent["api_base_url"], agent["model"]),
                         ("codex", "config", GATEWAY + "/v1", "test-model"))
        self.assertEqual(agent_auth.credential(agent, block=self.block), KEY)

    def test_omitted_or_null_model_explicitly_selects_astra(self):
        minimal = dict(cli="codex", api_base_url=GATEWAY, api_key=KEY)
        for cli in (minimal, dict(minimal, model=None)):
            with self.subTest(model_field_present="model" in cli):
                write_config(self.path, cli)
                agent = configs(self.block)["agents"]
                self.assertEqual(agent["model"], "gpt-6.3-astra")
                self.assertEqual(agent_auth.credential(agent, block=self.block), KEY)
                args = agent_runner.cli_command(agent)
                self.assertEqual(args[args.index("--model") + 1], "gpt-6.3-astra")

    def test_cli_selection_keeps_the_codex_contract(self):
        write_config(self.path, self.cli)
        deployment = self.block / "config/agents.yaml"
        write_config(deployment, dict(read_config(deployment), codex_binary="old-command",
            network="restricted", network_reviewed=True, image="test@sha256:"+"a"*64,
            timeout_seconds=10))
        with patch("shutil.which", return_value="/fake/docker"):
            result = doctor(self.block)
        self.assertFalse([p for p in result["problems"] if p.startswith("Agent:")])
        self.assertNotIn(KEY, json.dumps(result))
        cfg = configs(self.block)["agents"]
        args = agent_runner.cli_command(cfg, "role-session")
        self.assertEqual(args[:2], ["codex", "exec"])
        self.assertIn('model_providers.harness.base_url="'+GATEWAY+'/v1"', args)
        self.assertEqual(args[args.index("--model")+1], self.cli["model"])
        self.assertEqual(args[args.index("resume")+1], "role-session")
        for flag in ("--strict-config", "--sandbox", "--json", "--output-schema", "--output-last-message"):
            self.assertIn(flag, args)
        self.assertNotIn(KEY, repr(args))
        with self.assertRaises(HarnessError):
            agent_runner.cli_command(dict(cfg, cli="unsupported"))

    def test_private_config_rejects_duplicate_fields_and_symlinks(self):
        self.path.write_text('{"cli":"codex","api_key":"'+KEY+'","api_key":"again"}')
        with self.assertRaises(HarnessError) as exc:
            configs(self.block)
        self.assertNotIn(KEY, str(exc.exception))
        other = self.path.with_suffix(".source")
        self.path.rename(other)
        write_json(other, self.cli)
        self.path.symlink_to(other)
        with self.assertRaises(HarnessError):
            configs(self.block)

    def test_redacted_baseline_and_persisted_state(self):
        write_config(self.path, self.cli)
        cfg = configs(self.block)
        self.assertEqual(cfg["agents"]["auth_mode"], "config")
        self.assertNotIn("api_key", cfg["agents"])
        self.assertNotIn(KEY, json.dumps(snapshot(self.block, cfg)))
        self.controller.start()
        saved = read_json(self.controller.run_dir / "config.snapshot.json")
        self.assertEqual(saved["agents"], cfg["agents"])
        self.assertTrue(self.controller.state_path.is_file())
        self.assertTrue((self.block / "history/index.json").is_file())
        for tree in ("runs", "state", "history"):
            for path in (self.block / tree).rglob("*"):
                if path.is_file():
                    self.assertNotIn(KEY.encode(), path.read_bytes(), str(path))

    def test_cli_json_cannot_be_a_spec_input(self):
        project = self.block / "config/project.yaml"
        cfg = read_config(project)
        for path in (self.path, self.path.with_suffix(".json")):
            with self.subTest(file=path.name):
                write_config(path, self.cli)
                cfg["inputs"]["spec"] = "config/" + path.name
                write_config(project, cfg)
                self.assertEqual(configs(self.block)["agents"]["auth_mode"], "config")
                with self.assertRaises(HarnessError) as error:
                    self.controller.start()
                self.assertNotIn(KEY, str(error.exception))
                self.assertFalse(self.controller.state_path.exists())
                path.unlink()

    def test_rotation_uses_current_file_without_changing_baseline(self):
        write_config(self.path, self.cli)
        cfg = configs(self.block)
        agent = cfg["agents"]
        self.assertEqual(agent_auth.credential(agent, block=self.block), KEY)
        write_config(self.path, dict(self.cli, api_key=KEY + "-rotated", api_base_url=GATEWAY + "/v1/"))
        self.path.chmod(0o400)
        self.assertEqual(agent_auth.credential(agent, block=self.block), KEY + "-rotated")
        self.assertNotIn("api_key", agent)
        self.assertEqual(configs(self.block), cfg)

    def test_dispatch_rechecks_destination_and_model(self):
        write_config(self.path, self.cli)
        agent = configs(self.block)["agents"]
        for change in (dict(api_base_url=GATEWAY + "/other"), dict(model="other-model")):
            with self.subTest(change=change):
                write_config(self.path, {**self.cli, **change})
                with self.assertRaises(ValueError) as error:
                    agent_auth.credential(agent, block=self.block)
                self.assertNotIn(KEY, str(error.exception))

    def test_private_file_required_on_load_and_dispatch(self):
        write_config(self.path, self.cli)
        agent = configs(self.block)["agents"]
        with patch("os.getuid", return_value=self.path.stat().st_uid + 1), self.assertRaises(HarnessError):
            configs(self.block)
        self.path.chmod(0o640)
        with self.assertRaises(HarnessError):
            configs(self.block)
        with self.assertRaises(ValueError):
            agent_auth.credential(agent, block=self.block)

    def test_invalid_or_incomplete_cli_json_is_rejected(self):
        for missing in ("api_key", "api_base_url"):
            with self.subTest(missing=missing), self.assertRaises(HarnessError):
                write_config(self.path, {k: v for k, v in self.cli.items() if k != missing})
                configs(self.block)
        for change in (dict(api_key=""), dict(api_key=None), dict(api_key="  "),
                       dict(api_base_url=None), dict(model=""), dict(cli="unsupported"),
                       dict(api_base_url=None, api_key=None), dict(api_base_url="http://unsafe.invalid"),
                       dict(auth_mode="config"), dict(allow_secret_mount=True), dict(unknown=True)):
            with self.subTest(change=change):
                write_config(self.path, {**self.cli, **change})
                with self.assertRaises(HarnessError) as error:
                    configs(self.block)
                self.assertNotIn(KEY, str(error.exception))
