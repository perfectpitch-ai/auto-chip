"""通过真实任务启动事件验证返工路径和裁决边界。"""
from pathlib import Path
import sys
import unittest

import loops
import server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'framework/tests'))
import test_harness as fixtures
import test_plan_checks


def replay(*rows):
    """以确定的先后顺序重放并发任务，字符串表示启动，字典表示裁决。"""
    events, decisions = [], []
    for index, row in enumerate(rows):
        at = f'{index:04d}'
        if isinstance(row, str):
            events.append(dict(at=at, event='task_started:' + row))
        else:
            decisions.append(dict(at=at, **row))
    return loops.history(dict(events=events, decisions=decisions))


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
        self.s.run(100, until_stage='2')
        self.s.run(8)  # 3.5 已决定返工，3.1 尚未开始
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
        snapshot = server.snapshot(self.block)
        final, = snapshot['loops']
        route, = snapshot['task_routes']
        self.assertEqual({item['task'] for item in route},
                         {'3.1', '3.3', '3.4', '3.5.r1', '3.5.r2', '3.5.r3', '3.5'})
        starts = {(row['event'].split(':')[-1], row['at']) for row in self.s.state['events']
                  if row['event'].startswith('task_started:')}
        self.assertTrue(all(set(item) == {'task', 'at'} and (item['task'], item['at']) in starts for item in route))
        self.assertEqual(final['steps'], loop['steps'])
        self.assertTrue(final['closed'])

    def test_second_repair_closes_first_and_starts_a_new_round(self):
        self.backend.fail_rounds = 2
        self.s.run(100, until_stage='2')
        self.s.run(16)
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
        # 先结束评审的一侧先启动修改，显示实际顺序。
        starts = [e['event'].split(':')[1] for e in self.s.state['events']
                  if e['event'] in ('task_started:2.1', 'task_started:2.2')]
        self.assertCountEqual(starts[2:], ['2.1', '2.2'])
        self.assertEqual(loop['steps'], [starts[2:], ['2.3']])
        self.assertFalse(loop['closed'])

    def test_alignment_only_closes_at_confirmation(self):
        def agent(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            if task['id'] == '2.3.confirm' and task['attempt'] == 1:
                path = outbox/'contracts/confirmation.json'
                issue = dict(id='OBS-001', field='reset')
                fixtures.write_json(path, dict(fixtures.read_json(path), action='revise_both', issues=[issue]))
            return packet, outbox

        self.s.agent_backend = agent
        self.s.run(6)
        self.assertEqual(self.s.state['decisions'][-1]['verdict'], 'both')
        self.assertEqual(loops.history(self.s.state), [])
        self.s.run(1)
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['edges'], [['2.3', '2.1']])
        self.s.run(3)
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['edges'], [['2.3', '2.1'], ['2.3', '2.2']])
        self.assertFalse(loop['closed'])
        self.s.run(100, until_stage='2')
        loop, = loops.history(self.s.state)
        self.assertEqual(loop['steps'], [['2.1', '2.2'], ['2.3']])
        self.assertTrue(loop['closed'])

    def test_judge_revision_ends_before_panel_starts(self):
        test_plan_checks.PlanCheckFlow.inject(self, '2.3.judge', 'verification')
        self.s.run(100, until_stage='2')
        loop, = server.snapshot(self.block)['loops']
        self.assertEqual(loop, dict(kind='revise', edges=[['2.3.judge', '2.2']],
                                    steps=[['2.2'], ['2.3'], ['2.3.judge']], closed=True))

    def test_audit_revision_omits_reused_panel(self):
        test_plan_checks.PlanCheckFlow.inject(self, '2.6', 'design')
        self.s.run(100, until_stage='2')
        self.assertEqual(self.s.state['tasks']['2.5']['outcome'], 'REUSED')
        loop, = server.snapshot(self.block)['loops']
        self.assertEqual(loop, dict(kind='revise', edges=[['2.6', '2.1']],
                                    steps=[['2.1'], ['2.3'], ['2.3.judge'], ['2.4'], ['2.6']], closed=True))

    def test_manual_replan_both_from_audit_uses_wait_snapshot(self):
        test_plan_checks.PlanCheckFlow.inject(self, '2.6', 'both', ask=True)
        self.s.run(100, until_stage='2')
        self.s.resume('不修改原始要求', route='replan-both')
        self.assertEqual(server.snapshot(self.block)['loops'], [])
        self.s.run(100, until_stage='2')
        loop, = server.snapshot(self.block)['loops']
        self.assertEqual(loop, dict(kind='manual', edges=[['2.6', '2.1'], ['2.6', '2.2']],
                                    steps=[['2.1', '2.2'], ['2.3'], ['2.3.judge'], ['2.4', '2.5'], ['2.6']],
                                    closed=True))
        self.assertEqual(loops.history(self.s.state), [])

    def test_amended_spec_from_judge_restarts_input_check(self):
        test_plan_checks.PlanCheckFlow.inject(self, '2.3.judge', 'both', ask=True)
        self.s.run(100, until_stage='2')
        with (self.block/'inputs/BlockSPEC.md').open('a') as stream:
            stream.write('SPEC-001 复位优先。')
        self.s.resume('明确复位优先级', accept_changes=True)
        self.s.run(100, until_stage='2')
        loop, = server.snapshot(self.block)['loops']
        self.assertEqual(loop, dict(kind='manual', edges=[['2.3.judge', '1']],
                                    steps=[['1'], ['2.1', '2.2'], ['2.3'], ['2.3.judge']], closed=True))

    def test_panel_overlap_recheck_and_next_round_do_not_pollute_previous_round(self):
        design = dict(stage='2.4', action='revise', batches={'revise_design_plan': ['A']})
        verification = dict(stage='2.5', action='revise', batches={'revise_verification_plan': ['B']})
        rows = [design, '2.1', '2.5', dict(stage='2.5', action='supplement', recheck=True),
                '2.5.r2', '2.5', verification, '2.2', '2.3.request', '2.3.offer', '2.3.confirm',
                '2.3.judge', '2.4.r1', '2.5.r1', '2.4', design, '2.1', '2.5']
        first, recheck, second = replay(*rows)
        self.assertEqual(first['edges'], [['2.4', '2.1'], ['2.5', '2.2']])
        self.assertEqual(first['steps'], [['2.1', '2.2'], ['2.3'], ['2.3.judge'], ['2.4', '2.5']])
        self.assertFalse(first['closed'])
        self.assertEqual(recheck, dict(kind='recheck', edges=[['2.5', '2.5']], steps=[['2.5']], closed=True))
        self.assertEqual(second, dict(kind='revise', edges=[['2.4', '2.1']], steps=[['2.1']], closed=False))
        first, _, second = replay(*rows, dict(stage='2.5', action='advance'))
        self.assertTrue(first['closed'])
        self.assertFalse(second['closed'])

    def test_interface_batch_joins_at_real_request_not_earlier(self):
        rows = [dict(stage='2.4', action='revise', batches={'revise_interface': ['A']}),
                dict(stage='2.5', action='revise', batches={'revise_verification_plan': ['B']}), '2.2']
        loop, = replay(*rows)
        self.assertEqual(loop['edges'], [['2.5', '2.2']])
        loop, = replay(*rows, '2.3.request', '2.3.confirm', '2.4', '2.5',
                       dict(stage='2.4', action='advance'), dict(stage='2.5', action='advance'))
        self.assertCountEqual(loop['edges'], [['2.4', '2.3'], ['2.5', '2.2']])
        self.assertEqual(loop['steps'], [['2.2'], ['2.3'], ['2.4', '2.5']])
        self.assertTrue(loop['closed'])

    def test_legacy_unscoped_audit_never_claims_nested_revision_targets(self):
        audit, judge = replay(dict(stage='2.6', action='revise', verdict=None), '2.1', '2.3.request',
                              '2.3.judge', dict(stage='2.3.judge', action='revise', verdict='verification'),
                              '2.2', '2.3.request', '2.3.judge', dict(stage='2.3.judge', action='review'),
                              '2.5', '2.6', dict(stage='2.6', action='advance'))
        self.assertEqual(audit['edges'], [['2.6', '2.1']])
        self.assertEqual(judge['edges'], [['2.3.judge', '2.2']])
        self.assertTrue(audit['closed'] and judge['closed'])
        self.assertEqual(replay(dict(stage='2.6', action='revise', verdict='design'),
                                '2.2', '2.3.request', '2.3.judge', '2.1'), [])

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
