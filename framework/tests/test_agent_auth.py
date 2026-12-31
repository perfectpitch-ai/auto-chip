"""Agent 认证配置测试。仅使用临时 HOME、虚构密钥和本地配置，不启动容器。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
from capabilities.agents import agent_runner
from capabilities.artifacts import HarnessError, atomic_write, configs, read_config, read_json, snapshot, write_config, write_json
from engine.controller import Controller, definitions
from engine.authorization import check_workspace
from harness import doctor

SECRET = "synthetic-key-for-tests-only"
GATEWAY = "https://gateway.example.invalid/team"
TOKEN = "ANTHROPIC_AUTH_TOKEN"
API_KEY = "ANTHROPIC_API_KEY"


class AgentAuthTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        for mock in (patch.dict(os.environ, {"HOME": temp.name}, clear=True),
                     patch("shutil.which", return_value="/fake/docker")):
            mock.start()
            self.addCleanup(mock.stop)
        self.block = self.home / "block"
        self.cshrc = self.home / ".cshrc"
        Controller(self.block, FRAMEWORK).initialize("auth-test", flow="collab")
        (self.block / "inputs/BlockSPEC.md").write_text("SPEC-001 合成测试。")
        directory = self.block / "config"
        # These fixtures exercise a single-model local Docker deployment.
        workflow = directory / "workflow.yaml"
        write_config(workflow, dict(read_config(workflow), paired_reviews=False))
        project = read_config(directory / "project.yaml")
        project.update(max_agent_calls=50, max_storage_bytes=100_000_000)
        write_config(directory / "project.yaml", project)
        image = "test@sha256:" + "a" * 64
        tools = read_config(directory / "tools.yaml")
        tools["image"] = image
        for item in tools["tools"].values():
            if item["enabled"]:
                item.update(command=["fake"], timeout_seconds=10)
        write_config(directory / "tools.yaml", tools)
        self.path = directory / "agents.yaml"
        self.agent = read_config(self.path)
        self.agent.update(image=image, model="test", network="restricted",
                          network_reviewed=True, timeout_seconds=10, allow_secret_mount=True)

    def check_ready(self, agent, endpoint=None):
        write_config(self.path, agent)
        cfg = configs(self.block)
        self.assertEqual(agent_runner.preflight(cfg["agents"], agent=True), [])
        result = doctor(self.block)
        self.assertTrue(result["ready"], result["problems"])
        command = agent_runner.codex_command(cfg["agents"])
        self.assertNotIn(SECRET, json.dumps([result, command, snapshot(self.block, cfg)]))
        if endpoint:
            self.assertIn('model_provider="harness"', command)
            self.assertIn('shell_environment_policy.exclude=["HARNESS_SESSION_KEY"]', command)
            self.assertIn("analytics.enabled=false", command)
            for key, value in (("base_url", endpoint), ("env_key", "HARNESS_SESSION_KEY"),
                               ("wire_api", "responses")):
                self.assertIn(f'model_providers.harness.{key}="{value}"', command)
        else:
            self.assertNotIn("model_providers.harness", " ".join(command))

    def reject(self, agent):
        errors = agent_runner.preflight(agent, agent=True)
        self.assertTrue(errors)
        self.assertNotIn(SECRET, str(errors))

    def test_auth_file_default_and_legacy_config(self):
        self.assertEqual(self.agent["auth_mode"], "auth_file")
        auth = self.home / "auth.json"
        write_json(auth, {"OPENAI_API_KEY": SECRET})
        self.agent["auth_file"] = str(auth)
        self.check_ready(self.agent)
        for key in ("auth_mode", "api_key_env", "api_base_url"):
            self.agent.pop(key, None)
        self.check_ready(self.agent)

    def test_configs_rejects_invalid_fields_before_snapshot(self):
        for changes in (dict(auth_mode="invalid"), dict(api_key_env=7), dict(api_key=SECRET),
                        dict(auth_mode="api_key", api_key_env="HOME"), dict(auth_mode="aicli"),
                        dict(auth_mode="api_key", api_base_url=GATEWAY + "?key=" + SECRET),
                        dict(auth_mode="auth_file", api_key_env="HARNESS_API_KEY")):
            with self.subTest(fields=list(changes)):
                write_config(self.path, {**self.agent, **changes})
                with self.assertRaises(HarnessError) as error:
                    configs(self.block)
                self.assertNotIn(SECRET, str(error.exception))

    def test_api_key_default_custom_and_missing(self):
        agent = dict(self.agent, auth_mode="api_key", api_key_env=None, api_base_url=None)
        os.environ["OPENAI_API_KEY"] = SECRET
        self.check_ready(agent, "https://api.openai.com/v1")
        agent.update(api_key_env="HARNESS_API_KEY", api_base_url=GATEWAY + "/")
        write_config(self.path, agent)
        self.assertFalse(doctor(self.block)["ready"])
        os.environ["HARNESS_API_KEY"] = SECRET + "\n"
        self.reject(agent)
        os.environ["HARNESS_API_KEY"] = SECRET
        self.check_ready(agent, GATEWAY + "/v1")
        self.check_ready(dict(agent, api_base_url=GATEWAY + "/v1/"), GATEWAY + "/v1")

    def test_custom_gateway_does_not_reuse_unrelated_secrets(self):
        agent = dict(self.agent, auth_mode="api_key", api_base_url=GATEWAY)
        os.environ.update(OPENAI_API_KEY=SECRET, CODEX_API_KEY=SECRET, GITHUB_TOKEN=SECRET)
        for name in (None, "OPENAI_API_KEY", "CODEX_API_KEY", "GITHUB_TOKEN"):
            self.reject(dict(agent, api_key_env=name))
        os.environ["HARNESS_API_KEY"] = SECRET
        self.check_ready(agent, GATEWAY + "/v1")

    def test_run_separates_sessions_and_reads_each_new_key(self):
        cfg = dict(self.agent, auth_mode="api_key", api_base_url=GATEWAY)
        state = {"baseline": {"configs": {"agents": cfg, "project": {"max_submission_bytes": 64}}},
                 "run_id": "test", "epoch": 0, "tasks": definitions('classic'), "sessions": {}}
        task = state['tasks']['1']
        task['role'] = task['role_base'] + '-e0'
        state['sessions'][task['role']] = 'old-auth-thread'
        workspace = self.block / "workspaces" / task['role']
        old = workspace / "session"
        write_json(old / "auth.json", {"test": "legacy"})
        outbox = workspace / "outbox"
        write_json(outbox / "submission.json", {"test": True})

        def execute(config, path, mounts, command, timeout, env, *, api_key):
            self.assertEqual(api_key, os.environ["HARNESS_API_KEY"])
            self.assertNotIn(SECRET, repr((config, mounts, command, env, state)))
            self.assertNotIn("old-auth-thread", command)
            self.assertEqual("resume" in command, task["attempt"] == 2)
            if "resume" in command:
                self.assertIn("new-thread", command)
            home = next(src for src, dst, _ in mounts if dst == "/codex")
            self.assertNotEqual(home, old)
            self.assertFalse((home / "auth.json").exists())
            atomic_write(path.with_suffix(".stdout"), '{"type":"thread.started","thread_id":"new-thread"}\n')
            return {"exit_code": 0}

        with patch.object(agent_runner, "prepare", return_value=(workspace, outbox)), \
                patch.object(agent_runner, "execute", side_effect=execute):
            for attempt in range(1, 4):
                task["attempt"] = attempt
                os.environ["HARNESS_API_KEY"] = SECRET + str(attempt)
                if attempt == 3:
                    cfg["api_base_url"] = GATEWAY + "/another"
                agent_runner.run(self.block, FRAMEWORK, state, task, authorize=check_workspace)
        self.assertEqual(len(list(workspace.glob("session-*"))), 2)
        self.assertEqual(read_json(old / "auth.json"), {"test": "legacy"})

    def test_secret_modes_require_permission_and_safe_endpoint(self):
        os.environ.update(OPENAI_API_KEY=SECRET, ANTHROPIC_BASE_URL=GATEWAY, ANTHROPIC_AUTH_TOKEN=SECRET)
        auth = self.home / "auth.json"
        write_json(auth, {"OPENAI_API_KEY": SECRET})
        for mode in ("api_key", "aicli"):
            agent = dict(self.agent, auth_mode=mode, api_base_url=GATEWAY)
            self.reject(dict(agent, allow_secret_mount=False))
            self.reject(dict(agent, auth_file=str(auth)))
            for url in ("http://gateway.invalid", "https://user@gateway.invalid",
                        GATEWAY + "?q=1", GATEWAY + "#frag"):
                with self.subTest(mode=mode, url=url):
                    self.reject(dict(agent, api_base_url=url))

    def test_aicli_environment_requires_bound_gateway(self):
        agent = dict(self.agent, auth_mode="aicli", api_base_url=GATEWAY)
        for key in (TOKEN, API_KEY):
            with self.subTest(key=key), patch.dict(os.environ, {key: SECRET}):
                if key == API_KEY:
                    self.cshrc.write_text("# other shell settings only\n")
                self.reject(agent)
                os.environ["ANTHROPIC_BASE_URL"] = GATEWAY
                self.reject(dict(agent, api_base_url=None))
                self.reject(dict(agent, api_base_url="https://unrelated.invalid"))
                self.reject(dict(agent, api_base_url=GATEWAY + "-other"))
                self.check_ready(agent, GATEWAY + "/v1")

    def test_aicli_init_block_and_invalid_files(self):
        agent = dict(self.agent, auth_mode="aicli", api_base_url=GATEWAY)
        for key, other in ((TOKEN, API_KEY), (API_KEY, TOKEN)):
            block = (f"# >>> ppaibb-claude init >>>\nsetenv ANTHROPIC_BASE_URL '{GATEWAY}'\n"
                     f"unsetenv {other}\nsetenv {key} '{SECRET}'\n"
                     'if ( ":${PATH}:" !~ *":${HOME}/.local/bin:"* ) then\n'
                     '    set path = ( $path "$HOME/.local/bin" )\nendif\n'
                     "# <<< ppaibb-claude init <<<\n")
            self.cshrc.write_text(block)
            self.cshrc.chmod(0o600)
            self.check_ready(agent, GATEWAY + "/v1")
            other_url = "https://unrelated.invalid"
            with patch.dict(os.environ, {"ANTHROPIC_BASE_URL": other_url, key: SECRET}):
                self.reject(dict(agent, api_base_url=other_url))
            self.cshrc.chmod(0o644)
            self.reject(agent)
            self.cshrc.chmod(0o600)
            for invalid in (block * 2, block.split("# <<<")[0],
                            block.replace(f"unsetenv {other}", f"setenv {other} '{SECRET}'")):
                self.cshrc.write_text(invalid)
                self.reject(agent)
