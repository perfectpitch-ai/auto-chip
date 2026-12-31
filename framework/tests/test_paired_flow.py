"""collab 方案与出口各由一名 GPT 评审，保留返修和完整实测。"""
from pathlib import Path
import sys
import tempfile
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
        self.s.initialize('example', flow='collab')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=100, max_storage_bytes=200_000_000))
        self.failing = set()
        self.findings = {}
        self.invalid = set()
        self.received = []

    def agent(self, block, framework, state, task):
        packet, outbox = self.backend.agent(block, framework, state, task)
        key = task['id']
        inputs = outbox.parent/'input'
        if key in ('3.1', '3.2') and (inputs/paired.FEEDBACK).exists():
            self.received.append((key, a.read_json(inputs/paired.FEEDBACK)))
        if key in ('3.5.audit', '3.exit.gpt'):
            self.assertTrue(list((inputs/'evidence/raw').glob('3.mutation-*/mutation-M*/vcs/simulate.log')))
        if key in ('3.1', '3.2', '3.plan.gpt'):
            self.assertFalse(list((inputs/'evidence/raw').glob('3.mutation-*')))
        if key == '3.1':
            self.assertFalse((inputs/'contracts/criteria.json').exists())
        phase = key.rsplit('.', 1)[0]
        if phase in paired.DECISIONS:
            self.assertEqual(key, phase + '.gpt')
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

    def test_gpt_alone_reviews_both_gates(self):
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        history = self.s.state['collab']['reviews']
        self.assertEqual([r['stage'] for r in history], ['plan','exit'])
        self.assertFalse(any(task.endswith('.gemini') for task in result['tasks']))
        self.assertEqual([k for k in self.backend.agent_calls if k.startswith(('3.plan.', '3.exit.'))],
                         ['3.plan.gpt', '3.exit.gpt'])
        for review in history:
            self.assertEqual(set(review['reports']), {'gpt'})
            self.assertEqual(set(review['models']), {'gpt'})
            self.assertEqual(review['reports']['gpt']['verdict'], 'PASS')
        delivery = self.block/'delivery'/self.s.state['run_id']
        self.assertFalse(list(delivery.rglob('*gemini*')))
        self.assertEqual(a.read_json(delivery/'interface/paired-reviews.json'), history)
        self.assertEqual(self.s.state['tasks']['3.mutation']['outcome'], 'PASS')
        self.assertEqual(self.s.state['collab']['audits'][-1]['verdict'], 'PASS')
        self.assertEqual(self.backend.regressions, 1)
        self.assertNotIn('1', self.backend.agent_calls)
        self.assertEqual(self.backend.agent_calls.count('2.criteria'), 1)
        self.assertEqual([p['status'] for p in result['phases']], ['DONE'] * 4)
        self.assertEqual([k for p in result['phases'] for k in p['tasks']], list(self.s.program.tasks))

    def test_legacy_run_requires_explicit_rebase_without_reusing_reports(self):
        self.s.run(5)
        state = self.s.state
        state['baseline']['framework_hash'] = '0'*64
        for phase in ('plan', 'exit'):
            gate = '3.' + phase
            key = gate + '.gemini'
            tasks = state['tasks']
            tasks[key] = dict(tasks[gate + '.gpt'], id=key, role_base=key, outputs=['contracts/' + key + '.json'])
            tasks[gate]['deps'].append(key)
            tasks[gate]['sources'].extend(tasks[key]['outputs'])
        state['collab']['reviews'] = [dict(stage='plan', round=1, verdict='FAIL', issues=[],
                                            reports={'gpt':dict(verdict='PASS'), 'gemini':dict(verdict='FAIL')})]
        self.s.artifact('docs/双审记录.md', '旧版评审记录')
        self.s.save('old_review_checkpoint')
        resumed = Controller(self.block, F, self.agent, self.backend.eda)
        prior = resumed.summary()['paired_reviews']
        self.assertEqual(prior['rounds'][0]['reviewers'], {'gpt':'PASS', 'gemini':'FAIL'})
        self.assertEqual(Path(prior['report']).read_text(), '旧版评审记录')
        self.assertEqual(resumed.run(100)['wait']['category'], 'changed')
        self.assertEqual(self.backend.regressions, 0)
        with self.assertRaisesRegex(a.HarnessError, 'accept-changes'):
            resumed.resume('不能静默更换评审')
        resumed.resume('改用 GPT 并重新运行', accept_changes=True)
        self.assertEqual(resumed.state['epoch'], 1)
        self.assertFalse(resumed.state['collab'].get('reviews'))
        self.assertNotIn('docs/双审记录.md', resumed.state['artifacts'])
        self.assertFalse(any(k.endswith('.gemini') for k in resumed.state['tasks']))
        self.assertEqual(resumed.run(100)['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.agent_calls.count('2.criteria'), 2)

    def test_single_worker_and_exact_budget_keep_all_checks(self):
        workflow = self.block/'config/workflow.yaml'
        a.write_config(workflow, dict(a.read_config(workflow), max_parallel_agents=1))
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=7))
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(result['counters']['agent_calls'], 7)
        self.assertEqual(self.backend.agent_calls,
                         ['2.criteria','3.1','3.2','3.plan.gpt','3.mutants','3.5.audit','3.exit.gpt'])

    def test_merge_multiple_gpt_findings_and_reject_exit(self):
        self.failing = {('3.plan.gpt',1), ('3.exit.gpt',2)}
        self.findings = {('3.plan.gpt',1): ('P2', 'enhancement')}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.regressions, 2)
        history = self.s.state['collab']['reviews']
        self.assertEqual([(r['stage'], r['verdict']) for r in history],
                         [('plan','FAIL'),('plan','PASS'),('exit','FAIL'),('plan','PASS'),('exit','PASS')])
        self.assertEqual([issue['reviewer'] for issue in history[0]['issues']], ['gpt', 'gpt'])
        self.assertEqual(history[2]['reports']['gpt']['verdict'], 'FAIL')
        self.assertEqual([i['disposition'] for i in history[0]['issues']], ['required', 'advisory'])
        self.assertEqual(result['paired_reviews']['review_round'], 3)
        self.assertIn('测试恒零假设', Path(result['paired_reviews']['suggestions']).read_text())
        self.assertEqual([issue['reviewer'] for issue in history[2]['issues']], ['gpt'])
        delivery = self.block/'delivery'/self.s.state['run_id']
        self.assertEqual(a.read_json(delivery/'interface/paired-reviews.json'), history)
        self.assertIn('实际判定遗漏保持场景', (delivery/'documents/评审记录.md').read_text())
        self.assertFalse((delivery/paired.FEEDBACK).exists())
        self.assertEqual([k for k, _ in self.received], ['3.2', '3.2'])
        self.assertEqual(self.backend.agent_calls.count('3.1'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 3)
        self.assertEqual([r['reuse']['origin'] for r in self.s.state['collab']['messages'][1:]], ['plan', 'exit'])
        for key, data in self.received:
            self.assertEqual([i['category'] for i in data['issues']], ['missing_check'])
            self.assertEqual([b['issue_indexes'] for b in data['batches']], [[0]])
            self.assertNotIn('evidence_refs', data['issues'][0])

    def test_invalid_gpt_report_retries_only_review(self):
        self.invalid = {('3.plan.gpt',1)}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '3.plan.gpt')
        self.assertEqual(self.backend.regressions, 0)
        self.s.resume('重交本轮报告', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 2)
        self.assertEqual(result['paired_reviews']['review_round'], 1)
        self.assertEqual(self.backend.agent_calls.count('3.1'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 1)
        self.assertNotIn('3.plan.gemini', self.backend.agent_calls)

    def check_receipt_at_delivery(self, key):
        self.s.run(15)
        seat = self.s.state['tasks'][key]
        self.assertIn('contracts/'+key+'.json', self.s.state['approved_snapshot']['artifacts'])
        record = a.task_directory(self.block, self.s.state, seat) / 'submission.json'
        a.write_json(record, {})
        acceptance = self.s.run(1)['acceptance']
        self.assertEqual(acceptance['acceptance_status'], 'FAIL')
        self.assertTrue(any('invalid_paired_review' in reason for reason in acceptance['failures']))

    def test_recheck_plan_receipt_at_delivery(self):
        self.check_receipt_at_delivery('3.plan.gpt')

    def test_recheck_exit_receipt_at_delivery(self):
        self.check_receipt_at_delivery('3.exit.gpt')

    def test_limits_do_not_silently_pass(self):
        self.failing = {('3.plan.gpt', n) for n in range(1, 5)}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '3.plan')
        self.assertEqual(self.backend.regressions, 0)
        self.assertIsNone(self.s.state['approved_snapshot'])
        self.assertEqual(len(self.s.state['collab']['reviews']), 3)
        self.assertEqual(result['wait']['category'], 'review_limit')
        self.assertEqual(result['wait']['review_round'], 3)
        self.assertEqual(result['wait']['review_limit'], 3)
        notice = (self.s.run_dir/result['wait']['report']).read_text()
        for text in ('3/3', 'SPEC-001', '实际判定遗漏保持场景', '补停顿时判据'):
            self.assertIn(text, notice)
        self.assertNotIn('--retry', notice)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 3)
        summary = result['paired_reviews']
        self.assertEqual(summary['rounds'][-1]['reviewers'], {'gpt': 'FAIL'})
        self.assertEqual(summary['latest_issues'][0]['reviewer'], 'gpt')
        self.assertIn('实际判定遗漏保持场景', Path(summary['report']).read_text())
        self.assertEqual(len(a.read_json(self.s.run_dir/'interface/paired-reviews.json')), 3)
        calls = list(self.backend.agent_calls)
        resumed = Controller(self.block, F, self.agent, self.backend.eda)
        for option in ({}, dict(retry=True), dict(route='retest'), dict(route='replan-both'),
                       dict(accept_changes=True), dict(extra_repairs=3)):
            with self.subTest(option=option), self.assertRaisesRegex(a.HarnessError, '评审轮次已达上限'):
                resumed.resume('尝试恢复', **option)
        self.assertEqual(resumed.run(100)['wait'], result['wait'])
        self.assertEqual(self.backend.agent_calls, calls)

    def test_advice_on_last_round_is_saved_and_never_dispatched(self):
        self.failing = {('3.plan.gpt', 1), ('3.exit.gpt', 2)}
        self.findings = {('3.plan.gpt', 3): ('P2', 'enhancement'), ('3.exit.gpt', 3): ('P2', 'enhancement')}
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(result['paired_reviews']['review_round'], 3)
        self.assertEqual(result['issues'], {})
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 3)
        self.assertEqual(self.backend.agent_calls.count('3.exit.gpt'), 2)
        delivery = self.block/'delivery'/result['run_id']
        suggestions = (delivery/'documents/评审建议.md').read_text()
        self.assertIn('方案', suggestions)
        self.assertIn('出口', suggestions)
        self.assertEqual(suggestions.count('测试恒零假设'), 2)
        self.assertNotIn('实际判定遗漏保持场景', suggestions)

    def test_exit_failure_stops_after_three_revisions_across_all_gates(self):
        self.failing = {('3.plan.gpt', 1), ('3.exit.gpt', 2), ('3.exit.gpt', 3)}
        self.findings = {('3.exit.gpt', 3): ('P2', 'enhancement')}
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'review_limit')
        self.assertEqual(result['wait']['task_id'], '3.exit')
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(len(self.received), 2)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 3)
        self.assertIsNone(self.s.state['approved_snapshot'])
        self.assertNotIn('测试恒零假设', (self.s.run_dir/result['wait']['report']).read_text())
        self.assertIn('测试恒零假设', Path(result['paired_reviews']['suggestions']).read_text())

    def test_missed_mutant_exhausts_shared_budget_before_audit(self):
        self.failing = {('3.plan.gpt', 1), ('3.plan.gpt', 2)}
        def injected(block, framework, state, task):
            report, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.mutation':
                report['results'][0].update(status='SURVIVED', detected_by=[])
            return report, entries
        self.s.eda_backend = injected
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'review_limit')
        self.assertEqual(result['wait']['task_id'], '3.mutation')
        self.assertEqual(self.backend.regressions, 1)
        self.assertNotIn('3.5.audit', self.backend.agent_calls)
        self.assertIn('SC-001', (self.s.run_dir/result['wait']['report']).read_text())

    def test_audit_failure_uses_the_remaining_round(self):
        self.failing = {('3.plan.gpt', 1), ('3.plan.gpt', 2)}
        def injected(block, framework, state, task):
            packet, outbox = self.agent(block, framework, state, task)
            if task['id'] == '3.5.audit':
                path = outbox/'contracts/spec-audit.json'
                audit = a.read_json(path)
                audit['verdict'] = 'FAIL'
                audit['points'][0].update(verdict='FAIL', suggested_side='verification',
                                          reason='未检测复位值', suggestion='可选波形标记')
                a.write_json(path, audit)
            return packet, outbox
        self.s.agent_backend = injected
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'review_limit')
        self.assertEqual(result['wait']['task_id'], '3.5')
        self.assertIn('未检测复位值', (self.s.run_dir/result['wait']['report']).read_text())
        self.assertIn('可选波形标记', Path(result['paired_reviews']['suggestions']).read_text())
        self.assertEqual(self.s.state['collab']['batches'], [])
        self.assertNotIn('3.exit.gpt', self.backend.agent_calls)

    def test_execution_failure_on_last_revision_cannot_reopen_authors(self):
        self.failing = {('3.plan.gpt', 1), ('3.plan.gpt', 2)}
        self.backend.fail_rounds = 1
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'review_limit', result['wait'])
        self.assertEqual(result['wait']['task_id'], '3.5')
        self.assertEqual(self.backend.regressions, 1)
        self.assertEqual(self.s.state['collab']['batches'], [])
        self.assertNotIn('3.exit.gpt', self.backend.agent_calls)

    def test_yaml_cap_can_be_lower_but_never_higher(self):
        workflow = self.block/'config/workflow.yaml'
        cfg = a.read_config(workflow)
        for value in (0, 4, True):
            a.write_config(workflow, dict(cfg, max_review_rounds=value))
            with self.subTest(value=value), self.assertRaises(a.HarnessError):
                a.configs(self.block)
        a.write_config(workflow, dict(cfg, max_review_rounds=1))
        self.failing = {('3.plan.gpt', 1)}
        result = self.s.run(100)
        self.assertEqual(result['wait']['review_limit'], 1)
        self.assertEqual(result['wait']['review_round'], 1)
        self.assertEqual(self.received, [])

    def test_missing_review_budget_stops_before_build(self):
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=3))
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('预算', result['wait']['reason'])
        self.assertEqual(result['counters']['agent_calls'], 3)
        self.assertNotIn('3.plan.gpt', self.backend.agent_calls)
        self.assertNotIn('3.plan.gemini', self.backend.agent_calls)
        self.assertEqual(self.backend.regressions, 0)

    def test_one_dispatch_step_starts_gpt_only(self):
        self.s.run(5)
        result = self.s.run(1)
        self.assertEqual(result['tasks']['3.plan.gpt'], 'DONE')
        self.assertNotIn('3.plan.gemini', result['tasks'])
        self.assertEqual(result['counters']['agent_calls'], 4)
        self.assertEqual(result['tasks']['3.plan'], 'PENDING')
        self.assertEqual(self.backend.regressions, 0)

    def test_advice_and_empirical_checks_survive_replanning(self):
        self.findings = {('3.plan.gpt', 1): ('P1', 'empirical'), ('3.exit.gpt', 2): ('P2', 'enhancement')}
        self.failing = {('3.plan.gpt', 1)}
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
        self.s.run(15)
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
        self.assertNotIn('3.plan.gpt', self.backend.agent_calls)

    def test_plan_revision_separate_from_debug_ownership(self):
        self.backend.fail_rounds = 1
        self.failing = {('3.plan.gpt', 2)}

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
