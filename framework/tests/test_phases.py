"""Release YAML drives business phases. Required authorization and evidence fail closed."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F))
from capabilities import artifacts as a
from engine.recipes import FLOWS
from engine.scheduler import Workflow


class PhaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.f = Path(temp.name)/'release'
        for folder in ('workflows', 'schemas'):
            shutil.copytree(F/folder, self.f/folder)

    def load(self, flow='collab', sequence=None):
        return Workflow(flow, sequence, framework=self.f)

    def test_every_checkpoint_belongs_to_one_phase(self):
        for name in FLOWS:
            program = self.load(name)
            self.assertEqual([k for keys in program.phases.values() for k in keys], list(program.tasks))
            self.assertEqual(program.loop_heads, program.nodes[program.repair_from])
        program = self.load()
        self.assertEqual(list(program.phases), ['需求与验收标准', '设计与验证协作', '工程验证', '最终验收与交付'])
        self.assertEqual(program.phases['需求与验收标准'], ['1', '2.criteria'])
        self.assertEqual(program.phase_of['3.5.audit'], '最终验收与交付')
        self.assertEqual(program.phases['工程验证'], ['3.3', '3.4', '3.mutants', '3.mutation'])
        self.assertEqual(program.stop_at('2'), '3.sync')
        self.assertEqual(program.tasks['1']['kind'], 'decision')
        self.assertEqual(Workflow('collab', paired_reviews=False).tasks['1']['kind'], 'agent')

    def test_old_parallel_review_syntax_compiles_to_single_gpt_gate(self):
        current = self.load()
        legacy = deepcopy(current.sequence)
        body = legacy[-2]['loop']
        for key in ('plan_pair', 'exit_pair'):
            body[body.index(key)] = {'parallel': key}
        restored = self.load(sequence=legacy)
        self.assertEqual(restored.sequence, current.sequence)
        self.assertEqual(restored.tasks, current.tasks)
        for phase in ('plan', 'exit'):
            gate = '3.' + phase
            self.assertEqual(restored.nodes[phase + '_pair'], [gate + '.gpt', gate])
            self.assertEqual(restored.tasks[gate]['deps'], [gate + '.gpt'])
            self.assertEqual(restored.tasks[gate]['sources'], ['contracts/' + gate + '.gpt.json'])
        self.assertNotIn('gemini', a.canonical(restored.handoffs.rules))
        # A previous release may also have used this syntax directly in phases.
        path = self.f/'workflows'/'collab.yaml'
        doc = a.read_config(path)
        for steps in doc['phases'].values():
            for index, op in enumerate(steps):
                if op in ('plan_pair', 'exit_pair'):
                    steps[index] = {'parallel': op}
        a.write_config(path, doc)
        self.assertEqual(self.load().tasks, current.tasks)

    def test_removing_any_operation_from_any_profile_is_rejected_before_dispatch(self):
        for flow in FLOWS:
            target = self.f/'workflows'/(flow+'.yaml')
            original = a.read_config(target)
            for phase, steps in original['phases'].items():
                for index, operation in enumerate(steps):
                    broken = deepcopy(original)
                    del broken['phases'][phase][index]
                    if not broken['phases'][phase]:
                        del broken['phases'][phase]
                    a.write_config(target, broken)
                    with self.subTest(flow=flow, step=operation), self.assertRaises(a.HarnessError):
                        self.load(flow)
            a.write_config(target, original)

    def test_alias_can_rename_a_phase_but_cannot_bypass_the_check(self):
        before = self.load()
        doc = a.read_config(self.f/'workflows/collab.yaml')
        phases = {('独立验证' if k == '工程验证' else k): v for k, v in doc['phases'].items()}
        alias = self.f/'workflows/small-ip.yaml'
        a.write_config(alias, dict(profile='collab', phases=phases))
        other = self.load('small-ip')
        self.assertEqual(other.phase_of['3.mutation'], '独立验证')
        self.assertEqual(before.tasks, other.tasks)
        for settings in (dict(repair_from='delivery'), dict(repair_from='eda'),
                         dict(sequence=before.sequence), dict(checkpoints={'1': 'missing', '2': 'sync'})):
            a.write_config(alias, dict(dict(profile='collab', phases=phases), **settings))
            with self.subTest(settings=settings), self.assertRaises(a.HarnessError):
                self.load('small-ip')
        phases['独立验证'].remove('mutation')
        a.write_config(alias, dict(profile='collab', phases=phases))
        with self.assertRaises(a.HarnessError):
            self.load('small-ip', before.sequence)

    def test_old_blocks_may_only_adjust_compatible_scheduling_options(self):
        current = self.load()
        legacy = ['input', {'loop': ['authors', 'sync', 'eda',
                   {'switch': {'FAIL': 'debug', 'PASS': 'audit'}}, 'resolve']}, 'delivery']
        restored = self.load(sequence=legacy)
        self.assertEqual(restored.tasks, current.tasks)
        self.assertEqual(restored.limits['authors'], 1)
        for step in current.sequence[-2]['loop']:
            edited = deepcopy(current.sequence)
            edited[-2]['loop'].remove(step)
            with self.subTest(step=step), self.assertRaises(a.HarnessError):
                self.load(sequence=edited)
        for step in ({'switch': {'FAIL': 'audit', 'PASS': 'debug'}}, 'delivery', 'gate'):
            altered = deepcopy(legacy)
            altered[1]['loop'][3] = step
            with self.subTest(step=step), self.assertRaises(a.HarnessError):
                self.load(sequence=altered)
        a.write_config(self.f/'workflows/small-ip.yaml', dict(profile='collab', sequence=legacy))
        with self.assertRaises(a.HarnessError):
            self.load('small-ip')
