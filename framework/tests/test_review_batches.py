"""用真实调度器和合成评审检查批量修改、隔离和逐项复验。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_review as votes
from core import agent_runner, artifacts as a
from core.controller import Controller


class ReviewBatches(unittest.TestCase):
    setUp = votes.IssueReviewFlow.setUp
    tearDown = votes.IssueReviewFlow.tearDown
    enhanced = votes.IssueReviewFlow.enhanced

    def feedback(self, task_id):
        task = self.s.state['tasks'][task_id]
        agent_runner._check_workspace(self.block, self.s.state, task)
        paths = [name for name in a.allowed_sources(self.s.state, task) if name.startswith('feedback/')]
        self.assertEqual(len(paths), 1)
        return a.read_json(self.s.run_dir / paths[0])

    def test_rtl_rule_ids_reach_only_design_repairs_without_leaking_review_text(self):
        def inject(task, data, plan):
            if task['review_group'] != '3.5':
                return
            if plan['questions']:
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]
                return
            data['verdict'] = 'design'
            for side, rule in (('design', 'LE-021'), ('design', 'LE-052'), ('verification', 'LE-055')):
                path = 'engineering/' + side + '/dut.sv'
                if path not in data['evidence_refs']:
                    data['evidence_refs'].append(path)
                finding = votes.finding(data, side, 'implementation_error')
                finding['location']['path'] = path
                finding['check_ids'] = ['RTL:' + rule, 'RTL:LE-028', 'RTL:LE-003', 'private_check']
                finding['feedback'].update(observations=[], requirement_ids=[])
                data['findings'].append(finding)

        self.enhanced(inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        issues = self.feedback('3.1')['issues']
        self.assertEqual([row['rtl_rule_ids'] for row in issues], [['LE-021'], ['LE-052']])
        self.assertNotIn('rtl_rule_ids', self.feedback('3.2'))
        self.assertNotIn('private', str(issues))
        self.assertNotIn('engineering/', str(issues))
        task = self.s.state['tasks']['3.1']
        for attempt in ('3.1-a1', '3.1-a2'):
            packet = self.block/'workspaces'/task['role']/attempt/'input'
            self.assertIn(a.rtl_guide(votes.F)[0], (packet/'AGENTS.md').read_text())
            self.assertIn('RTL 编码规范', a.read_json(packet/'task.json')['purpose'])
        self.assertEqual(self.backend.regressions, 2)

    def test_two_sides_one_regression_with_restart_between_authors(self):
        def inject(task, data, plan):
            if task['review_group'] != '3.5':
                return
            if not plan['questions']:
                data.update(verdict='design', findings=[
                    votes.finding(data, 'design', column=1),
                    votes.finding(data, 'verification', column=2),
                    votes.finding(data, 'design', column=3)])
            else:
                self.assertEqual(len(plan['questions']), 3)
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        for _ in range(30):
            self.s.run(1)
            if self.s.state['tasks']['3.1'].get('issue_ids'):
                break
        decision = self.s.state['decisions'][-1]
        self.assertEqual(decision['action'], 'repair')
        self.assertIsNone(decision['verdict'])
        batches = decision['batches']
        self.assertEqual({k: len(v) for k, v in batches.items()}, {'design': 2, 'verification': 1})
        self.assertTrue(all(i['repairs'] == 0 for i in self.s.state['issues'].values()))
        self.s.run(1)
        self.s = Controller(self.block, votes.F, self.s.agent_backend, self.backend.eda)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.regressions, 2)
        for key in ('3.1', '3.2', '3.3', '3.4', '3.5'):
            self.assertEqual(self.s.state['tasks'][key]['attempt'], 2)
        for i in result['issues'].values():
            self.assertTrue(i['resolved'])
            self.assertEqual(i['repairs'], 1)
            self.assertEqual(len(i['dispatches']), 1)
        design, verification = self.feedback('3.1'), self.feedback('3.2')
        self.assertEqual([i['issue_id'] for i in design['issues']], batches['design'])
        self.assertEqual([verification['issue_id']], batches['verification'])
        self.assertEqual(verification['recipient'], 'verification')
        self.assertTrue(all(i['recipient'] == 'design' for i in design['issues']))

    def test_later_round_only_sends_the_unresolved_item(self):
        def inject(task, data, plan):
            if task['review_group'] != '3.5':
                return
            if task['attempt'] == 1:
                data.update(verdict='design', findings=[votes.finding(data, 'design', column=k) for k in (1, 2)])
                return
            for q in plan['questions']:
                if task['attempt'] == 2 and q['location']['column'] == 2:
                    data['verdict'] = 'design'
                    data['issue_votes'].append(votes.answer(q, data, 'confirm', 'design'))
                else:
                    data['issue_votes'].append(votes.answer(q, data, 'reject'))

        self.enhanced(inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        first, second = result['issues'].values()
        self.assertEqual([first['repairs'], second['repairs']], [1, 2])
        self.assertEqual(self.feedback('3.1')['issue_id'], second['id'])
        self.assertEqual(self.backend.regressions, 3)

    def test_disputed_item_rechecked_before_one_combined_dispatch(self):
        def inject(task, data, plan):
            if task['review_group'] != '3.5':
                return
            if task['attempt'] == 1:
                data.update(verdict='design', findings=[votes.finding(data, 'design')])
                if task['id'].endswith('r3'):
                    data['findings'].append(votes.finding(data, 'design', column=2))
            elif task['attempt'] == 2:
                self.assertEqual([q['location']['column'] for q in plan['questions']], [2])
                data.update(verdict='design', issue_votes=[votes.answer(plan['questions'][0], data,
                                                                       'confirm', 'design')])
            else:
                self.assertEqual(len(plan['questions']), 2)
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        records = [d for d in self.s.state['decisions'] if d['stage'] == '3.5']
        self.assertEqual([d['action'] for d in records], ['supplement', 'repair', 'advance'])
        self.assertNotIn('batches', records[0])
        self.assertEqual(records[0]['snapshot'], records[1]['snapshot'])
        self.assertEqual(len(records[1]['batches']['design']), 2)
        self.assertEqual(self.backend.agent_calls.count('3.1'), 2)
        self.assertEqual(self.backend.regressions, 2)

    def test_bad_recipient_scope_prevents_partial_dispatch(self):
        with (self.block / 'inputs/验证约束.md').open('a') as src:
            src.write('VC-999 仅验证侧可见\n')

        def inject(task, data, plan):
            if task['review_group'] == '3.5':
                private = votes.finding(data, 'design', column=2)
                private['feedback']['requirement_ids'] = ['VC-999']
                data.update(verdict='verification', findings=[votes.finding(data, 'verification'), private])

        self.enhanced(inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('反馈引用了非原始输入的编号', result['wait']['reason'])
        self.assertFalse(any(k.startswith('feedback/') for k in self.s.state['artifacts']))
        self.assertEqual(self.backend.agent_calls.count('3.2'), 1)
        self.assertTrue(all(i['repairs'] == 0 for i in result['issues'].values()))

    def test_plan_and_interface_revised_once_before_new_review(self):
        def inject(task, data, plan):
            if task['review_group'] != '2.5':
                return
            if task['attempt'] == 1:
                route = 'revise_verification_plan'
                data.update(verdict=route, findings=[votes.finding(data, route, column=k) for k in (1, 2)])
                data['findings'].append(votes.finding(data, 'revise_interface', 'interface_error'))
            else:
                self.assertEqual(len(plan['questions']), 3)
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(len(self.feedback('2.2')['issues']), 2)
        self.assertEqual(self.feedback('2.3.request')['symptom'], 'interface_error')
        for key in ('2.2', '2.3.request', '2.3.offer', '2.3.confirm', '2.5.r1'):
            self.assertEqual(self.backend.agent_calls.count(key), 2)
        self.assertTrue(all(i['repairs'] == 1 and i['resolved'] for i in result['issues'].values()))

    def test_plan_revision_defers_downstream_repair_until_reassessment(self):
        def inject(task, data, plan):
            if task['review_group'] != '3.5':
                return
            if not plan['questions']:
                data.update(verdict='design', findings=[votes.finding(data, 'design'),
                            votes.finding(data, 'revise_design_plan', column=2)])
            else:
                self.assertEqual(len(plan['questions']), 2)
                data['issue_votes'] = [votes.answer(q, data, 'reject') for q in plan['questions']]

        self.enhanced(inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        implementation, plan = result['issues'].values()
        self.assertEqual([implementation['repairs'], plan['repairs']], [0, 1])
        self.assertEqual(self.feedback('2.1')['issue_id'], plan['id'])
        self.assertFalse(any(k.endswith('-repair.json') for k in self.s.state['artifacts']))
        self.assertEqual(self.backend.regressions, 2)


if __name__ == '__main__':
    unittest.main()
