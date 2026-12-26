"""双 Agent 的结果归因。合成诊断只验证控制逻辑。"""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_review as fixtures
from capabilities import artifacts as a
from capabilities.review import issue_ballot, classic as review


def record(verdict):
    entry, = fixtures.legacy([(verdict, 'CHK-001', 'mismatch')])
    entry['packet'].update(task_id='3.5.check', role_id='verification-e0')
    return entry


PASS = dict(passed=True, measures={'CHK-001': 100}, failures=[])
FAIL = dict(passed=False, measures={'CHK-001': 0}, failures=['CHK-001'])


class DiagnosisTests(unittest.TestCase):
    def test_same_author_rechecks_locked_material_and_pending_issue(self):
        with tempfile.TemporaryDirectory() as root:
            store = a.Store(root)
            check = dict(id='3.5.check', kind='review', role='verification-e0',
                         review_group='3.5', attempt=1, deps=[], sources=['evidence:*'], outputs=[],
                         review_options=['design', 'ready'])
            decision = dict(id='3.5', review_group='3.5', attempt=1, deps=[check['id']])
            state = dict(flow='dual', run_id='test', epoch=0, review_cycles={}, issues={},
                         tasks={'3.5.check': check, '3.5': decision},
                         baseline=dict(hash='a'*64, inputs={'spec': store.put('REQ-001')},
                                       configs=dict(project={}, workflow=fixtures.POLICY)),
                         artifacts={'evidence/log': dict(sha256=store.put('failure'))})
            ctx = SimpleNamespace(block=Path(root), state=state)
            plan = review.assignment(state, check)
            self.assertEqual(plan['specialty'], 'reproduction')
            self.assertNotIn('RTL', plan['common']['implementation'])
            check['assignment_snapshot'] = plan
            check['basis_hash'] = a.task_basis(state, check)
            packet = record('design')['packet']
            packet.update(artifacts=[], notes='synthetic', attempt=1, basis_hash=check['basis_hash'])
            packet['review']['feedback']['observations'] = []
            locked = a.collect(root, fixtures.F, state, check, packet, None)
            check['submission_hash'] = locked['sha256']
            state['flow'] = 'classic'
            with self.assertRaisesRegex(a.HarnessError, '三个独立实例'):
                review.adjudicate(ctx, decision, [locked], FAIL)
            state['flow'] = 'dual'
            result = review.adjudicate(ctx, decision, [locked], FAIL)
            self.assertEqual(result['action'], 'repair')
            state['artifacts']['evidence/log']['sha256'] = store.put('new evidence')
            with self.assertRaisesRegex(a.HarnessError, '锁票'):
                review.adjudicate(ctx, decision, [locked], PASS)
            check.pop('assignment_snapshot')
            question, = review.assignment(state, check)['questions']
            self.assertEqual(question['issue_id'], result['issue_id'])
            self.assertEqual(question['evidence_refs'], ['evidence/log'])

    def test_only_dual_accepts_one_verification_diagnosis(self):
        entry = record('ready')
        result = issue_ballot.diagnose([entry], PASS, 0, {}, False)
        self.assertEqual(result['action'], 'advance')
        self.assertNotIn('valid_votes', result)
        with self.assertRaisesRegex(a.HarnessError, '三个独立实例'):
            review.tally([entry], '3.5', PASS, 0, fixtures.POLICY)
        with self.assertRaises(a.HarnessError):
            issue_ballot.diagnose([entry, entry], PASS, 0, {}, False)

    def test_false_ready_cannot_override_gate_or_missing_evidence(self):
        entry = record('ready')
        for cycle, action in [(0, 'supplement'), (1, 'human')]:
            result = issue_ballot.diagnose([entry], FAIL, cycle, {}, False)
            self.assertEqual(result['action'], action)
            self.assertNotIn('recheck', result)
        entry['packet']['review']['evidence_refs'] = ['docs/验证方案.md']
        self.assertTrue(issue_ballot.diagnose([entry], PASS, 0, {}, False)['recheck'])
        self.assertEqual(issue_ballot.diagnose([entry], PASS, 0, {}, True)['action'], 'human')

    def test_no_repair_when_infrastructure_fails_or_diagnosis_is_uncertain(self):
        entry = record('design')
        result = issue_ballot.diagnose([entry], dict(FAIL, infra_error=True), 0, {}, False)
        self.assertEqual(result['action'], 'supplement')
        self.assertEqual(result['issue_decisions'][0]['status'], 'awaiting_evidence')
        self.assertNotIn('batches', result)
        for changes in [dict(fact_conflict=True), dict(scores=dict(traceability=0, evidence=2, reasoning=2))]:
            entry = record('design')
            entry['packet']['review'].update(changes)
            result = issue_ballot.diagnose([entry], FAIL, 0, {}, False)
            self.assertTrue(result['recheck'])
            self.assertNotIn('batches', result)
            self.assertEqual(issue_ballot.diagnose([entry], FAIL, 0, {}, True)['action'], 'human')

    def test_batch_both_sides_and_prioritize_plan_or_user_action(self):
        entry = record('design')
        data = entry['packet']['review']
        data['findings'] = [fixtures.finding(data, 'design'), fixtures.finding(data, 'verification', column=2)]
        result = issue_ballot.diagnose([entry], FAIL, 0, {}, False)
        self.assertEqual(result['action'], 'repair')
        self.assertEqual(set(result['batches']), {'design', 'verification'})
        for row in result['issue_decisions']:
            self.assertEqual(row['diagnosis']['role'], 'verification-e0')
            self.assertNotIn('votes', row)
        data['findings'].append(fixtures.finding(data, 'revise_interface', column=3))
        result = issue_ballot.diagnose([entry], FAIL, 0, {}, False)
        self.assertEqual(result['action'], 'revise')
        self.assertEqual(set(result['batches']), {'revise_interface'})
        data['findings'].append(fixtures.finding(data, 'input', column=4))
        result = issue_ballot.diagnose([entry], FAIL, 0, {}, False)
        self.assertEqual((result['action'], result['verdict']), ('human', 'input'))
        self.assertNotIn('batches', result)

    def test_closure_requires_bound_retest_or_explicit_reassessment(self):
        result = issue_ballot.diagnose([record('verification')], FAIL, 0, {}, False)
        row, = result['issue_decisions']
        issue = dict(check_ids=['CHK-001'], target=row['target'], history=[row], repairs=0, last_measures={})
        prior = {row['issue_id']: issue}
        entry = record('ready')
        self.assertTrue(issue_ballot.diagnose([entry], PASS, 0, prior, False)['recheck'])
        issue.update(repairs=1, last_measures=FAIL['measures'])
        result = issue_ballot.diagnose([entry], PASS, 0, prior, False)
        self.assertEqual(result['issue_decisions'][0]['status'], 'verified')
        data = entry['packet']['review']
        data.update(findings=[], issue_votes=[fixtures.answer(row, data, 'reject')])
        self.assertEqual(issue_ballot.diagnose([entry], PASS, 0, prior, False)['action'], 'advance')
        for gate in (FAIL, dict(FAIL, infra_error=True)):
            decision = issue_ballot.diagnose([entry], gate, 0, prior, False)
            self.assertNotIn(decision['issue_decisions'][0]['status'], ('rejected', 'verified'))


if __name__ == '__main__':
    unittest.main()
