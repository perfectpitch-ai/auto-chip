"""Single-report checks for both model families and both collab gates."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import artifacts as a, collab_review as review


RTL = 'engineering/design/unit.sv'
TB = 'engineering/verification/tb.sv'
LOG = 'evidence/raw/3.4-a1/simulate-default-1/vcs/simulate.log'
SOURCE = 'sources/BlockSPEC.md'
MATRIX = {'SPEC-001': ['CHECK', 'RESET'], 'SPEC-002': ['CHECK']}


class CollabReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name)
        self.store = a.Store(self.block)
        spec = self.store.put('SPEC-001 复位清零\nSPEC-002 未使能时保持\n')
        self.state = dict(epoch=0, flow='collab', artifacts={}, tasks={},
                          baseline=dict(hash='baseline', inputs=dict(spec=spec)))
        self.put(review.MATRIX, dict(requirements=[dict(id=key, source='spec', checks=checks)
                                                  for key, checks in MATRIX.items()]))
        for plan in review.PLANS:
            self.put(plan, '复位清零，未使能时保持。\n\n')
        self.put(RTL, 'module unit; endmodule')
        self.put(TB, 'module tb; endmodule')
        self.put('contracts/spec-audit.json', dict(verdict='PASS'))
        self.put('feedback/gate.json', dict(passed=True))
        self.put(review.REGRESSION, dict(status='PASS', reports=[]))
        self.put('contracts/criteria.json', dict(scenarios=[dict(id='SC-001', requirement_id='SPEC-001')]))
        self.put('contracts/scenario-map.json', dict(scenarios=[dict(id='SC-001', check_id='RESET')]))
        self.put('evidence/scenarios.json', dict(passed=True))
        self.put('evidence/mutation.json', dict(results=[dict(status='KILLED')]))

    def put(self, name, value):
        raw = value if isinstance(value, str) else a.canonical(value)
        self.state['artifacts'][name] = dict(sha256=self.store.put(raw))

    def report(self, name='3.plan.gpt', failure=False, evidence='evidence/regression.json#L1'):
        refs = [p+'#L1' for p in sorted(review.PLANS) + [RTL, TB]]
        sources = ['input:spec', review.MATRIX, 'contracts/criteria.json', 'contracts/scenario-map.json', 'engineering:*', *review.PLANS]
        if name.startswith('3.exit.'):
            sources.extend(['evidence/scenarios.json', 'evidence/mutation.json', 'contracts/spec-audit.json', 'feedback/gate.json', 'diagnostic-evidence:*'])
            refs.extend(['contracts/spec-audit.json#L1', evidence])
        self.task = dict(id=name, attempt=2, kind='agent', deps=[], sources=sources)
        self.task['basis_hash'] = a.task_basis(self.state, self.task)
        issues = [dict(severity='P1', category='missing_check', scenario_id='SC-001', requirement_id='SPEC-001', check_ids=['RESET'], suggested_side='verification',
                       problem='复位期间屏蔽了比较。', action='增加复位期间的输出检查。',
                       evidence_refs=[SOURCE+'#L1', TB+'#L1'])] if failure else []
        return dict(task_id=name, attempt=2, basis_hash=self.task['basis_hash'], summary='检查复位与保持',
                    verdict='FAIL' if issues else 'PASS', coverage=MATRIX, evidence_refs=refs, issues=issues)

    def check(self, value):
        review.validate(self.block, self.state, self.task, value)

    def test_both_phases_accept_grounded_pass_and_fail(self):
        for phase in ('plan', 'exit'):
            for seat in ('gpt', 'gemini'):
                for failure in (True, False):
                    self.check(self.report(f'3.{phase}.{seat}', failure))

    def test_no_stale_or_incomplete_reports(self):
        report = self.report()
        for edit in (dict(task_id='3.plan.gemini'), dict(attempt=1), dict(basis_hash='0'*64),
                     dict(verdict='FAIL'), dict(summary='  '), dict(scores={}),
                     dict(coverage={'SPEC-001': ['CHECK', 'RESET']}),
                     dict(coverage=dict(MATRIX, **{'SPEC-001': ['CHECK', 'CHECK']})),
                     dict(evidence_refs=report['evidence_refs'][:-1])):
            with self.subTest(edit=edit), self.assertRaises(a.HarnessError):
                self.check(dict(report, **edit))
        self.put(TB, 'module tb; initial $finish; endmodule')
        with self.assertRaises(a.HarnessError):
            self.check(report)

    def test_issues_must_identify_current_requirement_and_action(self):
        report = self.report(failure=True)
        issue, = report['issues']
        with self.assertRaises(a.HarnessError):
            self.check(dict(report, verdict='PASS'))
        for field in (dict(requirement_id='SPEC-003'), dict(check_ids=['FAKE']), dict(action='  '),
                      dict(problem=' '), dict(evidence_refs=[SOURCE+'#L2', TB+'#L1']),
                      dict(evidence_refs=[SOURCE+'#L1', 'docs/验证方案.md#L2']),
                      dict(evidence_refs=[SOURCE+'#L1', TB+'#L99']),
                      dict(evidence_refs=[SOURCE+'#L1', 'contracts/3.plan.gemini.json#L1'])):
            with self.subTest(field=field), self.assertRaises(a.HarnessError):
                self.check(dict(report, issues=[dict(issue, **field)]))

    def test_exit_requires_execution_and_audit(self):
        for name, override in [('feedback/gate.json', dict(passed=False)),
                               ('contracts/spec-audit.json', dict(verdict='FAIL')),
                               (review.REGRESSION, dict(status='FAIL'))]:
            saved = self.state['artifacts'][name]
            self.put(name, override)
            with self.subTest(name=name), self.assertRaises(a.HarnessError):
                self.check(self.report('3.exit.gpt'))
            self.state['artifacts'][name] = saved

    def test_exit_checks_the_actual_witness_line_before_completion(self):
        result = dict(status='PASS', checks=[dict(id='CHECK', evidence=['vcs/simulate.log'])])
        self.put(review.REGRESSION, dict(status='PASS', reports=[
            dict(tool='simulate', evidence_prefix=LOG[:-len('vcs/simulate.log')], result=result)]))
        self.put(LOG, 'HARNESS_CHECK CHECK PASS\nHARNESS_WITNESS SPEC-002 CHECK 3\n'
                      'HARNESS_DONE simulate\nHARNESS_CHECK CHECK PASS\n')
        self.check(self.report('3.exit.gemini', evidence=LOG+'#L1'))
        witness = dict(path=LOG, line=2, requirement='SPEC-002', check='CHECK', count=3)
        self.put('feedback/gate.json', dict(passed=True, witnesses=[dict(observations=[witness])]))
        self.check(self.report('3.exit.gemini', evidence=LOG+'#L2'))
        for ref in [LOG+'#L1', LOG+'#L3', LOG+'#L4', review.REGRESSION+'#L1']:
            with self.subTest(ref=ref), self.assertRaises(a.HarnessError):
                self.check(self.report('3.exit.gemini', evidence=ref))
        self.put(LOG, 'summary\nHARNESS_WITNESS SPEC-002 CHECK 2\n')
        with self.assertRaises(a.HarnessError):
            self.check(self.report('3.exit.gpt', evidence=LOG+'#L2'))

    def test_grade_controls_and_no_deferred_exit(self):
        for phase, category, grade, verdict, valid in (
                ('plan', 'empirical', 'P1', 'PASS', True),
                ('plan', 'spec_conflict', 'P0', 'FAIL', True),
                ('exit', 'empirical', 'P1', 'PASS', False),
                ('exit', 'missing_function', 'P0', 'PASS', False),
                ('exit', 'missing_check', 'P2', 'PASS', False),
                ('exit', 'enhancement', 'P2', 'PASS', True),
                ('plan', 'enhancement', 'P2', 'FAIL', False)):
            report = self.report('3.'+phase+'.gpt', failure=True)
            report['issues'][0].update(category=category, severity=grade)
            report['verdict'] = verdict
            with self.subTest(phase=phase, category=category, grade=grade):
                if valid:
                    self.check(report)
                else:
                    with self.assertRaises(a.HarnessError):
                        self.check(report)
