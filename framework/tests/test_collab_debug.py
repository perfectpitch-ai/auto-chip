"""以合成执行证据验证独立 Debug 的批次、复验与停止规则。"""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities.agents import agent_runner
from capabilities import artifacts as a
from capabilities.review import collab_debug as debug


REPORT = 'evidence/regression.json'
AVAILABLE = {REPORT: 'sha', 'evidence/integration.json': 'sha', 'sources/SPEC.md': 'sha'}


def issue(*checks, cause='首拍漏采', side='design', evidence=REPORT):
    return dict(root_cause=cause, check_ids=list(checks), evidence_refs=[evidence], suggested_side=side)


def gate(failed, **measures):
    return dict(passed=not failed, failures=failed, measures=measures, infra_error=False)


class DebugTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        matrix = dict(requirements=[dict(id='REQ-1', checks=['A', 'B'])],
                      required_selftests=[dict(id='negative', expected_checker='A')],
                      coverage_targets=[dict(id='C', requirement_id='REQ-2')])
        sha = a.Store(tmp.name).put(json.dumps(matrix))
        self.state = dict(run_id='test', epoch=0, flow='collab', issues={},
                          tasks={'3.5': dict(attempt=1)}, counters=dict(agent_calls=0),
                          artifacts={'contracts/acceptance.json': dict(sha256=sha)},
                          baseline=dict(configs=dict(agents={}, project=dict(max_agent_calls=200))))
        self.ctx = SimpleNamespace(block=Path(tmp.name), state=self.state, save=lambda _: None)

    def submit(self, result, *rows, deferred=()):
        batch = dict(issues=list(rows), deferred=list(deferred))
        debug.validate(self.state, dict(id='3.5.debug', gate=result), batch, AVAILABLE)
        return debug.account(self.ctx, result, batch)

    def reserve(self, broadcast):
        keys = [k for row in broadcast['issues'] for k in row['ledger_ids']]
        for author in ('3.1', '3.2'):
            task = dict(id=author, kind='agent', attempt=self.state['tasks']['3.5']['attempt'],
                        repair_origin=broadcast['batch_id'], issue_ids=keys)
            agent_runner._reserve(self.ctx, task)
            agent_runner._reserve(self.ctx, task)
        self.state['tasks']['3.5']['attempt'] += 1

    def test_one_decision_per_cause_one_charge_per_check_and_batch(self):
        result = gate(['A', 'B', 'C', 'D', 'E', 'simulate', 'execution_3.4'], A=0, B=0, C=72, D=0, E=0)
        result['coverage_results'] = [dict(id='C')]
        rows = (issue('B', 'A'), issue('C', side='verification', cause='激励遗漏'))
        packet, reason = self.submit(result, *rows, deferred=['D'])
        self.assertIsNone(reason)
        self.assertEqual(packet['deferred'], ['D', 'E'])
        first, second = packet['issues']
        self.assertEqual(first['check_ids'], ['A', 'B'])
        self.assertEqual(len(first['ledger_ids']), 2)
        self.assertEqual(first['issue_id'], first['ledger_ids'][0])
        self.assertEqual(packet, self.submit(result, *rows)[0])
        ledger = self.state['issues']
        self.assertEqual(len(ledger), 3)
        self.assertEqual(ledger[first['issue_id']]['requirement_ids'], ['REQ-1'])
        self.assertEqual(ledger[second['issue_id']]['requirement_ids'], ['REQ-2'])
        self.reserve(packet)
        self.assertEqual(self.state['counters']['agent_calls'], 2)
        for entry in ledger.values():
            a.validate(entry, a.read_json(debug.SCHEMA.with_name('issue.schema.json')))
            self.assertEqual(len(entry['history']), 1)
            self.assertEqual(entry['repairs'], 1)
            self.assertEqual(entry['dispatches'], [packet['batch_id']])
        passed, reason = debug.account(self.ctx, gate([], A=100, B=100, C=95, D=100, E=100))
        self.assertIsNone(reason)
        self.assertEqual(passed['issues'], [])
        self.assertTrue(all(x['resolved'] for x in ledger.values()))

    def test_reword_regroup_or_defer_cannot_reset_stagnation(self):
        first, _ = self.submit(gate(['A', 'B'], A=0, B=0), issue('A', 'B'))
        self.reserve(first)
        result = gate(['B', 'C'], A=100, B=0, C=53)
        second, reason = self.submit(result, issue('B', 'C', side='both', cause='新表述'))
        self.assertIsNone(reason)
        self.assertNotEqual(first['batch_id'], second['batch_id'])
        a_key, b_key = first['issues'][0]['ledger_ids']
        self.assertTrue(self.state['issues'][a_key]['resolved'])
        self.assertEqual(b_key, second['issues'][0]['issue_id'])
        self.reserve(second)
        _, reason = self.submit(result, issue('C'), deferred=['B'])
        self.assertIn(b_key, reason)
        self.assertIn('连续 2 轮', reason)

    def test_improving_coverage_still_reaches_total_limit(self):
        for value in [70, 80, 90]:
            packet, reason = self.submit(gate(['C'], C=value), issue('C'))
            self.assertIsNone(reason)
            self.reserve(packet)
        result = gate(['C'], C=92)
        packet, reason = self.submit(result, issue('C'))
        self.assertIn('累计 3 轮', reason)
        target = self.state['issues'][packet['issues'][0]['issue_id']]
        self.assertEqual(target['stagnant'], 0)
        target['total_limit'] = 4
        self.assertIsNone(self.submit(result, issue('C'))[1])

    def test_missing_proof_does_not_close_or_charge_prior_issue(self):
        packet, _ = self.submit(gate(['A'], A=0), issue('A'))
        self.reserve(packet)
        _, reason = debug.account(self.ctx, gate([], B=100))
        self.assertIn('复验结果', reason)
        entry, = self.state['issues'].values()
        self.assertFalse(entry['resolved'])
        self.assertTrue(entry['awaiting_evaluation'])
        self.assertEqual(entry['stagnant'], 0)
        for result, batch in [(gate(['A'], A=0), None), (dict(gate([], A=100), infra_error=True), None),
                              (gate(['B'], A=100, B=0), dict(issues=[issue('A')], deferred=[]))]:
            self.assertTrue(debug.account(self.ctx, result, batch)[1])
            self.assertFalse(entry['resolved'])

    def test_explicit_simulation_failure_hides_cascade_and_aliases(self):
        checks = [dict(id='A', status='FAIL'), dict(id='B', status='PASS')]
        sim = dict(tool='simulate', result=dict(checks=checks))
        self.state['tasks']['3.4'] = dict(result=dict(status='FAIL', reports=[sim]))
        result = gate(['execution_3.4', 'simulate', 'A', 'B', 'C', 'D'], A=0, B=0, C=-1, D=0)
        packet, reason = self.submit(result, issue('A'))
        self.assertIsNone(reason)
        self.assertEqual(packet['deferred'], [])
        for invalid in ('execution_3.4', 'simulate', 'B', 'C', 'D'):
            with self.assertRaises(a.HarnessError):
                self.submit(result, issue(invalid))

    def test_build_failure_uses_execution_target_until_observed_pass(self):
        integration = dict(status='FAIL', reports=[dict(tool='build', result={})])
        self.state['tasks']['3.3'] = dict(result=integration)
        result = gate(['execution_3.3', 'missing_execution_evidence', 'A', 'C'], A=0, C=-1)
        packet, reason = self.submit(result, issue('execution_3.3', evidence='evidence/integration.json'))
        self.assertIsNone(reason)
        self.assertEqual(packet['deferred'], [])
        self.reserve(packet)
        integration['status'] = 'PASS'
        self.assertIsNone(debug.account(self.ctx, gate([], A=100, C=94))[1])
        self.assertTrue(self.state['issues'][packet['issues'][0]['issue_id']]['resolved'])

    def test_selftest_requires_integration_evidence_and_uses_checker_requirements(self):
        test = dict(tool='verification_selftest', result=dict(selftests=[dict(id='negative')]))
        self.state['tasks']['3.3'] = dict(result=dict(status='FAIL', reports=[test]))
        result = gate(['execution_3.3', 'negative', 'A'], negative=0, A=0)
        with self.assertRaisesRegex(a.HarnessError, '对应阶段'):
            self.submit(result, issue('negative'))
        packet, reason = self.submit(result, issue('negative', evidence='evidence/integration.json'))
        self.assertIsNone(reason)
        self.assertEqual(packet['deferred'], [])
        self.assertEqual(self.state['issues'][packet['issues'][0]['issue_id']]['requirement_ids'], ['REQ-1'])

    def test_debug_cannot_invent_evidence_claim_control_or_omit_all_causes(self):
        result = gate(['A', 'B', 'C'], A=0, B=0, C=-1, D=100)
        for bad in [issue('A', evidence='sources/SPEC.md'), issue('A', evidence='evidence/missing.json'),
                    issue('A', 'A'), issue('A', cause='  '), issue('C'), issue('D'), issue('unknown'),
                    dict(issue('A'), issue_id='rename'), dict(issue('A'), action='fix')]:
            with self.subTest(bad=bad), self.assertRaises(a.HarnessError):
                self.submit(result, bad)
        for rows, deferred in [([], ['A', 'B']), ([issue('A')], ['A']), ([issue('A')], ['B', 'B']),
                               ([issue('A'), issue('B')], []), ([issue('A'), issue('A', cause='又一个')], [])]:
            with self.assertRaises(a.HarnessError):
                self.submit(result, *rows, deferred=deferred)
        for condition in [dict(result, infra_error=True), dict(result, passed=True)]:
            with self.assertRaises(a.HarnessError):
                self.submit(condition, issue('A'))
        self.assertEqual(self.state['issues'], {})
