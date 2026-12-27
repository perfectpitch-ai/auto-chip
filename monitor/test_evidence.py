"""补充材料只能与相同冻结版本一起显示，观察项不替代验收指标。"""
import hashlib
import unittest
import evidence


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.dashboard = (b"Date: hidden\nTotal Coverage Summary\n"
                          b"SCORE LINE COND TOGGLE BRANCH GROUP\n82 100 99.58 10.41 100 100\n")
        self.path = 'evidence/raw/3.4-a1/coverage-base-1/vcs/urgReport/dashboard.txt'
        item = dict(task_id='3.4', sha256=hashlib.sha256(self.dashboard).hexdigest())
        self.state = dict(status='COMPLETE', run_id='run', acceptance=dict(approved_snapshot='fixed', acceptance_status='PASS'),
                          baseline=dict(inputs={'spec':'a'}, scope_sha='scope'),
                          approved_snapshot=dict(hash='fixed', artifacts={self.path:item}))
        pair = dict(design='run', verification='run', status='PASS')
        self.report = dict(mode='single', assessment_only=True, frozen=['fixed'], inputs={'spec':'a'},
                           scope='scope', detected=1, evaluable=2, pairs=[pair], mutations=[
                            dict(pair, status='DETECTED', mutation='carry'),
                            dict(pair, status='SURVIVED', mutation='irq', private_log='sensitive')])

    def test_urg_verifies_frozen_digest(self):
        def read(path, limit):
            self.assertEqual(path, 'delivery/run/' + self.path)
            return self.dashboard
        self.assertEqual(evidence.urg(self.state, read),
                         dict(LINE=100, COND=99.58, TOGGLE=10.41, BRANCH=100, GROUP=100))
        self.assertIsNone(evidence.urg(self.state, lambda *_: self.dashboard + b'\n'))
        self.state['approved_snapshot']['hash'] = 'earlier'
        self.assertIsNone(evidence.urg(self.state, read))

    def test_benchmark_requires_matching_run_inputs_and_controls(self):
        self.assertEqual(evidence.benchmark(self.state, self.report),
                         dict(total=2, detected=1, missed=['irq'], excluded=0))
        for changes in (dict(inputs={}), dict(frozen=['old']), dict(mode='cross'), dict(detected=2),
                        dict(scope='old'), dict(pairs=[]), dict(assessment_only=False)):
            self.assertIsNone(evidence.benchmark(self.state, dict(self.report, **changes)))
        self.report['mutations'][0]['verification'] = 'other'
        self.assertIsNone(evidence.benchmark(self.state, self.report))

    def test_default_scope_equivalents_and_wrong_checker(self):
        self.state['baseline'].pop('scope_sha')
        self.report.update(scope=None, evaluable=3)
        self.report['mutations'] += [dict(status='EQUIVALENT', mutation='old'),
            dict(design='run', verification='run', status='WRONG_CHECKER', mutation='late'),
            dict(design='run', verification='run', status='INCONCLUSIVE', mutation='error')]
        self.assertEqual(evidence.benchmark(self.state, self.report),
                         dict(total=3, detected=1, missed=['irq', 'late'], wrong_checker=1, excluded=2))
        self.state['acceptance']['acceptance_status'] = 'FAIL'
        self.assertIsNone(evidence.benchmark(self.state, self.report))

    def test_external_scores_only_publish_matching_scalars(self):
        self.state.update(flow='collab')
        self.state['acceptance']['run_id'] = self.state['approved_snapshot']['run_id'] = 'run'
        self.state['approved_snapshot']['artifacts']['engineering/design/dut.sv'] = dict(sha256='dut')
        info = dict(run_id='run', spec_verified=True, flow='collab', workflow_id='collab',
                    acceptance='PASS', approved_snapshot='fixed', sources={'dut.sv': 'dut'})
        row = dict(name='02_event_csr', score=80, status='mismatch', spec_hash='a', harness=info, detail='private')
        report = dict(mode='score', cases=[dict(row, harness=dict(info, run_id='other')), row], suite='a'*64)
        self.assertEqual(evidence.external_score(self.state, report),
                         dict(case='02', status='mismatch', score=80, grader='a'*12))
        for field in (dict(mode='selftest'), dict(cases=[row, row]), dict(cases=[dict(row, spec_hash='b')]),
                      dict(cases=[dict(row, score=-1)]), dict(cases=[dict(row, status='pass')])):
            self.assertIsNone(evidence.external_score(self.state, dict(report, **field)))
        for field in (dict(spec_verified=False), dict(approved_snapshot='stale'), dict(sources={'dut.sv': 'stale'}),
                      dict(acceptance='FAIL'), dict(workflow_id='other'), dict(run_id='other')):
            self.assertIsNone(evidence.external_score(self.state,
                dict(report, cases=[dict(row, harness=dict(info, **field))])))
