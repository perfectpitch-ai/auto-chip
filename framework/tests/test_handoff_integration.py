"""用合成作者与工具验证文件交接，实际运行工作流、检查点和冻结交付。"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
from capabilities import artifacts as a
from engine import driver
from engine.controller import Controller


EXTRA = 'engineering/verification/extra.json'


class HandoffIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve()/'block'
        self.backend = SyntheticBackend()
        self.extra = None
        self.eda_calls = []
        self.controller().initialize('demo', flow='collab')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=100, max_storage_bytes=100_000_000))
        self.workflow = self.block/'config/workflow.yaml'
        a.write_config(self.workflow, dict(a.read_config(self.workflow), paired_reviews=False))

    def configure(self, to='3.3'):
        rule = {'from': '3.2', 'to': to,
                'files': {EXTRA: {'format': 'json', 'required_keys': ['checks']}}}
        if to == '4':
            rule['check_only'] = True
        a.write_config(self.workflow, dict(a.read_config(self.workflow), handoffs=[rule]))

    def controller(self):
        return Controller(self.block, F, self.agent, self.eda)

    def agent(self, block, framework, state, task):
        packet, out = self.backend.agent(block, framework, state, task)
        if task['id'] == '3.2' and self.extra is not None:
            (out/EXTRA).write_text(self.extra)
            packet['artifacts'].append(dict(name=EXTRA, path=EXTRA, kind='engineering'))
        return packet, out

    def eda(self, block, framework, state, task):
        self.eda_calls.append(task['id'])
        return self.backend.eda(block, framework, state, task)

    def assert_blocked_before_eda(self, result):
        self.assertEqual(result['status'], 'NEEDS_HUMAN', result['wait'])
        self.assertEqual(result['wait']['category'], 'handoff', result['wait'])
        self.assertIn(EXTRA, result['wait']['reason'])
        self.assertEqual(self.eda_calls, [])

    def test_missing_file_survives_reopen_and_retry_reissues_only_the_producer(self):
        self.configure()
        with driver.scope(self.block):
            ctl = self.controller()
            first = ctl.run(100, until_stage='2')
            self.assertEqual(first['tasks']['3.sync'], 'DONE')
            snapshot = a.read_json(ctl.run_dir/'config.snapshot.json')['workflow']
            self.assertTrue(any(EXTRA in rule['files'] for rule in snapshot['handoffs']))
            for key in ('3.1', '3.2'):
                task = ctl.state['tasks'][key]
                contract = a.read_json(a.task_workspace(self.block, task)/'input/task.json')
                self.assertNotIn('docs/共同输入基线.md', contract['input_files'])
                rules = [r['files'][EXTRA] for r in contract['handoffs'] if EXTRA in r['files']]
                expected = [{'format': 'json', 'required_keys': ['checks']}] if key == '3.2' else []
                self.assertEqual(rules, expected)
        with driver.scope(self.block):
            ctl = self.controller()
            self.assert_blocked_before_eda(ctl.run(100))
            ctl.resume('仅重试交接，不派发上游')
            self.assert_blocked_before_eda(ctl.run(100))
        self.extra = '{"checks": ["CHK-001"]}'
        with driver.scope(self.block):
            ctl = self.controller()
            ctl.resume('补交验证侧检查表', retry=True)
            result = ctl.run(100)
            self.assertEqual(result['run_id'], first['run_id'])
            self.assertEqual(result['status'], 'COMPLETE', result['wait'])
            self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
            self.assertEqual(ctl.state['artifacts'][EXTRA]['attempt'], 2)
        self.assertEqual(self.backend.agent_calls.count('3.1'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 2)
        self.assertEqual(self.eda_calls, ['3.3', '3.4'])

    def test_malformed_json_blocks_consumer(self):
        self.configure()
        self.extra = '{"checks":'
        self.assert_blocked_before_eda(self.controller().run(100))

    def test_valid_json_missing_required_field_blocks_consumer(self):
        self.configure()
        self.extra = '{"unrelated": []}'
        self.assert_blocked_before_eda(self.controller().run(100))

    def test_edited_content_object_fails_even_when_public_copy_is_valid(self):
        self.configure()
        self.extra = '{"checks": ["CHK-001"]}'
        ctl = self.controller()
        ctl.run(100, until_stage='2')
        sha = ctl.state['artifacts'][EXTRA]['sha256']
        path = a.Store(self.block).base/sha[:2]/sha
        a.atomic_write(path, '{"checks": []}')
        self.assertEqual(a.artifact_path(ctl.run_dir, EXTRA).read_text(), self.extra)
        self.assert_blocked_before_eda(self.controller().run(100))

    def test_removing_handoff_after_start_requires_rebaseline(self):
        original = a.read_config(self.workflow)
        self.configure()
        self.controller().run(1)
        a.write_config(self.workflow, original)
        result = self.controller().run(100)
        self.assertEqual(result['wait']['category'], 'changed')
        self.assertEqual(self.backend.agent_calls, ['1'])

    def test_delivery_checks_frozen_files_and_reports_fail_without_another_loop(self):
        self.configure(to='4')
        ctl = self.controller()
        result = ctl.run(8)
        self.assertEqual(result['tasks']['3.5'], 'DONE')
        self.assertEqual(result['tasks']['4'], 'PENDING')
        # 冻结之后，即使在当前材料中补上一份合法文件，也不能补签本轮交付。
        ctl.artifact(EXTRA, '{"checks": ["CHK-001"]}', ctl.state['tasks']['3.2'])
        self.assertNotIn(EXTRA, ctl.state['approved_snapshot']['artifacts'])
        result = ctl.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['tasks']['4'], 'DONE')
        self.assertEqual(result['acceptance']['acceptance_status'], 'FAIL')
        self.assertIn(EXTRA, ' '.join(result['acceptance']['failures']))
        self.assertEqual(self.eda_calls, ['3.3', '3.4'])
