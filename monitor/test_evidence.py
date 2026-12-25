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
        self.state = dict(status='COMPLETE', run_id='run', acceptance=dict(approved_snapshot='fixed'),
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
