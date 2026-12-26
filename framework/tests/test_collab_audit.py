"""独立功能点审查的合成闭环。用实际任务的授权材料、收件、复验和冻结路径。"""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_collab_flow as fixture
from collab_demo import DemoBackend
from capabilities import artifacts as a, scope
from test_harness import acceptance_spec
from engine.nodes.collaboration import ACC, AUDIT, AUDIT_REPORT, AUTHORS, DEBUG, DP, VP


def fail(report, point=0, side='verification', reason='验证未覆盖边界条件'):
    report['verdict'] = 'FAIL'
    report['points'][point].update(verdict='FAIL', suggested_side=side, reason=reason)


def split(report):
    first, = report['points']
    report['points'].append(dict(first, id='POINT-002', behavior='无握手时计数保持不变'))


class AuditTests(unittest.TestCase):
    setUp = fixture.CollabFlow.setUp
    controller = fixture.CollabFlow.controller
    agent = fixture.CollabFlow.agent
    passed = fixture.CollabFlow.passed

    @property
    def book(self):
        return self.s.state['collab']

    def inspect_reports(self, edit):
        def callback(task, packet, out):
            if task['id'] == AUDIT:
                report = a.read_json(out/AUDIT_REPORT)
                edit(report, out.parent/'input')
                a.write_json(out/AUDIT_REPORT, report)
        self.edit = callback

    def rejected_then_retry(self):
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN', result['wait'])
        self.assertEqual(result['wait']['task_id'], AUDIT)
        self.assertIsNone(self.s.state.get('approved_snapshot'))
        self.s = self.controller()
        self.s.resume('更正审查提交，保留本轮仿真', retry=True)

    def test_read_only_auditor_cannot_publish_author_changes(self):
        def edit(task, packet, out):
            if task['id'] != AUDIT:
                return
            self.assertEqual((task['kind'], task['role_base'], task['role_type']),
                             ('agent', 'auditor', 'collab_audit'))
            self.assertEqual(task['role'], 'auditor-e0-a1')
            self.assertEqual(task['outputs'], [AUDIT_REPORT])
            inputs = out.parent/'input'
            for name in ('sources/BlockSPEC.md', DP, VP, ACC, 'engineering/design/dut.sv',
                         'engineering/verification/dut.sv', 'evidence/regression.json',
                         'schemas/spec-audit.schema.json'):
                self.assertTrue((inputs/name).is_file(), name)
            for name in ('live.json', 'collab.py', 'feedback/audit-points.json', AUDIT_REPORT):
                self.assertFalse((inputs/name).exists(), name)
            self.assertFalse((out.parent/'work/engineering').exists())
            packet['artifacts'].append(dict(name='engineering/design/dut.sv', kind='engineering', path=AUDIT_REPORT))
        self.edit = edit
        self.rejected_then_retry()
        self.assertIn('module dut', a.artifact_path(self.s.run_dir, 'engineering/design/dut.sv').read_text())
        self.edit = None
        self.passed()
        self.assertEqual(self.backend.regressions, 1)
        self.assertEqual(self.backend.agent_calls.count(AUDIT), 2)
        self.assertEqual(self.s.state['tasks'][AUDIT]['role'], 'auditor-e0-a2')
        self.assertEqual(len(self.book['audits']), 1)

    def test_suggestion_is_preserved_without_opening_a_repair(self):
        suggestion = '可再加入一组随机握手。'
        self.inspect_reports(lambda report, _: report['points'][0].update(suggestion=suggestion))
        self.passed()
        self.assertEqual(self.backend.regressions, 1)
        self.assertEqual(self.backend.agent_calls.count(AUDIT), 1)
        self.assertEqual(self.s.state['issues'], {})
        self.assertEqual(self.book['batches'], [])
        self.assertEqual(self.book['workspace']['pool'], [])
        self.assertEqual(self.book['audits'][0]['points'][0]['suggestion'], suggestion)
        frozen = self.s.state['approved_snapshot']['artifacts'][AUDIT_REPORT]
        self.assertIn(suggestion.encode(), a.Store(self.block).get(frozen['sha256']))

    def test_suggestions_never_replace_evidence_or_enter_repair_batches(self):
        suggestion = '建议使用更直观的检查名。'
        self.inspect_reports(lambda report, _: report['points'][0].update(suggestion=suggestion, tb_ref=''))
        self.rejected_then_retry()

        def edit(report, _):
            split(report)
            if not self.book['audits']:
                fail(report, reason='无握手时错误更新，检查器漏检')
                for point in report['points']:
                    point['suggestion'] = suggestion

        self.inspect_reports(edit)
        self.passed()
        batch, = self.book['batches']
        issue, = batch['issues']
        self.assertEqual(issue['point_id'], 'POINT-001')
        self.assertEqual(issue['root_cause'], '无握手时错误更新，检查器漏检')
        self.assertNotIn(suggestion, str(batch))
        self.assertNotIn(suggestion, str(self.s.state['issues']))
        self.assertEqual([p['suggestion'] for p in self.book['audits'][0]['points']], [suggestion] * 2)

    def test_missing_or_fabricated_pass_never_reaches_delivery(self):
        def omit(task, packet, out):
            if task['id'] == AUDIT:
                packet['artifacts'] = []
        self.edit = omit
        self.rejected_then_retry()
        for changes in [dict(requirement_id='SPEC-999'), dict(check_ids=['fake']),
                        dict(behavior='  '), dict(reason='  '), dict(verdict='FAIL'),
                        dict(suggestion=' '), dict(suggestion='长' * 801), dict(suggestion=42),
                        dict(verification_ref=''), dict(stimulus_ref=''), dict(tb_ref=''),
                        dict(spec_ref='sources/BlockSPEC.md#L999'),
                        dict(rtl_ref='engineering/verification/dut.sv#L3'),
                        dict(evidence_ref='evidence/no-such-log#L1')]:
            with self.subTest(changes=changes):
                self.inspect_reports(lambda report, _: report['points'][0].update(changes))
                self.rejected_then_retry()
        self.inspect_reports(lambda report, _: report['points'].append(report['points'][0]))
        self.rejected_then_retry()
        self.inspect_reports(lambda report, _: report.update(verdict='FAIL'))
        self.rejected_then_retry()
        self.assertEqual(self.book['audits'], [])
        self.assertEqual(self.s.state['issues'], {})
        self.edit = None
        self.passed()
        self.assertEqual(self.backend.regressions, 1)
        self.assertNotIn(DEBUG, self.backend.agent_calls)

    def test_matrix_needs_every_requirement_check_pair_and_correct_source(self):
        project = self.block/'config/project.yaml'
        config = a.read_config(project)
        config['inputs']['requirements'] = 'inputs/Block需求.md'
        a.write_config(project, config)
        (self.block/'inputs/Block需求.md').write_text('# 需求\n\nREQ-001 合成输入。\n')

        def extra_check(block, framework, state, task):
            result, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.4':
                checks = result['reports'][0]['result']['checks']
                checks.append(dict(checks[0], id='CHK-002'))
                entries['evidence/regression.json']['sha256'] = a.Store(block).put(a.canonical(result))
            return result, entries

        def matrix(task, packet, out):
            if task['id'] == '3.2':
                value = a.read_json(out/ACC)
                value['required_checks'].append('CHK-002')
                for row in value['requirements']:
                    row['checks'].append('CHK-002')
                a.write_json(out/ACC, value)
        self.edit = matrix
        self.s.eda_backend = extra_check
        self.s.run(6)
        self.inspect_reports(lambda report, _: report['points'][0].update(check_ids=['CHK-001']))
        self.rejected_then_retry()
        self.inspect_reports(lambda report, _: report['points'].pop())
        self.rejected_then_retry()
        self.inspect_reports(lambda report, _: report['points'][0].update(spec_ref='sources/BlockSPEC.md#L1'))
        self.rejected_then_retry()
        self.edit = None
        self.passed()
        audit, = self.book['audits']
        self.assertEqual({p['spec_ref'] for p in audit['points']},
                         {'sources/Block需求.md#L3', 'sources/BlockSPEC.md#L1'})

    def attach_vcs_log(self, lines):
        prefix = 'evidence/raw/3.4-a1/simulate/'
        log = prefix + 'vcs/simulate.log'
        build = prefix + 'vcs/build.log'

        def with_log(block, framework, state, task):
            result, entries = self.backend.eda(block, framework, state, task)
            if task['id'] == '3.4':
                store = a.Store(block)
                simulation = result['reports'][0]
                simulation['evidence_prefix'] = prefix
                simulation['result']['checks'][0]['evidence'] = ['vcs/build.log', 'vcs/simulate.log']
                entries['evidence/regression.json']['sha256'] = store.put(a.canonical(result))
                job = dict(tool='simulate', source_fingerprint=result['source_fingerprint'],
                           acceptance=a.read_json(a.artifact_path(self.s.run_dir, ACC)))
                for name, data in [(log, '\n'.join(lines)), (build, 'compiled dut'), (prefix+'job.json', a.canonical(job)),
                                   (prefix+'result.json', a.canonical(simulation['result']))]:
                    entries[name] = dict(name=name, task_id='3.4', attempt=1, sha256=store.put(data))
            return result, entries

        self.s.eda_backend = with_log
        return log, build

    def test_vcs_evidence_must_match_the_simulation_and_the_requirement(self):
        log, build = self.attach_vcs_log([
            'HARNESS_CHECK CHK-999 PASS', 'HARNESS_WITNESS SPEC-999 CHK-001 1',
            'HARNESS_WITNESS SPEC-001 CHK-001 0', 'HARNESS_WITNESS SPEC-001 CHK-001 5',
            'HARNESS_CHECK CHK-001 FAIL', 'HARNESS_DONE simulate', 'HARNESS_CHECK CHK-001 PASS'])
        self.rejected_then_retry()  # 有仿真日志时，仅引用汇总 JSON 无效。
        for ref in [build+'#L1', log+'#L1', log+'#L2', log+'#L3', log+'#L5', log+'#L7']:
            with self.subTest(ref=ref):
                self.inspect_reports(lambda report, _: report['points'][0].update(evidence_ref=ref))
                self.rejected_then_retry()
        self.inspect_reports(lambda report, _: report['points'][0].update(evidence_ref=log+'#L4'))
        self.passed()
        self.assertEqual(self.backend.regressions, 1)

    def test_approved_scope_binds_original_and_witness_lines(self):
        project = self.block/'config/project.yaml'
        a.write_config(project, dict(a.read_config(project), assurance=dict(requirements=True)))
        (self.block/'inputs/BlockSPEC.md').write_text('复位约定\nSPEC-001 复位清零。\n')
        data = scope.draft(self.block, a.configs(self.block))
        data.update(approved_by='unit-test', coverage_targets=acceptance_spec({'spec'})['coverage_targets'])
        a.write_config(self.block/scope.FILE, data)
        log, _ = self.attach_vcs_log(['HARNESS_WITNESS SPEC-001 CHK-001 12',
                                     'HARNESS_CHECK CHK-001 PASS', 'HARNESS_DONE simulate'])

        def edit(task, packet, out):
            if task['id'] in AUTHORS:
                with (out/(DP if task['id'] == '3.1' else VP)).open('a') as plan:
                    plan.write('\nSPEC-001 CHK-001\n')

        self.edit = edit
        self.assertEqual(self.s.run(6)['tasks']['3.4'], 'DONE')
        for spec_line, evidence_line in [(1, 1), (2, 2), (2, 1)]:
            self.inspect_reports(lambda report, _: report['points'][0].update(
                spec_ref=f'sources/BlockSPEC.md#L{spec_line}', evidence_ref=f'{log}#L{evidence_line}'))
            if (spec_line, evidence_line) == (2, 1):
                self.passed()
            else:
                self.rejected_then_retry()
        self.assertEqual(self.backend.regressions, 1)

    def test_two_findings_one_batch_and_no_closure_before_reaudit(self):
        def edit(report, inputs):
            split(report)
            if not self.book['audits']:
                fail(report, 0, 'design', 'RTL 复位后漏计首拍')
                fail(report, 1)
                report['points'][1]['stimulus_ref'] = ''
            else:
                old = a.read_json(inputs/'feedback/audit-points.json')
                self.assertEqual(len(old), 2)
                for point in old:
                    self.assertEqual(set(point), {'id', 'requirement_id', 'check_ids', 'behavior'})
        self.inspect_reports(edit)
        self.s.run(8)
        batch, = self.book['batches']
        self.assertEqual(batch['origin'], 'audit')
        self.assertEqual(self.book['audits'][0]['batch_id'], batch['batch_id'])
        self.assertEqual({x['point_id'] for x in batch['issues']}, {'POINT-001', 'POINT-002'})
        self.assertEqual(len({x['issue_id'] for x in batch['issues']}), 2)
        self.s = self.controller()
        self.s.run(5)
        self.assertEqual(self.backend.regressions, 2)
        self.assertTrue(all(not row['resolved'] for row in self.s.state['issues'].values()))
        self.assertEqual(self.backend.agent_calls.count(AUDIT), 1)
        self.passed()
        self.assertEqual([audit['verdict'] for audit in self.book['audits']], ['FAIL', 'PASS'])
        self.assertNotIn(DEBUG, self.backend.agent_calls)
        self.assertEqual(len(self.s.state['issues']), 2)
        for row in self.book['workspace']['pool']:
            self.assertEqual(row['origin'], 'audit')
            self.assertEqual(row['requirement_id'], 'SPEC-001')
            self.assertEqual(row['check_ids'], ['CHK-001'])
            self.assertEqual(row['status'], 'verified')
            ledger = self.s.state['issues'][row['issue_id']]
            self.assertTrue(ledger['resolved'])
            self.assertEqual(ledger['repairs'], 1)
        self.assertEqual(self.backend.regressions, 2)
        for key in AUTHORS:
            self.assertEqual(self.backend.agent_calls.count(key), 2)
        frozen = self.s.state['approved_snapshot']['artifacts']
        archived = 'batches/' + batch['batch_id'] + '/' + AUDIT_REPORT
        self.assertNotEqual(frozen[archived]['sha256'], frozen[AUDIT_REPORT]['sha256'])
        self.assertIn('docs/独立功能点审查报告.md', frozen)

    def test_intervening_debug_failure_does_not_close_or_reopen_audit_issue(self):
        def edit(report, _):
            if not self.book['audits']:
                fail(report)
                self.backend.fail_rounds = 2  # 下一次仿真失败，同样涉及 CHK-001。
        self.inspect_reports(edit)
        self.s.run(15)
        prior, other = self.book['workspace']['pool']
        self.assertEqual(prior['status'], 'pending_verification')
        self.assertEqual(other['status'], 'open')
        self.assertNotEqual(prior['issue_id'], other['issue_id'])
        self.assertFalse(self.s.state['issues'][prior['issue_id']]['resolved'])
        self.assertEqual(len(self.book['audits']), 1)
        self.s = self.controller()
        self.passed()
        self.assertEqual([k for k in self.backend.agent_calls if k in (AUDIT, DEBUG)], [AUDIT, DEBUG, AUDIT])
        self.assertEqual([r['status'] for r in self.book['workspace']['pool']], ['verified'] * 2)
        self.assertEqual(self.backend.regressions, 3)
        self.assertEqual(self.s.state['issues'][prior['issue_id']]['repairs'], 1)

    def test_repeated_audit_finding_keeps_identity_and_counters(self):
        def edit(report, _):
            n = len(self.book['audits'])
            if n < 2:
                fail(report, side=('design', 'verification')[n], reason='本轮检查未通过 %d' % n)
        self.inspect_reports(edit)
        self.s.run(15)
        first, second = self.book['workspace']['pool']
        self.assertEqual(first['issue_id'], second['issue_id'])
        self.assertEqual(first['status'], 'reopened')
        self.assertEqual(second['status'], 'open')
        self.assertNotEqual(first['batch_id'], second['batch_id'])
        self.passed()
        issue, = self.s.state['issues'].values()
        self.assertEqual(issue['repairs'], 2)
        self.assertTrue(issue['resolved'])

    def test_third_failing_audit_stops_without_dispatching_a_fourth_round(self):
        self.inspect_reports(lambda report, _: fail(report))
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.5')
        issue, = result['issues'].values()
        self.assertEqual(issue['repairs'], 2)
        self.assertEqual(len(self.book['audits']), 3)
        self.assertEqual(len(self.book['batches']), 2)
        self.assertIsNone(self.s.state.get('approved_snapshot'))
        self.assertEqual(result['wait']['category'], 'review_limit')
        self.assertEqual(result['wait']['review_round'], 3)
        self.assertEqual(result['wait']['review_limit'], 3)
        self.assertEqual([row['verdict'] for row in self.book['audits']], ['FAIL'] * 3)
        self.assertEqual([row['batch_id'] for row in self.book['audits'][:-1]],
                         [row['batch_id'] for row in self.book['batches']])
        self.s = self.controller()
        with self.assertRaises(a.HarnessError):
            self.s.resume('追加一轮修复', issue_id=issue['id'], extra_repairs=1)
        self.assertEqual(self.s.run(100)['wait']['category'], 'review_limit')
        self.assertEqual(self.backend.agent_calls.count(AUDIT), 3)
        self.assertEqual(self.backend.regressions, 3)

    def test_reaudit_cannot_replace_or_drop_an_existing_point(self):
        def edit(report, _):
            split(report)
            fail(report, 1)
        self.inspect_reports(edit)
        self.s.run(8)
        self.edit = None
        self.rejected_then_retry()  # 老点丢失，即使另一个点覆盖同一条款和检查也不能通过。
        for changes in [dict(id='NEW'), dict(behavior='替换为其他行为')]:
            def replace(report, _):
                split(report)
                report['points'][1].update(changes)
            self.inspect_reports(replace)
            self.rejected_then_retry()
        self.inspect_reports(lambda report, _: split(report))
        self.passed()
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(len(self.book['audits']), 2)

    def test_config_change_preserves_point_identity_but_requires_fresh_review(self):
        def first(report, _):
            split(report)
            fail(report, 1)
        self.inspect_reports(first)
        self.s.run(8)
        issue_id, = self.s.state['issues']
        audit, = self.book['audits']
        expected = [{key: p[key] for key in ('id', 'behavior', 'requirement_id', 'check_ids')}
                    for p in audit['points']]
        project = self.block/'config/project.yaml'
        a.write_config(project, dict(a.read_config(project), max_agent_calls=110))
        self.s = self.controller()
        self.s.resume('只调整调用预算，保持输入与验收范围', accept_changes=True)
        self.assertFalse(self.s.state['issues'][issue_id]['resolved'])
        self.assertEqual(self.book['audits'], [])

        def recheck(report, inputs):
            self.assertEqual(a.read_json(inputs/'feedback/audit-points.json'), expected)
            self.assertFalse((inputs/'feedback/batch.json').exists())
            self.assertFalse(self.s.state['issues'][issue_id]['resolved'])
            split(report)
        self.inspect_reports(recheck)
        self.passed()
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(self.backend.agent_calls.count(AUDIT), 2)
        issue, = self.s.state['issues'].values()
        self.assertEqual(issue['id'], issue_id)
        self.assertTrue(issue['resolved'])
        self.assertEqual(issue['history'][-1]['status'], 'verified')

    def test_stale_pass_cannot_approve_a_new_execution(self):
        self.s.run(7)
        old = copy.deepcopy(self.s.state['tasks'][AUDIT])
        self.assertEqual(old['status'], 'DONE')
        self.s.resume('重跑仿真', route='retest')
        self.s.run(2)
        self.assertNotIn(AUDIT_REPORT, self.s.state['artifacts'])
        self.assertEqual(self.s.state['tasks'][AUDIT]['status'], 'PENDING')
        # 模拟中断后混入旧尝试的完整成功记录，含形式正确的 PASS 和证据路径。
        self.s.state['tasks'][AUDIT] = old
        entry = old['output_map'][AUDIT_REPORT]
        self.s.state['artifacts'][AUDIT_REPORT] = entry
        self.s.materialize(entry)
        self.assertEqual(self.s.run(1)['status'], 'NEEDS_HUMAN')
        self.assertIsNone(self.s.state.get('approved_snapshot'))

    def test_delivery_rechecks_audit_submission_after_freeze(self):
        self.s.run(8)
        task = self.s.state['tasks'][AUDIT]
        self.assertIn(AUDIT_REPORT, self.s.state['approved_snapshot']['artifacts'])
        # 报告本身仍为 PASS，但提交记录已被改写，第四阶段须独立拦截。
        record = a.task_directory(self.block, self.s.state, task)/'submission.json'
        a.write_json(record, {})
        acceptance = self.s.run(1)['acceptance']
        self.assertEqual(acceptance['acceptance_status'], 'FAIL')
        self.assertTrue(any('invalid_spec_audit' in reason for reason in acceptance['failures']))

    def test_demo_finds_checker_gap_after_green_simulation_then_passes(self):
        self.backend = DemoBackend()
        self.s = self.controller()
        self.passed()
        self.assertEqual(self.backend.regressions, 3)
        self.assertEqual([k for k in self.backend.agent_calls if k in (AUDIT, DEBUG)], [DEBUG, AUDIT, AUDIT])
        self.assertEqual([a['verdict'] for a in self.book['audits']], ['FAIL', 'PASS'])
        self.assertEqual([len(b['issues']) for b in self.book['batches']], [2, 1])
        finding = self.book['workspace']['pool'][-1]
        self.assertEqual(finding['owners'], ['verification'])
        self.assertEqual(finding['status'], 'verified')
        self.assertEqual(finding['point_id'], 'POINT-002')
