"""A derived YAML file must work through CLI selection, Base restart and sign-off."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
import harness
from capabilities import artifacts as a
from engine.authorization import check_workspace
from engine.controller import Controller
from engine.recipes import ids


class CustomWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.framework = root / 'framework'
        self.block = root / 'block'
        shutil.copytree(F, self.framework, ignore=shutil.ignore_patterns('__pycache__'))
        self.backend = SyntheticBackend()
        self.recipes = self.framework/'workflows'
        self.extra = {'from': '3.1', 'to': '3.3',
                      'files': {'engineering/design/dut.sv': {'format': 'text'}}}
        phases = a.read_config(self.recipes/'collab.yaml')['phases']
        phases['设计与验证协作'][0]['limit'] = 1
        self.custom = dict(profile='collab', phases=phases, handoffs=[self.extra])
        a.write_config(self.recipes/'small-ip.yaml', self.custom)

    def agent(self, block, framework, state, task):
        check_workspace(block, state, task, framework=framework)
        return self.backend.agent(block, framework, state, task)

    def controller(self, *args):
        return Controller(self.block, self.framework, self.agent, self.backend.eda)

    def invoke(self, command, *args, code=0):
        output = StringIO()
        with patch.object(harness, 'FRAMEWORK', self.framework), patch.object(harness, 'Controller', self.controller):
            with redirect_stdout(output), redirect_stderr(output):
                status = harness.main([command, '--block', str(self.block), *args])
        self.assertEqual(status, code, output.getvalue())
        return json.loads(output.getvalue())

    def initialize(self, selected='small-ip'):
        result = self.invoke('init', '--name', 'ip', '--flow', selected)
        self.assertEqual(result['workflow_id'], selected)
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        path = self.block/'config/project.yaml'
        a.write_config(path, dict(a.read_config(path), max_agent_calls=80, max_storage_bytes=200_000_000))

    def test_yaml_only_profile_runs_both_gpt_reviews_and_recovers_after_pause(self):
        self.assertIn('small-ip', ids(self.framework))
        self.initialize()
        self.assertEqual(self.invoke('status')['workflow_id'], 'small-ip')
        # Fresh synthetic blocks have no production credentials or EDA binaries.
        with patch.object(harness.agent_runner, 'preflight', return_value=['offline']), \
                patch.object(harness.eda_runner, 'preflight', return_value=[]):
            doctor = self.invoke('doctor', code=2)
        self.assertEqual(doctor['workflow_id'], 'small-ip')
        self.assertIn(self.extra, doctor['handoffs'])
        self.assertGreater(len(doctor['handoffs']), 1)
        started = self.invoke('run', '--max-steps', '3')
        self.assertEqual(started['flow'], 'collab')
        self.assertEqual(started['workflow_id'], 'small-ip')
        self.assertEqual(started['tasks']['3.1'], 'DONE')
        self.assertEqual(started['tasks']['3.2'], 'PENDING')
        self.invoke('pause')
        self.assertEqual(self.invoke('run')['status'], 'PAUSED')
        self.invoke('resume')
        completed = self.invoke('run', '--max-steps', '100')
        self.assertEqual(completed['run_id'], started['run_id'])
        self.assertEqual(completed['status'], 'COMPLETE')
        self.assertEqual(completed['acceptance']['acceptance_status'], 'PASS')
        self.assertNotIn('1', self.backend.agent_calls)
        for key in ('2.criteria', '3.plan.gpt', '3.5.audit', '3.exit.gpt'):
            self.assertEqual(self.backend.agent_calls.count(key), 1)
        self.assertNotIn('gemini', a.canonical(doctor['handoffs']))
        self.assertFalse(any(k.endswith('.gemini') for k in completed['tasks']))
        self.assertEqual(completed['tasks']['3.mutation'], 'DONE')
        ctl = self.controller()
        self.assertEqual(a.read_json(ctl.run_dir/'manifest.json')['workflow_id'], 'small-ip')
        self.assertEqual(a.read_json(ctl.run_dir/'config.snapshot.json')['workflow']['flow'], 'small-ip')

    def test_cli_override_pins_id_even_if_both_files_share_profile(self):
        self.initialize('collab')
        self.invoke('run', '--flow', 'small-ip')
        self.assertIn('固定', self.invoke('run', '--flow', 'collab', code=1)['error'])
        self.assertEqual(self.invoke('run')['workflow_id'], 'small-ip')
        state = self.controller().state
        self.assertEqual(state['baseline']['configs']['workflow']['flow'], 'collab')
        self.assertEqual(state['baseline']['workflow_id'], 'small-ip')
        self.assertEqual(state['baseline']['flow'], 'collab')
        with self.assertRaises(a.NeedsHuman):
            check_workspace(self.block, dict(state, workflow_id='collab'), state['tasks']['1'], framework=self.framework)
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 新版规格。')
        self.assertEqual(self.invoke('run', code=2)['wait']['category'], 'changed')
        self.invoke('resume', '--accept-changes', '--resolution', '更新原文')
        self.assertEqual(self.controller().workflow_id, 'small-ip')
        self.assertEqual(self.controller().program.limits['authors'], 1)

    def test_assured_profile_and_role_permissions_cannot_be_bypassed(self):
        with self.assertRaisesRegex(a.HarnessError, '三模型'):
            self.controller().initialize('strict', assured=True, flow='small-ip')
        self.assertFalse((self.block/'config/project.yaml').exists())
        a.write_config(self.recipes/'unsafe.yaml', dict(self.custom, handoffs=[dict(self.extra, to='3.2')]))
        with self.assertRaises(a.HarnessError):
            self.controller().initialize('unsafe', flow='unsafe')
        self.assertFalse((self.block/'config/project.yaml').exists())
        a.write_config(self.recipes/'three.yaml', dict(profile='classic'))
        self.assertEqual(self.controller().initialize('strict', assured=True, flow='three')['flow'], 'classic')
        with self.assertRaisesRegex(a.HarnessError, '三模型'):
            self.controller().start(flow='small-ip')

    def test_reject_changed_policy_and_project_alias_on_resume(self):
        self.initialize()
        self.invoke('run')
        path = self.block/'config/workflow.yaml'
        a.write_config(path, dict(a.read_config(path), flow='collab'))
        with self.assertRaisesRegex(a.HarnessError, 'workflow.flow'):
            self.controller().resume('不能更换同类配方', accept_changes=True)
        a.write_config(self.recipes/'small-ip.yaml', dict(profile='classic'))
        with self.assertRaisesRegex(a.HarnessError, '执行策略'):
            self.controller()

    def test_cli_override_cannot_discard_project_scenarios(self):
        self.initialize()
        path = self.block/'config/workflow.yaml'
        case = dict(id='SC-001', requirement_id='SPEC-001', source_ref='sources/BlockSPEC.md#L1',
                    stimulus='同步复位拉高一拍', expected='上升沿后 count=0', mutation=True)
        a.write_config(path, dict(a.read_config(path), required_scenarios=[case]))
        self.assertIn('required_scenarios', self.invoke('run', '--flow', 'classic', code=1)['error'])
        self.assertFalse((self.block/'state/state.json').exists())
