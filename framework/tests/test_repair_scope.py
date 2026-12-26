"""Version-bound single-author repairs through the actual scheduler and checkpoints."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paired_flow as fixtures
from test_harness import F
from capabilities import artifacts as a
from engine import driver
from engine.controller import Controller
from engine.nodes import repair


class RepairScope(unittest.TestCase):
    setUp = fixtures.PairedFlow.setUp
    agent = fixtures.PairedFlow.agent

    def test_reuse_survives_base_restart_and_repeated_failure_reopens_both(self):
        self.failing = {('3.plan.gpt', 1), ('3.plan.gpt', 2)}
        with driver.scope(self.block):
            state = self.s.run(8)
            self.assertEqual(state['tasks']['3.1'], 'DONE')
            self.assertEqual(state['tasks']['3.2'], 'PENDING')
            self.assertEqual(self.backend.regressions, 0)
        with driver.scope(self.block):
            resumed = Controller(self.block, F, self.agent, self.backend.eda)
            result = resumed.run(100)
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.agent_calls.count('3.1'), 2)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 3)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 3)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gemini'), 3)
        self.assertEqual(self.backend.regressions, 1)

    def test_stale_author_submission_cannot_be_reused(self):
        self.failing = {('3.plan.gpt', 1)}
        self.s.run(7)
        task = self.s.state['tasks']['3.1']
        a.write_json(a.task_directory(self.block, self.s.state, task)/'submission.json', {})
        result = self.s.run(100)
        self.assertIn('原始提交', result['wait']['reason'])
        self.assertEqual(self.backend.regressions, 0)
        self.assertIsNone(result['acceptance'])

    def test_disagreement_and_spec_conflicts_have_no_single_owner(self):
        issue = dict(category='missing_check', suggested_side='verification')
        for other in [dict(issue,suggested_side='design'),dict(issue,suggested_side='both'),
                      dict(issue,category='spec_conflict'),dict(issue,suggested_side='unknown')]:
            self.assertIsNone(repair.owner([issue,other]))

    def test_interface_edit_reopens_both_before_any_new_review(self):
        self.backend.fail_rounds = 1
        def changed(block, framework, state, item):
            packet, outbox = self.agent(block,framework,state,item)
            if item['id']=='3.1' and item['attempt']==2:
                rtl = outbox/'engineering/design/dut.sv'
                rtl.write_text(rtl.read_text().replace('input logic a','input logic a, input logic b'))
            return packet, outbox
        self.s.agent_backend = changed
        result = self.s.run(100)
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.agent_calls.count('3.1'), 3)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 2)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 2)
        self.assertIn('接口', self.s.state['collab']['messages'][1]['blocked'][0])

    def test_blocked_semantic_check_never_dispatches_authors_until_rechecked(self):
        def blocked(block,framework,state,item):
            packet,out = self.agent(block,framework,state,item)
            if item['id'] == '2.criteria':
                if item['attempt'] == 1:
                    packet.update(status='BLOCKED', notes='SPEC 复位优先级不确定',artifacts=[])
                else:
                    self.assertIn('第1行', (out.parent/'input/feedback/input-clarification.json').read_text())
            return packet,out
        self.s.agent_backend = blocked
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'spec')
        self.assertEqual(self.backend.agent_calls, ['2.criteria'])
        with self.assertRaises(a.HarnessError):
            self.s.resume('直接执行', route='replan-both')
        self.s.resume('保留原文，请复核第1行', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.agent_calls[:2], ['2.criteria','2.criteria'])
