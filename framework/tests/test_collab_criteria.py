"""独立场景的输入版本、批准条款和逐份仿真证据。"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities import artifacts as a, scope
from capabilities.verification import collab_criteria as criteria


SPEC = 'sources/BlockSPEC.md'
PREFIX = 'evidence/raw/3.4-a2/simulate-default-'
VALID = ('VCS\nHARNESS_SCENARIO SC-001 COUNT 7\nHARNESS_SCENARIO SC-002 COUNT 1\n'
         'HARNESS_CHECK COUNT PASS\nHARNESS_DONE simulate\nSimulation complete\n')


class CriteriaTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.block = Path(directory.name)
        self.store = a.Store(self.block)
        spec = self.store.put('SPEC-001 复位清零\nSPEC-002 禁用保持\n\nSPEC-003 示例\n'
                              '> SPEC-004 引用\n~~~\nSPEC-005 代码片段\n~~~\n无编号行为\n')
        self.baseline = dict(hash='base', flow='collab', inputs=dict(spec=spec))
        self.state = dict(epoch=0, flow='collab', artifacts={}, tasks={}, baseline=self.baseline)
        self.task = dict(id=criteria.TASK, attempt=1, deps=[], sources=['input:spec'])
        self.first = dict(id='SC-001', requirement_id='SPEC-001', source_ref=SPEC+'#L1',
                          stimulus='同步复位拉高一拍', expected='上升沿后 count=0', mutation=True)
        self.second = dict(id='SC-002', requirement_id='SPEC-002', source_ref=SPEC+'#L2',
                           stimulus='count=1 时禁用', expected='下一拍 count=1', mutation=False)

    def report(self, *rows):
        self.task['basis_hash'] = a.task_basis(self.state, self.task)
        return dict(task_id=criteria.TASK, attempt=1, basis_hash=self.task['basis_hash'],
                    input_review=dict(conclusion='明确', sources=[n for n in a.allowed_sources(self.state, self.task)
                                                              if n.startswith('sources/')]),
                    scenarios=list(rows or [self.first, self.second]))

    def validate(self, value):
        criteria.validate(self.block, self.state, self.task, value)

    def test_input_review_needs_all_sources_and_attachments(self):
        self.baseline['input_images'] = {'spec': {'spec-01.png': self.store.put(b'png')}}
        report = self.report()
        self.validate(report)
        for sources in ([SPEC], [SPEC, SPEC], [SPEC, 'private/image.png']):
            report['input_review']['sources'] = sources
            with self.assertRaisesRegex(a.HarnessError, '输入核对'):
                self.validate(report)

    def test_task_and_snapshot_binding(self):
        report = self.report()
        self.validate(report)
        for edit in [dict(task_id='3.2'), dict(attempt=2), dict(basis_hash='a'*64), dict(verdict='PASS')]:
            with self.subTest(edit=edit), self.assertRaises(a.HarnessError):
                self.validate(dict(report, **edit))
        self.baseline['inputs']['spec'] = self.store.put('SPEC-001 新定义\nSPEC-002 保持\n')
        with self.assertRaises(a.HarnessError):
            self.validate(report)

    def test_no_scope_uses_declared_spec_and_actual_input_sources(self):
        self.validate(self.report())
        with self.assertRaisesRegex(a.HarnessError, 'SPEC-002'):
            self.validate(self.report(self.first))
        with self.assertRaises(a.HarnessError):
            self.validate(self.report(dict(self.first, source_ref=SPEC+'#L2'), self.second))
        self.baseline['inputs']['requirements'] = self.store.put('REQ-9 溢出回卷')
        self.task['sources'].append('input:requirements')
        with self.assertRaisesRegex(a.HarnessError, '来源'):
            self.validate(self.report())
        overflow = dict(self.first, id='SC-003', requirement_id='REQ-9', source_ref='sources/Block需求.md#L1',
                        stimulus='count 为最大值时加一')
        self.validate(self.report(self.first, self.second, overflow))

    def test_approved_scope_replaces_fallback_and_honors_local_anchors(self):
        self.baseline['scope_sha'] = self.store.put(a.canonical(dict(requirements=[
            dict(id='SPEC-001', kind='required', source='spec', lines=[1, 3]),
            dict(id='SPEC-002', kind='excluded', source='spec', lines=[2]),
            dict(id='LOCAL-9', kind='required', source='spec', lines=[9])])))
        self.baseline['design_scope_sha'] = 'redacted'
        for who in ('2.criteria', '3.mutants'):
            self.assertEqual(scope.view(self.baseline, dict(id=who)),
                             {'scope/approved.json': self.baseline['scope_sha']})
        self.assertEqual(scope.view(self.baseline, dict(id='3.1')), {'scope/design.json': 'redacted'})
        local = dict(self.second, requirement_id='LOCAL-9', source_ref=SPEC+'#L9')
        self.validate(self.report(self.first, local))
        for rows in ([self.first], [self.first, self.second, local],
                     [self.first, dict(local, requirement_id='NEW-9')]):
            with self.subTest(rows=rows), self.assertRaises(a.HarnessError):
                self.validate(self.report(*rows))
        for ref in (SPEC+'#L2', SPEC+'#L3', SPEC+'#L99', SPEC+'#L0', 'sources/验证约束.md#L1',
                    'scope/approved.json#L1'):
            with self.subTest(ref=ref), self.assertRaises(a.HarnessError):
                self.validate(self.report(dict(self.first, source_ref=ref), local))

    def test_unique_executable_scenarios_and_bounded_mutation_targets(self):
        for edit in [dict(id='SC-001'), dict(id='SC-2'), dict(mutation=1), dict(expected='  '),
                     dict(stimulus='\n'), dict(stimulus=self.first['stimulus'], expected='上升沿后  count=0')]:
            with self.subTest(edit=edit), self.assertRaises(a.HarnessError):
                self.validate(self.report(self.first, dict(self.second, **edit)))
        extras = [dict(self.first, id=f'SC-{i:03}', stimulus=f'从计数 {i} 复位') for i in range(901, 906)]
        self.validate(self.report(self.first, self.second, *extras[:4]))
        with self.assertRaises(a.HarnessError):
            self.validate(self.report(self.first, self.second, *extras))
        with self.assertRaises(a.HarnessError):
            self.validate(self.report(dict(self.first, mutation=False), self.second))

    def test_yaml_pinned_scenario_cannot_be_replaced_or_diluted(self):
        fixed = dict(self.first, id='SC-901', stimulus='满值时复位与计数使能同时有效')
        self.baseline['configs'] = dict(workflow=dict(required_scenarios=[fixed]))
        self.validate(self.report(self.first, self.second, fixed))
        with self.assertRaisesRegex(a.HarnessError, 'SC-901'):
            self.validate(self.report())
        for edit in [dict(mutation=False), dict(id='SC-003'), dict(expected='最终 count=0')]:
            with self.subTest(edit=edit), self.assertRaisesRegex(a.HarnessError, 'SC-901'):
                self.validate(self.report(self.first, self.second, dict(fixed, **edit)))

    def put(self, path, data):
        raw = data if isinstance(data, str) else a.canonical(data)
        self.state['artifacts'][path] = dict(task_id='3.4', attempt=2, sha256=self.store.put(raw))

    def simulate(self, *logs, evidence=criteria.LOG):
        self.state['tasks']['3.4'] = dict(attempt=2, basis_hash='current')
        runs = []
        for seed, log in enumerate(logs, 1):
            prefix = PREFIX + str(seed) + '/'
            check = dict(id='COUNT', status='PASS', evidence=[evidence])
            result = dict(status='PASS', config='default', seed=seed, checks=[check])
            runs.append(dict(tool='simulate', result=result, evidence_prefix=prefix))
            if log is not None:
                self.put(prefix+criteria.LOG, log)
        self.put(criteria.REGRESSION, dict(task_id='3.4', basis_hash='current', status='PASS', reports=runs))

    def execute(self, *ids):
        mapping = dict(scenarios=[dict(id=key, check_id='COUNT') for key in (ids or ['SC-001', 'SC-002'])])
        return criteria.check_execution(self.block, self.state, self.report(), mapping)

    def test_every_simulation_must_execute_every_scenario(self):
        self.simulate(VALID, VALID)
        proof = self.execute()
        self.assertTrue(proof['passed'], proof)
        self.assertEqual(proof['observations'], [
            dict(path=PREFIX+seed+'/'+criteria.LOG, line=line, id=key, check_id='COUNT', count=count)
            for seed in ('1','2') for line, key, count in [(2,'SC-001',7), (3,'SC-002',1)]])
        self.simulate(VALID, VALID.replace('HARNESS_SCENARIO SC-002 COUNT 1\n', ''))
        self.assertIn('missing_scenario:SC-002:COUNT:'+PREFIX+'2/'+criteria.LOG, self.execute()['failures'])

    def test_reject_incomplete_binding_stale_or_absent_log(self):
        self.assertFalse(self.execute()['passed'])
        self.simulate()
        self.assertFalse(self.execute()['passed'])
        self.simulate(VALID, None)
        self.assertFalse(self.execute()['passed'])
        self.simulate(VALID, evidence='vcs/build.log')
        self.assertFalse(self.execute()['passed'])
        self.simulate(VALID)
        for ids in [('SC-001',), ('SC-001', 'SC-002', 'SC-001'), ('SC-001', 'SC-002', 'SC-003')]:
            with self.subTest(ids=ids):
                self.assertFalse(self.execute(*ids)['passed'])
        self.state['tasks']['3.4']['basis_hash'] = 'new'
        self.assertFalse(self.execute()['passed'])

    def test_reject_invalid_markers_and_evidence_after_completion(self):
        marker = 'HARNESS_SCENARIO SC-001 COUNT 7'
        for token in ('0', '-1', '1.5', '01', '1'*20, '7 extra'):
            with self.subTest(token=token):
                self.simulate(VALID.replace('COUNT 7', 'COUNT '+token))
                self.assertFalse(self.execute()['passed'])
        for log in (VALID.replace(marker, marker+'\n'+marker), VALID.replace('SC-001', 'SC-003'),
                    VALID.replace('SC-001 COUNT', 'SC-001 BOGUS'), VALID.replace('PASS', 'FAIL'),
                    VALID.replace('HARNESS_DONE simulate', ''), VALID.replace('HARNESS_CHECK COUNT PASS', ''),
                    VALID + marker, VALID.replace(marker, '') + marker):
            with self.subTest(log=log):
                self.simulate(log)
                proof = self.execute()
                self.assertFalse(proof['passed'], proof)
                self.assertTrue(proof['failures'])
