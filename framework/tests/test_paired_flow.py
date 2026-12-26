"""collab 双审的并行、返修和最终验收。"""
from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
from capabilities import artifacts as a
from engine.controller import Controller
from engine.nodes import paired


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
        self.findings = {}
        self.invalid = set()
        self.barriers = {phase: threading.Barrier(2, timeout=8) for phase in paired.DECISIONS}
        self.received = []

    def agent(self, block, framework, state, task):
        packet, outbox = self.backend.agent(block, framework, state, task)
        key = task['id']
        inputs = outbox.parent/'input'
        if key in ('3.1', '3.2') and (inputs/paired.FEEDBACK).exists():
            self.received.append((key, a.read_json(inputs/paired.FEEDBACK)))
        if key in ('3.5.audit', '3.exit.gpt', '3.exit.gemini'):
            self.assertTrue(list((inputs/'evidence/raw').glob('3.mutation-*/mutation-M*/vcs/simulate.log')))
        if key in ('3.1', '3.2', '3.plan.gpt', '3.plan.gemini'):
            self.assertFalse(list((inputs/'evidence/raw').glob('3.mutation-*')))
        if key == '3.1':
            self.assertFalse((inputs/'contracts/criteria.json').exists())
        phase = key.rsplit('.', 1)[0]
        if phase in paired.DECISIONS:
            if task['attempt'] == 1:
                self.barriers[phase].wait()
            self.assertFalse(list((inputs/'contracts').glob('3.*.json')))
            file = outbox/task['outputs'][0]
            report = a.read_json(file)
            if (key, task['attempt']) in self.failing:
                issue = dict(severity='P1', category='missing_check', scenario_id='SC-001',
                             requirement_id='SPEC-001', check_ids=['CHK-001'], suggested_side='verification',
                             problem='实际判定遗漏保持场景', action='补停顿时判据',
                             evidence_refs=['sources/BlockSPEC.md#L1','engineering/verification/dut.sv#L4'])
                report.update(verdict='FAIL', issues=[issue])
                a.write_json(file, report)
            if (key, task['attempt']) in self.findings:
                severity,category = self.findings[key,task['attempt']]
                report['issues'].append(dict(severity=severity, category=category, scenario_id='SC-001',
                    requirement_id='SPEC-001',check_ids=['CHK-001'],suggested_side='verification',
                    problem='测试恒零假设',action='验证恒零故障会触发比较',
                    evidence_refs=['sources/BlockSPEC.md#L1','engineering/verification/dut.sv#L4']))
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
        self.assertNotIn('1', self.backend.agent_calls)
        self.assertEqual(self.backend.agent_calls.count('2.criteria'), 1)
        self.assertEqual([p['status'] for p in result['phases']], ['DONE'] * 4)
        self.assertEqual([k for p in result['phases'] for k in p['tasks']], list(self.s.program.tasks))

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
        self.assertEqual([k for k, _ in self.received], ['3.2', '3.2'])
        self.assertEqual(self.backend.agent_calls.count('3.1'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 3)
        self.assertEqual([r['reuse']['origin'] for r in self.s.state['collab']['messages'][1:]], ['plan', 'exit'])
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
        self.s.run(17)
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
        self.assertNotIn('3.plan.gpt', self.backend.agent_calls)
        self.assertNotIn('3.plan.gemini', self.backend.agent_calls)
        self.assertEqual(self.backend.regressions, 0)

    def test_one_dispatch_step_still_starts_both(self):
        self.s.run(5)
        result = self.s.run(1)
        self.assertEqual(result['tasks']['3.plan.gpt'], 'DONE')
        self.assertEqual(result['tasks']['3.plan.gemini'], 'DONE')
        self.assertEqual(result['tasks']['3.plan'], 'PENDING')
        self.assertEqual(self.backend.regressions, 0)

    def test_advice_and_empirical_checks_survive_replanning(self):
        self.findings = {('3.plan.gpt', 1): ('P1', 'empirical'), ('3.exit.gpt', 2): ('P2', 'enhancement')}
        self.failing = {('3.plan.gemini', 1)}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(len(self.s.state['tasks']['3.mutation']['result']['results']), 2)
        self.assertEqual(self.s.state['collab']['reviews'][-1]['issues'][0]['severity'], 'P2')
        self.assertEqual(self.backend.agent_calls.count('2.criteria'), 1)
        self.assertEqual(self.backend.regressions, 1)

    def test_survivor_forces_new_regression_and_locked_edit(self):
        def injected(block, framework, state, task):
            report, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.mutation':
                if task['attempt'] == 1:
                    report['results'][0].update(status='SURVIVED', detected_by=[])
                else:
                    read = lambda n: a.Store(block).get(state['artifacts'][n]['sha256'])
                    import json
                    self.assertEqual(json.loads(read('feedback/locked-mutants.json'))['mutants'],
                                     json.loads(read('contracts/mutants.json'))['mutants'])
            return report, entries
        self.s.eda_backend = injected
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(self.backend.agent_calls.count('3.5.audit'), 1)
        self.assertEqual(self.backend.agent_calls.count('2.criteria'), 1)
        self.assertEqual(self.s.state['collab']['assurance'][1]['failures'], ['M001:SURVIVED'])

    def test_invalid_mutant_does_not_count_as_detection(self):
        def injected(block, framework, state, task):
            report, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.mutation':
                report['results'][0].update(status='INVALID', detected_by=[])
            return report, entries
        self.s.eda_backend = injected
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.mutation')
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 2)
        self.assertEqual(self.backend.regressions, 1)
        self.assertNotIn('3.5.audit', self.backend.agent_calls)
        self.assertIsNone(self.s.state['approved_snapshot'])

    def test_missing_scenario_repaired_before_mutation(self):
        def injected(block, framework, state, task):
            report, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.4' and task['attempt'] == 1:
                entries[report['reports'][0]['evidence_prefix']+'vcs/simulate.log']['sha256'] = a.Store(block).put(
                    'HARNESS_CHECK CHK-001 PASS\nHARNESS_DONE simulate\n')
            return report, entries
        self.s.eda_backend = injected
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 1)
        self.assertFalse(self.s.state['collab']['assurance'][0]['passed'])

    def test_frozen_mutation_result_rechecked(self):
        self.s.run(17)
        self.s.state['tasks']['3.mutation']['result']['results'][0]['status'] = 'SURVIVED'
        result = self.s.run(1)
        self.assertEqual(result['acceptance']['acceptance_status'], 'FAIL')
        self.assertIn('invalid_scenario_or_mutation', str(result['acceptance']['failures']))

    def test_tool_error_retries_original_plan(self):
        def injected(block, framework, state, task):
            report, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.mutation' and task['attempt'] == 1:
                report['results'][0].update(status='ERROR', detected_by=[], reason='license timeout')
            return report, entries
        self.s.eda_backend = injected
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.mutation')
        self.assertNotIn('3.5.audit', self.backend.agent_calls)
        self.s.resume('许可证恢复', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.agent_calls.count('3.mutants'), 1)

    def test_invalid_source_lines_and_missing_map_block_before_review(self):
        def wrong_mapping(block, framework, state, task):
            packet, outbox = self.agent(block, framework, state, task)
            if task['id'] == '3.2':
                path = outbox/'contracts/scenario-map.json'
                mapping = a.read_json(path)
                mapping['scenarios'][0]['checker_ref'] = 'engineering/verification/dut.sv#L999'
                a.write_json(path, mapping)
            return packet, outbox
        self.s.agent_backend = wrong_mapping
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.2')
        self.assertEqual(self.backend.regressions, 0)
        self.assertNotIn('3.plan.gemini', self.backend.agent_calls)

    def test_plan_revision_separate_from_debug_ownership(self):
        self.backend.fail_rounds = 1
        self.failing = {('3.plan.gemini', 2)}

        def revised(block, framework, state, task):
            packet, outbox = self.agent(block, framework, state, task)
            if task['id'] == '3.2' and task['attempt'] >= 2:
                sync = outbox/'contracts/verification-sync.json'
                value = a.read_json(sync)
                self.assertEqual([action['action'] for action in value['actions']], ['no_change'])
                with (outbox/'engineering/verification/dut.sv').open('a') as tb:
                    tb.write('// extend verification after independent review\n')
                if task['attempt'] == 3:
                    value['message'] = '补齐 SC-001 保持检查，未改设计构建问题'
                    a.write_json(sync, value)
            return packet, outbox

        self.s.agent_backend = revised
        result = self.s.run(100)
        self.assertIn('no_change', result['wait']['reason'])
        self.s.resume('同步注明本侧修复的方案反馈编号', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(self.s.state['collab']['workspace']['pool'][0]['owners'], ['design'])
