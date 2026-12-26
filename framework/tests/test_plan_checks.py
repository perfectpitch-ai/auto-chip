"""阶段二独立角色的输入、受控反馈、版本和全量检查契约。使用合成材料。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_harness as fixtures
from capabilities import artifacts as a
from engine.nodes import plan_checks as checks, planning as plan


class PlanChecks(unittest.TestCase):
    tearDown = fixtures.HarnessTests.tearDown

    def setUp(self):
        fixtures.HarnessTests.setUp(self)
        for name, rid in zip(a.INPUTS.values(), ['REQ-001', 'SPEC-001', 'DC-001', 'VC-001']):
            (self.block/'inputs'/name).write_text(rid + ' 原始要求')
        self.s.start()
        self.state = self.s.state
        self.judge, self.audit = checks.definitions()
        self.s.artifact(plan.DP, 'REQ-001 设计方案')
        self.s.artifact(plan.VP, 'VC-001 验证方案')
        self.matrix = fixtures.acceptance_spec()
        self.put(plan.ACC, self.matrix)
        self.request = fixtures.observation()
        self.request['features'] = [dict(id='F1', requirement_ids=['SPEC-001'], behavior='复位清零')]
        self.offer = dict(self.request, request_hash=self.put(plan.REQ, self.request))
        self.put(plan.OBS, self.offer)
        self.put(checks.APPROVALS, {k: dict(eligible=False, snapshot=None)
                                    for k in ('design', 'verification')})
        self.receipt()
        self.review = dict(action='review', scope='both', reason='首版双评', findings=[])
        self.approve = dict(action='approve', scope='none', reason='已按全文核对', findings=[],
                            checked_ids=[row['id'] for row in self.matrix['requirements']])
        self.fix = dict(side='design', requirement_id='SPEC-001', symptom='reset_error',
                        path=plan.DP, line=1, detail='内部记录，不应进作者上下文')

    def put(self, name, value):
        return self.s.artifact(name, a.canonical(value))['sha256']

    def receipt(self):
        def sha(name):
            return self.state['artifacts'][name]['sha256']
        receipt = dict(inputs=self.state['baseline']['hash'], request=sha(plan.REQ),
                       offer=sha(plan.OBS), design=sha(plan.DP), verification=sha(plan.VP),
                       acceptance=sha(plan.ACC), events=[r['id'] for r in self.offer['events']],
                       features=[r['id'] for r in self.offer['features']])
        self.put(plan.ACK, dict(action='accept', offer_hash=sha(plan.OBS), issues=[]))
        self.put(checks.ALIGNMENT, receipt)
        return receipt

    def check(self, item, value):
        a.check_contract(item['outputs'][0], value, fixtures.F, self.block, self.state)

    def test_only_judge_routes_only_auditor_approves(self):
        self.check(self.judge, self.review)
        self.check(self.audit, self.approve)
        for role, decision in [(self.judge, self.approve), (self.audit, self.review),
                               (self.judge, dict(self.review, scope='none')),
                               (self.audit, dict(self.approve, scope='both')),
                               (self.judge, dict(self.review, reason='  ')),
                               (self.judge, dict(self.review, other='unspecified')),
                               (self.judge, dict(self.review, findings=[self.fix])),
                               (self.judge, dict(self.review, action='revise'))]:
            with self.subTest(decision=decision), self.assertRaises(a.HarnessError):
                self.check(role, decision)

    def test_audit_approval_requires_all_rows_and_valid_matrix(self):
        for ids in ([], ['REQ-001'], self.approve['checked_ids'] + ['REQ-001'],
                    self.approve['checked_ids'] + ['EXTRA-001']):
            with self.subTest(ids=ids), self.assertRaises(a.HarnessError):
                self.check(self.audit, dict(self.approve, checked_ids=ids))
        self.matrix['required_checks'] = ['OTHER-001']
        self.put(plan.ACC, self.matrix)
        self.receipt()
        with self.assertRaises(a.HarnessError):
            self.check(self.audit, self.approve)

    def test_spec_requires_complete_user_options_in_either_role(self):
        spec = dict(clause='SPEC-001', scenario='写入与复位同拍', proposal='指定复位优先',
                    keep='优先级不明确', impact='设计仲裁与验证判据均依赖该决定')
        question = dict(action='input', scope='none', reason='优先级不明', findings=[], spec=spec)
        for item in (self.judge, self.audit):
            self.check(item, question)
            for bad in (dict(question, spec=dict(spec, keep='')), dict(question, scope='both'),
                        dict(question, findings=[self.fix])):
                with self.assertRaises(a.HarnessError):
                    self.check(item, bad)
        with self.assertRaises(a.HarnessError):
            self.check(self.audit, dict(self.approve, spec=spec))

    def test_revisions_only_forward_recipient_locations_and_safe_fields(self):
        peer = dict(self.fix, side='verification', path=plan.VP, requirement_id='VC-001')
        decision = dict(action='revise', scope='both', reason='私有证据',
                        findings=[self.fix, peer])
        for item in (self.judge, self.audit):
            self.check(item, decision)
            for row in decision['findings']:
                result = checks.feedback(self.s, item, decision, row['side'])
                self.assertEqual(len(result['issues']), 1)
                issue = result['issues'][0]
                self.assertEqual(issue['requirement_ids'], [row['requirement_id']])
                self.assertEqual(issue['location'], dict(path=row['path'], line=1))
                self.assertNotIn('私有证据', str(result))
                self.assertNotIn(row['detail'], str(result))
        for rows in ([self.fix], [self.fix, self.fix, peer], [dict(self.fix, line=3), peer],
                     [dict(self.fix, requirement_id='VC-001'), peer],
                     [dict(self.fix, path=plan.VP), peer], [dict(self.fix, path='../foo'), peer]):
            with self.subTest(rows=rows), self.assertRaises(a.HarnessError):
                self.check(self.audit, dict(decision, findings=rows))

    def test_receipt_stale_or_missing_event(self):
        receipt = self.receipt()
        for key in receipt:
            self.put(checks.ALIGNMENT, {**receipt, key: [] if key == 'events' else '0'*64})
            with self.subTest(key=key), self.assertRaises(a.HarnessError):
                self.check(self.judge, self.review)
        self.receipt()
        self.s.artifact(plan.VP, '版本已变')
        with self.assertRaises(a.HarnessError):
            self.check(self.audit, self.approve)

    def test_request_and_offer_require_matching_feature_and_event_ids(self):
        for field in ('features', 'events'):
            self.offer = dict(self.request, request_hash=self.state['artifacts'][plan.REQ]['sha256'])
            self.offer[field] = [dict(self.request[field][0], id='unrelated')]
            self.put(plan.OBS, self.offer)
            self.receipt()
            with self.subTest(field=field), self.assertRaises(a.HarnessError):
                self.check(self.judge, self.review)

    def test_conflicting_sample_requires_alignment_even_after_false_confirmation(self):
        self.offer['events'] = [dict(self.request['events'][0], sample='pre_edge')]
        known, issues = checks.alignment_issues(self.request, self.offer)
        self.assertEqual(known, {'F1', 'OBS-001'})
        self.assertEqual(issues, [dict(id='OBS-001', field='sample')])
        self.put(plan.OBS, self.offer)
        self.receipt()
        with self.assertRaisesRegex(a.HarnessError, 'sample'):
            self.check(self.audit, self.approve)

    def test_semantic_refinement_needs_current_confirmation(self):
        self.offer['features'] = [dict(self.request['features'][0], behavior='同步复位清零')]
        self.offer['events'] = [dict(self.request['events'][0], meaning='事务确认')]
        self.put(plan.OBS, self.offer)
        self.receipt()
        self.check(self.judge, self.review)
        self.put(plan.ACK, dict(action='accept', offer_hash='0'*64, issues=[]))
        with self.assertRaisesRegex(a.HarnessError, '未确认'):
            self.check(self.audit, self.approve)

    def test_requirement_reference_order_is_not_field_order(self):
        feature = self.request['features'][0]
        feature['requirement_ids'] = ['REQ-001', 'SPEC-001']
        self.offer['features'] = [dict(feature, requirement_ids=['SPEC-001', 'REQ-001'])]
        self.assertFalse(checks.alignment_issues(self.request, self.offer)[1])
        event = self.request['events'][0]
        self.offer['events'] = [dict(event, fields=event['fields'][::-1])]
        self.assertEqual(checks.alignment_issues(self.request, self.offer)[1],
                         [dict(id=event['id'], field='fields')])

    def test_role_packages_contract_lock_and_late_changes(self):
        for task, value in [(self.judge, self.review), (self.audit, self.approve)]:
            task['basis_hash'] = a.task_basis(self.state, task)
            base, outbox = a.prepare(self.block, fixtures.F, self.state, task)
            files = a.read_json(base/'input/task.json')['input_files']
            for key in (plan.DP, plan.VP, plan.ACC, plan.REQ, plan.OBS, checks.ALIGNMENT):
                self.assertIn(key, files)
            self.assertEqual(task is self.judge, checks.APPROVALS in files)
            self.assertNotIn(checks.OUTPUTS[checks.JUDGE], files)
            self.assertTrue((base/'input/schemas/plan-check.schema.json').is_file())
            name = task['outputs'][0]
            a.write_json(outbox/name, value)
            packet = dict(task_id=task['id'], role_id=task['role'], attempt=1,
                          basis_hash=task['basis_hash'], status='COMPLETE', notes='', review=None,
                          artifacts=[dict(name=name, path=name, kind='contract')])
            task['record'] = a.collect(self.block, fixtures.F, self.state, task, packet, outbox)
            task['outcome'] = packet['status']
            self.s.publish(task, task['record']['artifacts'])
            self.assertEqual(checks.read(self.s, task), value)
            task['attempt'] += 1
            with self.assertRaises(a.HarnessError):
                checks.read(self.s, task)


class PlanCheckFlow(unittest.TestCase):
    """运行真实调度器，只有 Agent 结果由固定样例提供。"""
    setUp = fixtures.HarnessTests.setUp
    tearDown = fixtures.HarnessTests.tearDown

    def inject(self, gate, side, *, shared=False, ask=False):
        triggered = False
        affected = {s: p for s, p in [('design', plan.DP), ('verification', plan.VP)]
                    if side in (s, 'both')}

        def agent(block, framework, state, task):
            nonlocal triggered
            packet, outbox = self.backend.agent(block, framework, state, task)
            key = task['id']
            if key == gate and not triggered:
                triggered = True
                if ask:
                    spec = dict(clause='SPEC-001', scenario='复位与写入同拍', proposal='规定复位优先',
                                keep='沿用现有复位条件', impact='影响复位写入判据')
                    result = dict(action='input', scope='none', findings=[], reason='优先级待决', spec=spec)
                else:
                    issues = [dict(side=owner, requirement_id='SPEC-001', symptom='reset_error',
                                   path=name, line=1, detail='未涵盖复位清零')
                              for owner, name in affected.items()]
                    result = dict(action='revise', scope=side, findings=issues, reason='缺失复位行为')
                a.write_json(outbox/checks.OUTPUTS[gate], result)
            elif triggered:
                for name in affected.values():
                    if name in task['outputs']:
                        with (outbox/name).open('a') as fp:
                            fp.write('SPEC-001 补回复位场景。')
                for name in (plan.REQ, plan.OBS):
                    if shared and name in task['outputs']:
                        data = a.read_json(outbox/name)
                        data['features'][0]['behavior'] = '复位时不提交事务'
                        a.write_json(outbox/name, data)
                if key == checks.JUDGE:
                    # 有意请求仅评一侧，检查调度器是否会拒绝复用过期结论。
                    a.write_json(outbox/checks.OUTPUTS[key],
                                 dict(action='review', scope=side, findings=[], reason='按本侧复评'))
            return packet, outbox
        self.s.agent_backend = agent

    def finish(self):
        result = self.s.run(100, until_stage='2')
        self.assertEqual(result['tasks'][checks.AUDIT], 'DONE', result['wait'])
        self.assertEqual(result['tasks']['3.1'], 'PENDING')
        self.assertEqual(result['tasks']['3.2'], 'PENDING')
        return self.backend.agent_calls

    def ballot_path(self, key):
        seat = self.s.state['tasks'][key]
        return a.review_directory(self.block, self.s.state, seat) / (seat['role'] + '.json')

    def verify_blocked(self, gate, seat):
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN', result['wait'])
        self.assertEqual(result['wait']['task_id'], gate)
        self.assertIn('锁票', result['wait']['reason'])
        self.assertIn(seat, result['wait']['reason'])
        self.assertNotIn('3.1', self.backend.agent_calls)
        self.assertNotIn('3.2', self.backend.agent_calls)

    def test_changed_ballot_stops_before_audit(self):
        for _ in range(20):
            result = self.s.run(1)
            if all(result['tasks'][k] == 'DONE' for k in plan.GROUPS):
                break
        self.assertEqual(result['tasks'][checks.AUDIT], 'PENDING')
        path = self.ballot_path('2.4.r1')
        a.write_json(path, dict(a.read_json(path), model_audit={'changed': True}))
        self.verify_blocked(checks.AUDIT, '2.4.r1')
        self.assertNotIn(checks.AUDIT, self.backend.agent_calls)

    def test_lost_object_during_audit_prevents_approval(self):
        def agent(block, framework, state, task):
            result = self.backend.agent(block, framework, state, task)
            if task['id'] == checks.AUDIT:
                sha = state['tasks']['2.5.r2']['submission_hash']
                (a.Store(block).base / sha[:2] / sha).unlink()
            return result
        self.s.agent_backend = agent
        self.verify_blocked(checks.AUDIT, '2.5.r2')
        self.assertNotIn('frozen', self.s.state['tasks'][checks.AUDIT])

    def test_reuse_checks_original_ballot_before_skipping_peer(self):
        self.inject(checks.AUDIT, 'design')
        backend = self.s.agent_backend
        original = None

        def agent(block, framework, state, task):
            nonlocal original
            result = backend(block, framework, state, task)
            if task['id'] == checks.AUDIT:
                original = self.ballot_path('2.5.r3')
            if task['id'] == checks.JUDGE and original:
                a.write_json(original, {'changed': True})
            return result
        self.s.agent_backend = agent
        self.verify_blocked(checks.JUDGE, '2.5.r3')
        self.assertEqual(self.s.state['tasks']['2.5.r3']['status'], 'PENDING')
        self.assertEqual(self.backend.agent_calls.count(checks.AUDIT), 1)

    def test_retried_seat_retains_own_lock_across_reuse_and_stage_three(self):
        self.inject(checks.AUDIT, 'verification')
        backend = self.s.agent_backend

        def agent(block, framework, state, task):
            if task['id'] == '2.4.r2' and task['attempt'] == 1:
                raise a.HarnessError('模拟单席通信故障')
            return backend(block, framework, state, task)
        self.s.agent_backend = agent
        self.assertEqual(self.s.run(100)['wait']['task_id'], '2.4.r2')
        self.s.resume('通信已恢复', retry=True)
        calls = self.finish()
        decision = self.s.state['tasks']['2.4']
        self.assertEqual(decision['outcome'], 'REUSED')
        votes = decision['approval']['votes']
        self.assertEqual({k: v['attempt'] for k, v in votes.items()},
                         {'2.4.r1': 1, '2.4.r2': 2, '2.4.r3': 1})
        for key in votes:
            self.assertEqual(calls.count(key), 1)
        (self.s.run_dir / 'tasks/2.4.r2-a2/submission.json').unlink()
        self.verify_blocked(checks.AUDIT, '2.4.r2')

    def test_judge_return_precedes_review_and_requires_both_on_first_review(self):
        self.inject(checks.JUDGE, 'design')
        calls = self.finish()
        self.assertEqual([d['verdict'] for d in self.s.state['decisions']
                          if d['stage']==checks.JUDGE and d['action']=='revise'], ['design'])
        self.assertEqual(calls.count('2.1'), 2)
        self.assertEqual(calls.count('2.2'), 1)
        self.assertEqual(calls.count(checks.JUDGE), 2)
        second = calls.index(checks.JUDGE, calls.index(checks.JUDGE) + 1)
        for group in ('2.4', '2.5'):
            self.assertGreater(calls.index(group + '.r1'), second)
        self.assertEqual(calls.count(checks.AUDIT), 1)

    def test_audit_both_sides_return_before_realignment(self):
        self.inject(checks.AUDIT, 'both')
        calls = self.finish()
        self.assertEqual([d['verdict'] for d in self.s.state['decisions']
                          if d['stage']==checks.AUDIT and d['action']=='revise'], ['both'])
        again = calls[calls.index(checks.AUDIT) + 1:]
        self.assertCountEqual(again[:2], ['2.1', '2.2'])
        self.assertEqual(again[2:6], ['2.3.request', '2.3.offer', '2.3.confirm', checks.JUDGE])
        self.assertEqual(again[-1], checks.AUDIT)
        for group in ('2.4', '2.5'):
            self.assertEqual(calls.count(group + '.r1'), 2)

    def test_one_sided_revision_reuses_only_unchanged_approved_peer(self):
        self.inject(checks.AUDIT, 'verification')
        calls = self.finish()
        self.assertEqual(calls.count('2.1'), 1)
        self.assertEqual(calls.count('2.2'), 2)
        for index in ('1', '2', '3'):
            self.assertEqual(calls.count('2.4.r' + index), 1)
            self.assertEqual(calls.count('2.5.r' + index), 2)
        self.assertEqual(self.s.state['tasks']['2.4']['outcome'], 'REUSED')
        self.assertEqual(calls.count(checks.AUDIT), 2)

    def test_shared_feature_change_forces_both_reviews_even_if_port_unchanged(self):
        self.inject(checks.AUDIT, 'design', shared=True)
        calls = self.finish()
        self.assertEqual(calls.count('2.1'), 2)
        self.assertEqual(calls.count('2.2'), 1)
        self.assertEqual(calls.count('2.4.r1'), 2)
        self.assertEqual(calls.count('2.5.r1'), 2)

    def wait_for_spec(self, gate):
        self.inject(gate, 'both', ask=True)
        result = self.s.run(100, until_stage='2')
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], gate)
        self.assertEqual(result['wait']['category'], 'spec')
        self.assertIn('规定复位优先', result['wait']['reason'])
        self.assertNotIn('3.1', self.backend.agent_calls)
        self.assertNotIn('3.2', self.backend.agent_calls)

    def test_maintain_spec_while_revising_both(self):
        self.wait_for_spec(checks.JUDGE)
        self.assertNotIn('2.4.r1', self.backend.agent_calls)
        self.s.resume('维持原要求', route='replan-both')
        calls = self.finish()
        self.assertEqual(calls.count('1'), 1)
        self.assertEqual(calls.count('2.1'), 2)
        self.assertEqual(calls.count('2.2'), 2)

    def test_amended_spec_rechecks_baseline_approval_and_both_reviews(self):
        self.wait_for_spec(checks.AUDIT)
        with (self.block/'inputs/BlockSPEC.md').open('a') as fp:
            fp.write('SPEC-001 复位优先。')
        with self.assertRaises(a.HarnessError):
            self.s.resume('明确复位优先级')
        self.s.resume('明确复位优先级', accept_changes=True)
        calls = self.finish()
        for key in ('1', '2.1', '2.2', '2.4.r1', '2.5.r1', checks.AUDIT):
            self.assertEqual(calls.count(key), 2)
