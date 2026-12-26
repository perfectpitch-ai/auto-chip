"""Block configuration is YAML, approved handoffs and state remain JSON."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F))
from capabilities.agents import agent_auth
from capabilities import artifacts as a, config_yaml, scope
from engine import driver
from engine.controller import Controller
from test_harness import acceptance_spec


class BlockConfigYaml(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'demo'
        Controller(self.block, F).initialize('demo')
        (self.block / 'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        self.config = self.block / 'config'
        self.cli = self.config / 'cli.yaml'

    def test_init_generates_six_yaml_files_and_legacy_json_has_identical_baseline(self):
        names = {'cli', 'project', 'agents', 'tools', 'workflow', 'retention'}
        self.assertEqual({p.name for p in self.config.iterdir()}, {n+'.yaml' for n in names})
        baseline = a.snapshot(self.block, a.configs(self.block))
        for path in self.config.glob('*.yaml'):
            with self.subTest(name=path.name):
                text = path.read_text()
                self.assertFalse(text.lstrip().startswith('{'))
                path.write_text('# local settings\n' + text)
                self.assertEqual(a.configs(self.block), baseline['configs'])
                a.write_json(path, a.read_config(path))
        self.cli.rename(self.config / 'cli.json')
        self.assertEqual(a.snapshot(self.block, a.configs(self.block)), baseline)

    def test_backend_config_legacy_and_conflict(self):
        target = self.block / 'base-launch.json'
        config = a.read_config(F / 'base-launch.yaml')
        a.write_json(target, config)
        self.assertEqual(driver._launch(self.block, None)[0], config['default'])
        a.write_config(target.with_suffix('.yaml'), config)
        with self.assertRaisesRegex(a.HarnessError, '同时存在'):
            driver._launch(self.block, None)

    def test_cli_legacy_key_and_ambiguous_pair(self):
        key = 'synthetic-key-123'
        legacy = self.config / 'cli.json'
        a.write_json(legacy, dict(cli='codex', api_key=key, api_base_url='https://example.invalid/v1'))
        with self.assertRaisesRegex(a.HarnessError, '同时存在'):
            a.configs(self.block)
        self.cli.unlink()
        cfg = a.configs(self.block)
        self.assertEqual(agent_auth.credential(cfg['agents'], block=self.block), key)
        self.assertNotIn(key, a.canonical(cfg))
        a.write_config(self.cli, a.read_json(legacy))
        with self.assertRaisesRegex(ValueError, '同时存在'):
            agent_auth.credential(cfg['agents'], block=self.block)
        legacy.unlink()
        self.assertEqual(cfg, a.configs(self.block))
        self.assertEqual(self.cli.stat().st_mode & 0o777, 0o600)

    def test_private_yaml_errors_never_echo_source_or_secret(self):
        secret = 'synthetic-credential'
        for body in ('api_key: ['+secret, 'api_key: '+secret+'\napi_key: other',
                     'api_key: !!python/tuple ['+secret+']', secret+': 1\n'+secret+': 2'):
            self.cli.write_text('cli: codex\n'+body)
            with self.assertRaises(a.HarnessError) as ctx:
                a.configs(self.block)
            self.assertNotIn(secret, str(ctx.exception))
            self.assertIn('cli.yaml', str(ctx.exception))

    def test_yaml_configuration_stays_typed_and_checked(self):
        path = self.config / 'tools.yaml'
        tools = a.read_config(path)
        tools['environment'] = {'FEATURE': 'off', 'COUNT': '001', 'SITE': 'A: B # lab'}
        tools['tools']['build']['command'] = ['python3', '/adapters/tool.py', '{job}']
        a.write_config(path, tools)
        self.assertEqual(a.configs(self.block)['tools'], tools)
        for bad in ('runtime: docker\nruntime: podman', 'tools: !!python/tuple []',
                    'value: .nan', 'value: -.inf'):
            path.write_text(bad)
            with self.assertRaisesRegex(a.HarnessError, 'tools.yaml'):
                a.read_config(path)

    def test_scope_draft_is_yaml_and_frozen_scope_remains_json(self):
        project = self.config / 'project.yaml'
        a.write_config(project, dict(a.read_config(project), assurance={'requirements': True}))
        cmd = [sys.executable, '-B', str(F/'harness.py'), 'scope-draft', '--block', str(self.block)]
        raw = subprocess.check_output(cmd, text=True)
        self.assertIn('requirements:\n  - source: spec', raw)
        value = config_yaml.loads(raw)
        self.assertEqual(value, json.loads(subprocess.check_output(cmd + ['--format', 'json'])))
        path = self.config / 'scope.yaml'
        self.assertFalse(path.exists())
        target = acceptance_spec({'spec'})['coverage_targets']
        target[0]['threshold'] = 90.25
        value.update(approved_by='test', coverage_targets=target)
        a.write_config(path, value)
        cfg = a.configs(self.block)
        frozen = a.snapshot(self.block, cfg)
        self.assertEqual(json.loads(a.Store(self.block).get(frozen['scope_sha'])), value)
        self.assertEqual(scope.KEY, 'contracts/approved-scope.json')
        legacy = self.config / 'scope.json'
        a.write_json(legacy, value)
        with self.assertRaisesRegex(a.HarnessError, '同时存在'):
            a.snapshot(self.block, cfg)
        path.unlink()
        self.assertEqual(a.snapshot(self.block, cfg), frozen)

    def test_private_scope_and_drafts_are_not_shared_inputs(self):
        cfg = a.configs(self.block)
        for filename in ('scope.yaml', 'scope.draft.yaml', 'scope.json', 'scope.draft.json'):
            (self.config / filename).write_text('private')
            cfg['project']['inputs']['spec'] = 'config/' + filename
            with self.subTest(filename=filename), self.assertRaisesRegex(a.HarnessError, '验收范围'):
                a.read_inputs(self.block, cfg)
