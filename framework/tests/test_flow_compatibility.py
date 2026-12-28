"""内置流程的关键依赖、作者权限和任务实例隔离。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities import artifacts as a
from engine.controller import definitions
from engine.scheduler import Workflow, RECIPES


class FlowCompatibility(unittest.TestCase):
    def test_author_and_build_boundaries(self):
        for flow, start, build in (
            ('classic', '2.6', ['3.1', '3.2']),
            ('collab', '2.criteria', ['3.plan']),
            ('hierarchical', '2.units', ['3.sync']),
        ):
            with self.subTest(flow=flow):
                tasks = definitions(flow)
                for key, side in (('3.1', 'design'), ('3.2', 'verification')):
                    author = tasks[key]
                    self.assertEqual(author['deps'], [start])
                    self.assertEqual(author['role_base'], side + '-impl' if flow == 'classic' else side)
                    code = [name for name in author['outputs'] if name.startswith('engineering/')]
                    self.assertEqual(code, ['engineering/' + side + '/*'])
                sources = {name.lstrip('?') for name in tasks['3.1']['sources']}
                self.assertNotIn('input:verification_constraints', sources)
                self.assertEqual(tasks['3.3']['deps'], build)
                self.assertEqual(tasks['3.4']['deps'], ['3.3'])
                self.assertEqual(tasks['4']['deps'], ['3.exit' if flow == 'collab' else '3.5'])

    def test_result_review_and_collaboration_gates(self):
        classic = definitions('classic')
        for group in ('2.4', '2.5', '3.5'):
            self.assertEqual(classic[group]['deps'], [group + '.r' + n for n in '123'])
        tasks = definitions('collab')
        self.assertEqual(tasks['3.sync']['deps'], ['3.1', '3.2'])
        self.assertEqual(tasks['3.5']['deps'], ['3.3', '3.4', '3.5.debug', '3.5.audit'])
        self.assertEqual(tasks['3.5.audit']['role_type'], 'collab_audit')
        self.assertEqual(tasks['3.exit']['deps'], ['3.exit.gpt'])

    def test_hierarchical_only_integration_design_sees_frozen_rtl(self):
        tasks = definitions('hierarchical')
        self.assertEqual(tasks['2.units']['deps'], ['2.split'])
        self.assertIn('unit-rtl:*', tasks['3.1']['sources'])
        self.assertNotIn('unit-rtl:*', tasks['3.2']['sources'])
        self.assertEqual(tasks['3.sync']['deps'], ['3.1', '3.2'])
        self.assertEqual(tasks['3.5']['deps'], ['3.3', '3.4', '3.5.debug', '3.5.audit'])
        self.assertEqual(tasks['3.5.audit']['role_type'], 'collab_audit')
        for task in ('3.5.debug', '3.5.audit'):
            self.assertIn('integration/routing.json', tasks[task]['outputs'])
        self.assertTrue({'3.plan', '3.exit', '3.mutation'}.isdisjoint(tasks))

    def test_rebuilding_a_flow_returns_fresh_tasks(self):
        for flow in ('classic', 'collab', 'hierarchical'):
            first, second = definitions(flow), definitions(flow)
            self.assertEqual(first, second)
            for key, task in first.items():
                with self.subTest(flow=flow, task=key):
                    self.assertIsNot(task, second[key])
                    for field, value in task.items():
                        if isinstance(value, (list, dict)):
                            self.assertIsNot(value, second[key][field], field)


class WorkflowConfig(unittest.TestCase):
    def test_invalid_recipes_fail_closed(self):
        classic, collab = Workflow('classic').sequence, Workflow('collab').sequence
        body = collab[-2]['loop']
        for flow, steps in [
            ('classic', collab),
            ('classic', classic[:3] + classic[4:]),
            ('classic', classic[:-2] + [{'loop': ['implement', 'eda', 'diagnosis']}, 'delivery']),
            ('classic', ['input', 'plans', 'align', 'plan_review',
                         {'loop': ['implement', 'sync', 'eda', 'result_review']}, 'delivery']),
            ('dual', ['input', 'drafts', 'align', {'loop': ['finalize', 'diagnosis']}, 'delivery']),
            ('collab', ['input', 'plans', *collab[1:]]),
            ('collab', ['input', 'input', *collab[1:]]),
            ('collab', ['input', {'loop': ['authors', 'eda', *body[3:]]}, 'delivery']),
            ('collab', ['input', {'loop': [*body[:3], {'switch': {'PASS': 'debug', 'FAIL': 'audit'}},
                                         'resolve']}, 'delivery']),
            ('hierarchical', ['input', {'loop': ['authors', {'foreach': 'collab'}, *body[1:]]}, 'delivery']),
            ('hierarchical', ['input', {'foreach': 'collab', 'sequence': Workflow('hierarchical').sequence}, *collab[1:]]),
        ]:
            with self.subTest(flow=flow, steps=steps), self.assertRaises(a.HarnessError):
                Workflow(flow, steps)

    def test_no_arbitrary_execution_or_parallel_overrides(self):
        for invalid in [{'foreach': 'collab'}, 'os.system', {'command': 'echo'}, {'parallel': 'input'},
                        {'parallel': 'authors', 'role': 'auditor'},
                        *[{'parallel': 'authors', 'limit': v} for v in (0, 7, True, None, '3')]]:
            steps = Workflow('collab').sequence
            steps[-2]['loop'][0] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(a.HarnessError):
                Workflow('collab', steps)

    def test_separate_limits_also_apply_to_rolling_refills(self):
        steps = Workflow('classic').sequence
        steps[1] = 'plans'
        steps[3]['limit'] = 2
        program = Workflow('classic', steps)
        ready = [program.tasks[k] for k in ('2.1', '2.2', '2.4.r1', '2.4.r2', '2.5.r1')]
        self.assertEqual([t['id'] for t in program.batch(ready, 6)], ['2.1','2.4.r1','2.5.r1'])
        self.assertEqual(program.batch(ready[1:4], 3, {'2.1','2.5.r1'}), [ready[2]])
        self.assertEqual(program.batch(ready[:1], 0), [])
