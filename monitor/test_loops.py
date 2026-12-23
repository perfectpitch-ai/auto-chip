"""通过真实任务启动事件验证返工路径和裁决边界。"""
from pathlib import Path
import sys
import unittest

import loops
import server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'framework/tests'))
import test_harness as fixtures


class LoopHistoryTests(unittest.TestCase):
    setUp = fixtures.HarnessTests.setUp
    tearDown = fixtures.HarnessTests.tearDown

    def initial_votes(self, votes):
        def agent(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            vote = votes.get(task['id']) or votes.get(task.get('review_group'))
            if task['attempt'] == 1 and vote:
                packet['review']['verdict'] = vote
            return packet, outbox
        self.s.agent_backend = agent

    def test_no_loops_for_normal_parallel_work_and_reviews(self):
        self.assertEqual(server.snapshot(self.block)['loops'], [])
        self.s.run(100)
        self.assertEqual(server.snapshot(self.block)['loops'], [])

    def test_repair_appears_on_start_and_closes_only_after_decision(self):
        self.backend.fail_rounds = 1
        self.s.run(22)  # 3.5 已决定返工，3.1 尚未开始
        self.assertEqual(server.snapshot(self.block)['loops'], [])
        self.s.run(1)
        loop, = server.snapshot(self.block)['loops']
        self.assertEqual(loop['kind'], 'repair')
        self.assertEqual(loop['edges'], [['3.5', '3.1']])
        self.assertEqual(loop['steps'], [['3.1']])
        self.assertFalse(loop['closed'])
        self.s.run(5)  # 构建、回归、三张评审票
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['steps'], [['3.1'], ['3.3'], ['3.4'], ['3.5']])
        self.assertFalse(loop['closed'])
        self.s.run(2)
        final, = server.snapshot(self.block)['loops']
        self.assertEqual(final['steps'], loop['steps'])
        self.assertTrue(final['closed'])

    def test_second_repair_closes_first_and_starts_a_new_round(self):
        self.backend.fail_rounds = 2
        self.s.run(30)
        first, second = loops.history(self.s.state)
        self.assertTrue(first['closed'])
        self.assertFalse(second['closed'])
        self.assertEqual(second['steps'], [['3.1']])
        self.s.run(100)
        self.assertEqual([r['closed'] for r in loops.history(self.s.state)], [True, True])

    def test_parallel_plan_revisions_merge_before_interface_negotiation(self):
        self.initial_votes({'2.4': 'revise_design_plan', '2.5': 'revise_verification_plan'})
        self.s.run(19)
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['kind'], 'revise')
        self.assertCountEqual(loop['edges'], [['2.4', '2.1'], ['2.5', '2.2']])
        self.assertEqual(loop['steps'], [['2.1', '2.2'], ['2.3']])
        self.assertFalse(loop['closed'])

    def test_single_dissent_rechecks_only_the_panel(self):
        self.initial_votes({'3.5.r1': 'design'})
        self.s.run(100)
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['kind'], 'recheck')
        self.assertEqual(loop['edges'], [['3.5', '3.5']])
        self.assertEqual(loop['steps'], [['3.5']])
        self.assertTrue(loop['closed'])

    def test_legacy_verdict_needs_actual_dispatch_and_no_batches_field(self):
        for stage, action, verdict, target in [('2.5', 'revise', 'revise_verification_plan', '2.2'),
                                                ('3.5', 'repair', 'verification', '3.2')]:
            decision = dict(at='1', stage=stage, action=action, verdict=verdict)
            state = dict(events=[], decisions=[decision])
            self.assertEqual(loops.history(state), [])
            state['events'].append(dict(at='2', event='task_started:' + target))
            self.assertEqual(loops.history(state)[0]['edges'], [[stage, target]])
            decision['batches'] = {}
            self.assertEqual(loops.history(state), [])

    def test_verification_repair_skips_design(self):
        self.backend.fail_rounds = 1
        self.initial_votes({'3.5': 'verification'})
        self.s.run(100)
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['edges'], [['3.5', '3.2']])
        self.assertEqual(loop['steps'], [['3.2'], ['3.3'], ['3.4'], ['3.5']])

    def test_supplement_and_manual_rerun(self):
        self.backend.coverage = 20
        self.backend.false_ready = True
        self.s.run(100)
        loop, = server.snapshot(self.block)['loops']
        self.assertEqual(loop['kind'], 'supplement')
        self.assertEqual(loop['edges'], [['3.5', '3.3']])
        self.s.resume('批准重新测试', route='retest')
        self.s.run(1)
        first, second = server.snapshot(self.block)['loops']
        self.assertEqual(first, loop)
        self.assertEqual(second, dict(kind='manual', edges=[['3.5', '3.3']],
                                      steps=[['3.3']], closed=False))
        self.assertEqual(loops.history(self.s.state), [first])  # 缺少原暂停快照，不猜测人工回退

    def test_seed_extension_is_a_regression_self_loop(self):
        state = dict(events=[dict(at='1', event='seed_extension_scheduled'),
                             dict(at='2', event='task_started:3.4')],
                     decisions=[dict(at='3', stage='3.4', action='review')])
        loop, = loops.history(state)
        self.assertEqual(loop, dict(kind='seeds', edges=[['3.4', '3.4']],
                                    steps=[['3.4']], closed=True))
