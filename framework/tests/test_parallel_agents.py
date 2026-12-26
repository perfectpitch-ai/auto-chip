"""用线程屏障验证真实重叠，不依赖睡眠时长或模型响应速度。"""
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_review as votes
from capabilities import artifacts as a
from engine.controller import Controller


class ParallelAgents(unittest.TestCase):
    def setUp(self):
        votes.IssueReviewFlow.setUp(self)
        self.configure(6)

    tearDown = votes.IssueReviewFlow.tearDown
    enhanced = votes.IssueReviewFlow.enhanced

    def configure(self, width):
        path = self.block / 'config/workflow.yaml'
        cfg = a.read_config(path)
        if width is None:
            cfg.pop('max_parallel_agents')
        else:
            cfg['max_parallel_agents'] = width
        a.write_config(path, cfg)

    def test_independent_authors_and_reviewers_overlap_with_single_writer(self):
        groups = [('2.1', '2.2'), ('3.1', '3.2')]
        groups.append(tuple(f'{g}.r{i}' for i in range(1,4) for g in ('2.4','2.5')))
        groups.append(tuple(f'3.5.r{i}' for i in range(1,4)))
        barriers = {ids: threading.Barrier(len(ids), timeout=10) for ids in groups}
        owner = threading.get_ident()
        save = self.s.save

        def checkpoint(event):
            self.assertEqual(threading.get_ident(), owner)
            save(event)

        def run(block, framework, state, task):
            ids = next((ids for ids in groups if task['id'] in ids), None)
            if ids:
                self.assertIsNot(state, self.s.state)
                self.assertIs(task, state['tasks'][task['id']])
                self.assertEqual({k for k, t in state['tasks'].items() if t['status'] == 'RUNNING'}, set(ids))
                for k in ids:
                    self.assertEqual(state['tasks'][k]['charged_attempt'], task['attempt'])
                state['counters']['steps'] = -1
                if task['kind'] == 'agent':
                    state['sessions'][task['role']] = 'thread-' + task['role']
                else:
                    self.assertIn('逐问题评审任务', task['purpose'])
                barriers[ids].wait()
            else:
                self.assertEqual(threading.get_ident(), owner)
            return self.backend.agent(block, framework, state, task)

        self.s.agent_backend = run
        with patch.object(self.s, 'save', side_effect=checkpoint):
            result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['counters'], dict(steps=25, agent_calls=19, sequence=25))
        self.assertEqual(len(self.s.state['sessions']), 4)
        for ids in groups:
            order = [self.s.state['tasks'][k]['completed_order'] for k in ids]
            self.assertEqual(len(set(order)),len(ids))
            if len(ids) < 6:
                self.assertEqual(order, sorted(order))

    def test_config_and_step_bounds(self):
        for value in (0, 7, True, '2'):
            self.configure(value)
            with self.assertRaisesRegex(a.HarnessError, 'max_parallel_agents'):
                a.configs(self.block)
        self.configure(2)
        self.s.run(7)
        self.assertEqual(len(self.s.next_batch(10)), 2)
        self.assertEqual(len(self.s.next_batch(1)), 1)
        self.s.run(2)
        self.assertEqual(self.backend.agent_calls.count('2.4.r3'), 0)
        self.assertEqual(self.s.state['counters']['steps'], 9)
        self.assertIn('2.5.r1',self.backend.agent_calls)
        self.s.run(2)
        self.s.run(1)
        self.assertEqual(self.s.state['tasks']['2.4']['status'], 'PENDING')
        self.assertEqual(self.backend.agent_calls.count('2.4.r3'), 1)

    def test_legacy_config_keeps_serial_dispatch(self):
        self.configure(None)
        with patch('capabilities.agents.agent_runner.execute_parallel', side_effect=AssertionError('unexpected parallelism')):
            self.assertEqual(self.s.run(100)['status'], 'COMPLETE')

    def test_refill_defers_when_an_active_seat_rebuilds_its_input_directory(self):
        self.configure(2)
        inventory = a.inventory
        scans = []

        def inspect(block):
            active = sum(t['kind'] == 'review' and t['status'] == 'RUNNING'
                         for t in self.s.state['tasks'].values())
            if active and not scans:
                scans.append('raced')
                raise FileNotFoundError('input')
            if scans:
                scans.append('checked')
            return inventory(block)

        with patch.object(a, 'inventory', side_effect=inspect):
            result = self.s.run(100, until_stage='2')
        self.assertEqual(scans[:2], ['raced', 'checked'])
        self.assertEqual(result['tasks']['2.6'], 'DONE', result['wait'])
        for group in ('2.4', '2.5'):
            for seat in range(1, 4):
                self.assertEqual(self.backend.agent_calls.count(f'{group}.r{seat}'), 1)

    def test_calls_reserved_before_launch_cannot_overspend(self):
        path = self.block / 'config/project.yaml'
        a.write_config(path, dict(a.read_config(path), max_agent_calls=8))
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['failed_tasks'], ['2.4.r2','2.4.r3','2.5.r1','2.5.r2','2.5.r3'])
        self.assertEqual(result['counters']['agent_calls'], 8)
        self.assertEqual(len(self.backend.agent_calls), 8)
        self.assertEqual(result['tasks']['2.4.r1'], 'DONE')

    def test_pause_mid_batch_keeps_all_started_results(self):
        def run(block, framework, state, task):
            if task['id'] == '2.1':
                a.write_json(block / 'state/pause-request.json', {})
            return self.backend.agent(block, framework, state, task)

        self.s.agent_backend = run
        result = self.s.run(3)
        self.assertEqual(result['status'], 'PAUSED')
        self.assertCountEqual(self.backend.agent_calls, ['1', '2.1', '2.2'])
        self.assertEqual([result['tasks'][key] for key in ('2.1', '2.2')], ['DONE', 'DONE'])
        self.s.resume()
        self.assertEqual(self.s.run(1)['tasks']['2.3.request'], 'DONE')

    def test_retry_only_failed_seats_after_restart(self):
        def run(block, framework, state, task):
            packet, box = self.backend.agent(block, framework, state, task)
            if task['attempt'] == 1:
                if task['id'] == '2.4.r1':
                    raise a.HarnessError('offline')
                if task['id'] == '2.4.r3':
                    packet['basis_hash'] = '0' * 64
            return packet, box

        self.s.agent_backend = run
        result = self.s.run(100)
        self.assertEqual(result['wait']['failed_tasks'], ['2.4.r1', '2.4.r3'])
        locked = self.s.state['tasks']['2.4.r2']['submission_hash']
        self.s = Controller(self.block, votes.F, run, self.backend.eda)
        self.s.resume('retry failed reviewers', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['counters']['agent_calls'], 21)
        self.assertEqual([self.backend.agent_calls.count('2.4.r'+str(i)) for i in (1, 2, 3)], [2, 1, 2])
        self.assertEqual(self.s.state['tasks']['2.4.r2']['submission_hash'], locked)

    def test_both_plan_groups_contribute_before_one_revision(self):
        def inject(task, data, plan):
            if task['review_group'] == '3.5':
                return
            if task['attempt'] == 1:
                route = 'revise_design_plan' if task['review_group'] == '2.4' else 'revise_verification_plan'
                data.update(verdict=route, findings=[votes.finding(data, route),
                            votes.finding(data, 'revise_interface', 'interface_error', column=2)])
            else:
                self.assertEqual(len(plan['questions']), 2)
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        self.s.run(13)
        result = self.s.run(1)
        self.assertEqual(result['tasks']['2.4'], 'AWAITING_PEER')
        self.assertTrue(any(k.startswith('feedback/2.1-') for k in self.s.state['artifacts']))
        self.s = Controller(self.block, votes.F, self.s.agent_backend, self.backend.eda)
        self.s.run(1)
        for key in ('2.1', '2.2', '2.3.request', '2.3.offer', '2.3.confirm'):
            self.assertEqual(self.s.state['tasks'][key]['attempt'], 2)
        self.assertEqual(len(self.s.state['tasks']['2.3.request']['issue_ids']), 2)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(len(result['issues']), 4)
        self.assertTrue(all(i['repairs'] == 1 and i['resolved'] for i in result['issues'].values()))
        for key in ('2.1', '2.2', '2.3.request', '2.3.offer', '2.3.confirm', '2.4.r1', '2.5.r1'):
            self.assertEqual(self.backend.agent_calls.count(key), 2)
        self.assertEqual(self.backend.regressions, 1)

    def test_held_design_revision_survives_verification_recheck(self):
        def inject(task, data, plan):
            if task['review_group'] == '3.5':
                return
            design = task['review_group'] == '2.4'
            route = 'revise_design_plan' if design else 'revise_verification_plan'
            if task['attempt'] == 1:
                if design or task['id'].endswith('r1'):
                    data.update(verdict=route, findings=[votes.finding(data, route)])
            elif not design and task['attempt'] == 2:
                data.update(verdict=route, issue_votes=[votes.answer(plan['questions'][0], data, 'confirm', route)])
            else:
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        self.s.run(13)
        result = self.s.run(2)
        self.assertEqual(result['tasks']['2.4'], 'AWAITING_PEER')
        self.assertEqual(self.s.state['tasks']['2.5']['challenge']['attempt'], 2)
        self.assertTrue(all(i['repairs'] == 0 for i in result['issues'].values()))
        self.s = Controller(self.block, votes.F, self.s.agent_backend, self.backend.eda)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(len(result['issues']), 2)
        self.assertTrue(all(i['repairs'] == 1 and i['resolved'] for i in result['issues'].values()))
        self.assertEqual(self.backend.agent_calls.count('2.3.offer'), 2)
        self.assertEqual(self.backend.agent_calls.count('2.4.r1'), 2)
        self.assertEqual(self.backend.agent_calls.count('2.5.r1'), 3)

    def test_blocked_sides_keep_both_errors_and_prioritize_spec(self):
        def run(block,framework,state,task):
            packet,box=self.backend.agent(block,framework,state,task)
            if task['id'] in ('2.1','2.2') and task['attempt']==1:
                packet.update(status='BLOCKED',artifacts=[],
                              notes='SPEC 优先级冲突' if task['id']=='2.1' else '验证执行异常')
            return packet,box
        self.s.agent_backend=run
        result=self.s.run(100)
        self.assertEqual(result['wait']['category'],'spec')
        self.assertEqual(result['wait']['failed_tasks'],['2.1','2.2'])
        with self.assertRaises(a.HarnessError):
            self.s.resume('仅设计',route='replan-design')
        self.s.resume('维持原要求',route='replan-both')
        self.assertEqual(self.s.run(100)['status'],'COMPLETE')

    def test_early_author_can_finish_but_alignment_waits_for_peer_revision(self):
        def inject(task,data,plan):
            if task['review_group']=='3.5':
                return
            if task['attempt']==1:
                route = 'revise_design_plan' if task['review_group']=='2.4' else 'revise_verification_plan'
                data.update(verdict=route,findings=[votes.finding(data,route)])
            else:
                data['issue_votes']=[votes.answer(q,data,'reject') for q in plan['questions']]

        self.enhanced(inject)
        delegate = self.s.agent_backend
        early = threading.Event()
        def run(block,framework,state,task):
            if task['attempt']==1 and task['id']=='2.5.r3':
                self.assertTrue(early.wait(10), '设计返修被未结束的验证评审阻塞')
            packet,outbox = delegate(block,framework,state,task)
            if task['id']=='2.1' and task['attempt']==2:
                early.set()
            if task['id']=='2.3.request' and task['attempt']==2:
                for key in ('2.1','2.2'):
                    self.assertEqual(state['tasks'][key]['attempt'],2)
                    self.assertEqual(state['tasks'][key]['status'],'DONE')
            return packet,outbox
        self.s.agent_backend=run
        result=self.s.run(100,until_stage='2')
        self.assertEqual(result['tasks']['2.6'],'DONE',result['wait'])
        self.assertEqual(result['tasks']['3.1'],'PENDING')
        self.assertEqual(self.backend.agent_calls.count('2.3.request'),2)
        self.s.run(100,until_stage='2')
        self.assertNotIn('3.1',self.backend.agent_calls)

    def test_restart_after_reservation_counts_each_issue_once(self):
        def inject(task, data, plan):
            if task['review_group'] != '3.5':
                return
            if task['attempt'] == 1:
                data.update(verdict='design', findings=[votes.finding(data, 'design', column=k) for k in (1, 2)]
                            + [votes.finding(data, 'verification', column=3)])
            else:
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        self.s.run(24)
        with patch('capabilities.agents.agent_runner.ThreadPoolExecutor', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.s.run(2)
        self.s = Controller(self.block, votes.F, self.s.agent_backend, self.backend.eda)
        before = self.s.state['counters']['agent_calls']
        self.assertEqual(len(self.s.state['issues']), 3)
        self.assertTrue(all(i['repairs'] == 1 for i in self.s.state['issues'].values()))
        self.s.run(2)
        self.assertEqual(self.s.state['counters']['agent_calls'], before)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertTrue(all(i['repairs'] == 1 and i['resolved'] for i in result['issues'].values()))
        self.assertEqual(self.backend.regressions, 2)


if __name__ == '__main__':
    unittest.main()
