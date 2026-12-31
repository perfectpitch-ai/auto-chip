"""合成后端验证实际 CLI 选择、工作区与断点恢复。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
import harness
from capabilities.agents import agent_runner
from capabilities import artifacts as a
from engine.controller import Controller, definitions


class FlowSelection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'block'
        self.backend = SyntheticBackend()
        self.s = self.controller()
        self.s.initialize('paired', flow='collab')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        cfg = a.read_config(self.block/'config/project.yaml')
        cfg.update(max_agent_calls=100, max_storage_bytes=100_000_000)
        a.write_config(self.block/'config/project.yaml', cfg)

    def controller(self):
        return Controller(self.block, F, self.backend.agent, self.backend.eda)

    def test_cli_first_run_selects_and_pins_classic(self):
        def invoke(command, *args, code=0):
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                result = harness.main([command, '--block', str(self.block), *args])
            self.assertEqual(result, code, out.getvalue())
            return json.loads(out.getvalue())

        self.assertEqual(invoke('status')['flow'], 'collab')
        def synthetic(block, framework, state, task, *, authorize, owner):
            authorize(block, state, task, framework=framework)
            return self.backend.agent(block, framework, state, task)
        with patch.object(agent_runner, 'run', side_effect=synthetic):
            result = invoke('run', '--flow', 'classic')
            self.assertIn('2.6', result['tasks'])
            self.assertEqual(invoke('run')['flow'], 'classic')
            self.assertEqual(invoke('status')['flow'], 'classic')
            self.assertIn('固定', invoke('run', '--flow', 'collab', code=1)['error'])
        ctl = self.controller()
        self.assertEqual(ctl.state['baseline']['flow'], 'classic')
        self.assertEqual(a.read_json(ctl.run_dir/'config.snapshot.json')['workflow']['flow'], 'classic')
        self.assertEqual(a.configs(self.block)['workflow']['flow'], 'collab')
        self.assertEqual(ctl.run(100)['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(len([k for k in ctl.state['tasks'] if '.r' in k and k[-1].isdigit()]), 9)

    def test_old_state_remains_classic_after_rebaseline(self):
        config = self.block/'config/workflow.yaml'
        policy = a.read_config(config)
        policy.pop('flow')
        a.write_config(config, policy)
        self.assertEqual(self.s.selected_flow(), 'collab-direct')
        self.s.start(flow='classic')
        state = self.s.state
        state.pop('flow')
        state['baseline'] = dict(a.snapshot(self.block, a.configs(self.block)), framework_hash='0'*64)
        a.write_json(self.s.state_path, state)
        ctl = self.controller()
        self.assertEqual(ctl.summary()['flow'], 'classic')
        self.assertEqual(ctl.run()['wait']['category'], 'changed')
        ctl.resume('更新框架', accept_changes=True)
        self.assertEqual(set(ctl.state['tasks']), set(definitions('classic')))
        self.assertEqual(ctl.run(1)['flow'], 'classic')

    def test_assured_cannot_drop_required_reviews_or_switch_on_resume(self):
        other = Controller(self.block.parent/'strict', F)
        with self.assertRaisesRegex(a.HarnessError, '三模型'):
            other.initialize('strict', assured=True, flow='collab')
        self.assertEqual(other.initialize('strict', assured=True)['flow'], 'classic')
        with self.assertRaisesRegex(a.HarnessError, '三模型'):
            other.run(flow='collab')
        self.s.run(1)
        path = self.block/'config/workflow.yaml'
        a.write_config(path, dict(a.read_config(path), flow='classic'))
        self.assertEqual(self.s.run(1)['wait']['category'], 'changed')
        with self.assertRaisesRegex(a.HarnessError, 'workflow.flow'):
            self.s.resume('切换', accept_changes=True)
        a.write_config(path, dict(a.read_config(path), flow='collab'))
        self.s.resume('恢复原配置')
        self.assertEqual(self.s.run(1)['tasks']['2.criteria'], 'DONE')
        self.assertEqual(self.backend.agent_calls.count('2.criteria'), 1)

    def test_retired_workflow_cannot_start_or_be_inherited(self):
        from engine.recipes import ids, profile
        self.assertEqual(ids(F), ('classic', 'collab', 'collab-direct', 'hierarchical', 'infinity'))
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(a.HarnessError):
                self.s.start(flow='dual')
            a.write_config(Path(temp)/'workflows/old.yaml', dict(profile='dual'))
            with self.assertRaises(a.HarnessError):
                profile('old', temp)
            self.assertFalse(self.s.state_path.exists())

    def test_archived_checkpoint_is_not_converted_to_a_new_run(self):
        self.s.start()
        for old, reason in [(dict(flow='dual'), '原发布版本'), (dict(flow='hierarchical'), '运行基线'),
                            (dict(unit_context={'revision': 1}), '父 Block')]:
            a.write_json(self.s.state_path, dict(self.s.state, **old))
            before = self.s.state_path.read_bytes()
            with self.subTest(old=old), self.assertRaisesRegex(a.HarnessError, reason):
                self.controller()
            self.assertEqual(before, self.s.state_path.read_bytes())
