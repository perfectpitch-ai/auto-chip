"""Plan reuse is a scheduler decision. It cannot supply mutation results."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paired_flow
from capabilities import artifacts as a
from engine.controller import Controller
from engine.nodes import assurance


class MutantReuse(unittest.TestCase):
    def setUp(self):
        test_paired_flow.PairedFlow.setUp(self)
        self.executions = []
        self.s.eda_backend = self.eda
        self.change = 'stimulus'

    def agent(self, block, framework, state, task):
        packet, outbox = test_paired_flow.PairedFlow.agent(self, block, framework, state, task)
        if task['id'] == '3.2' and task['attempt'] > 1:
            tb = outbox/'engineering/verification/dut.sv'
            raw = tb.read_text()
            if self.change == 'checker':
                raw = raw.replace('y == a', 'y === a')
            else:
                raw = raw.replace('#1;', '#2;')
            tb.write_text(raw)
        return packet, outbox

    def eda(self, block, framework, state, task):
        report, entries = self.backend.eda(block, framework, state, task)
        if task['id'] == '3.mutation':
            self.executions.append(report)
            if task['attempt'] == 1:
                report['results'][0].update(status='SURVIVED', detected_by=[])
        return report, entries

    def test_reuse_is_not_a_model_call_or_an_eda_result(self):
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result.get('wait'))
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 1)
        self.assertEqual(len(self.backend.agent_calls), result['counters']['agent_calls'])
        self.assertEqual(self.backend.regressions, 2)
        first, second = self.executions
        self.assertNotEqual(first['source_fingerprint'], second['source_fingerprint'])
        self.assertNotEqual(first['mutants_sha256'], second['mutants_sha256'])
        self.assertEqual(second['results'][0]['status'], 'KILLED')
        state = self.s.state
        planner = state['tasks']['3.mutants']
        self.assertEqual(planner['outcome'], 'REUSED')
        self.assertNotIn('record', planner)
        self.assertNotIn('model_audit', planner)
        directory = a.task_directory(self.block, state, planner)
        self.assertFalse((directory/'submission.json').exists())
        self.assertEqual(a.read_json(directory/'decision.json')['action'], 'reuse')
        self.assertEqual(a.read_json(directory/'task.json')['basis_hash'], a.task_basis(state, planner))
        self.assertEqual(state['artifacts'][assurance.MUTANTS]['sha256'], second['mutants_sha256'])
        # Mutating provenance must invalidate the frozen sign-off.
        state['collab']['assurance'][1]['plan']['key'] = '0'*64
        with self.assertRaisesRegex(a.HarnessError, '复用变异'):
            assurance.current(self.s, state)

    def test_changed_checker_requires_new_agent(self):
        self.change = 'checker'
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result.get('wait'))
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 2)
        self.assertNotIn(assurance.REUSE, self.s.state['artifacts'])

    def test_additional_probe_requires_new_agent(self):
        self.findings['3.plan.gpt', 2] = ('P1', 'empirical')
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result.get('wait'))
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 2)
        self.assertEqual(len(self.executions[-1]['results']), 2)

    def test_recovery_rebuilds_plan_only_for_exact_matching_inputs(self):
        while len(self.executions) < 1 or self.s.ready()[0]['id'] != '3.mutants':
            status = self.s.run(1)
            self.assertEqual(status['status'], 'READY', status.get('wait'))
        resumed = Controller(self.block, self.s.framework, self.agent, self.eda)
        state = resumed.state
        original = assurance._plan_key(self.block, state)
        for name in ('engineering/design/dut.sv', assurance.ACC, assurance.CRITERIA, assurance.MAPPING,
                     assurance.PROBES, 'engineering/verification/vcs.json'):
            other = copy.deepcopy(state)
            other['artifacts'].setdefault(name, {})['sha256'] = '0'*64
            if name == assurance.MAPPING:
                # Preserve the JSON content but alter the exact mapping bytes.
                raw = a.Store(self.block).get(state['artifacts'][name]['sha256'])
                other['artifacts'][name]['sha256'] = a.Store(self.block).put(raw + b' ')
            self.assertNotEqual(assurance._plan_key(self.block, other), original, name)
        self.assertNotEqual(assurance._plan_key(self.block, dict(state, epoch=state['epoch']+1)), original)
        result = resumed.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result.get('wait'))
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 1)
        self.assertEqual(len(self.executions), 2)
