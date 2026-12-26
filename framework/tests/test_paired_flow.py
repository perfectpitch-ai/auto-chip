"""collab 双审的并行、返修和最终验收。"""
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
from core import artifacts as a
from core.controller import Controller
from stages import paired


class PairedFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'block'
        self.backend = SyntheticBackend()
        self.s = Controller(self.block, F, self.agent, self.backend.eda)
        self.s.initialize('example')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=100, max_storage_bytes=200_000_000))
        self.failing = set()
        self.invalid = set()
        self.barriers = {phase: threading.Barrier(2, timeout=8) for phase in paired.DECISIONS}
        self.received = []

    def agent(self, block, framework, state, task):
        packet, outbox = self.backend.agent(block, framework, state, task)
        key = task['id']
        inputs = outbox.parent/'input'
        if key in ('3.1', '3.2') and (inputs/paired.FEEDBACK).exists():
            self.received.append((key, a.read_json(inputs/paired.FEEDBACK)))
        phase = key.rsplit('.', 1)[0]
        if phase in paired.DECISIONS:
            if task['attempt'] == 1:
                self.barriers[phase].wait()
            self.assertFalse(list((inputs/'contracts').glob('3.*.json')))
            file = outbox/task['outputs'][0]
            report = a.read_json(file)
            if (key, task['attempt']) in self.failing:
                issue = dict(requirement_id='SPEC-001', check_ids=['CHK-001'], suggested_side='verification',
                             problem='实际判定遗漏保持场景', action='补停顿时判据',
                             evidence_refs=['sources/BlockSPEC.md#L1','engineering/verification/dut.sv#L4'])
                report.update(verdict='FAIL', issues=[issue])
                a.write_json(file, report)
            if (key, task['attempt']) in self.invalid:
                a.write_json(file, dict(report, coverage={}))
        return packet, outbox

    def test_paired_success(self):
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual([r['stage'] for r in self.s.state['collab']['reviews']], ['plan','exit'])
        self.assertEqual(self.backend.regressions, 1)

    def test_merge_both_findings_and_single_exit_rejection(self):
        self.failing = {('3.plan.gpt',1), ('3.plan.gemini',1), ('3.exit.gemini',2)}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.regressions, 2)
        history = self.s.state['collab']['reviews']
        self.assertEqual([(r['stage'], r['verdict']) for r in history],
                         [('plan','FAIL'),('plan','PASS'),('exit','FAIL'),('plan','PASS'),('exit','PASS')])
        self.assertEqual([issue['reviewer'] for issue in history[0]['issues']], ['gpt', 'gemini'])
        self.assertEqual(history[2]['reports']['gpt']['verdict'], 'PASS')
        self.assertEqual([issue['reviewer'] for issue in history[2]['issues']], ['gemini'])
        delivery = self.block/'delivery'/self.s.state['run_id']
        self.assertEqual(a.read_json(delivery/'interface/paired-reviews.json'), history)
        self.assertIn('实际判定遗漏保持场景', (delivery/'documents/双审记录.md').read_text())
        self.assertFalse((delivery/paired.FEEDBACK).exists())
        self.assertEqual(len(self.received), 4)
        for key, data in self.received:
            self.assertEqual(len(data['issues']), 2 if data['stage']=='plan' else 1)
            self.assertNotIn('evidence_refs', data['issues'][0])

    def test_invalid_seat_is_retried_without_overriding_its_peer(self):
        self.invalid = {('3.plan.gemini',1)}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '3.plan.gemini')
        self.assertEqual(self.backend.regressions, 0)
        self.s.resume('重交本轮报告', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gemini'), 2)

    def test_recheck_both_reports_at_delivery(self):
        self.s.run(14)
        seat = self.s.state['tasks']['3.exit.gpt']
        self.assertIn('contracts/3.exit.gpt.json', self.s.state['approved_snapshot']['artifacts'])
        record = a.task_directory(self.block, self.s.state, seat) / 'submission.json'
        a.write_json(record, {})
        acceptance = self.s.run(1)['acceptance']
        self.assertEqual(acceptance['acceptance_status'], 'FAIL')
        self.assertTrue(any('invalid_paired_review' in reason for reason in acceptance['failures']))

    def test_limits_do_not_silently_pass(self):
        self.failing = {('3.plan.gpt', n) for n in range(1, 5)}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '3.plan')
        self.assertEqual(self.backend.regressions, 0)
        self.assertIsNone(self.s.state['approved_snapshot'])
        self.assertEqual(len(self.s.state['collab']['reviews']), 4)
        summary = result['paired_reviews']
        self.assertEqual(summary['rounds'][-1]['reviewers'], {'gpt': 'FAIL', 'gemini': 'PASS'})
        self.assertEqual(summary['latest_issues'][0]['reviewer'], 'gpt')
        self.assertIn('实际判定遗漏保持场景', Path(summary['report']).read_text())
        self.assertEqual(len(a.read_json(self.s.run_dir/'interface/paired-reviews.json')), 4)
        with self.assertRaises(a.HarnessError):
            self.s.resume('强制仿真', route='retest')
        self.s.resume('修订后继续评审', route='replan-both')
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])

    def test_do_not_charge_for_half_a_pair(self):
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=4))
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('预算', result['wait']['reason'])
        self.assertEqual(result['counters']['agent_calls'], 3)
        self.assertEqual(self.backend.regressions, 0)

    def test_one_dispatch_step_still_starts_both(self):
        self.s.run(4)
        result = self.s.run(1)
        self.assertEqual(result['tasks']['3.plan.gpt'], 'DONE')
        self.assertEqual(result['tasks']['3.plan.gemini'], 'DONE')
        self.assertEqual(result['tasks']['3.plan'], 'PENDING')
        self.assertEqual(self.backend.regressions, 0)
