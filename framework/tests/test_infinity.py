"""Infinity integration, safe dynamic grants, measured gates and retry history."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, Controller, acceptance_spec
from infinity_demo import Backend, configure, proposal
from capabilities import artifacts as a
from capabilities import infinity as policy
from capabilities.eda import execution_matrix, eda_runner
from engine.authorization import check_workspace
import harness


class Infinity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'block'
        self.backend = Backend()
        configure(self.ctl())

    def ctl(self):
        return Controller(self.block, F, self.backend.agent, self.backend.eda)

    def test_named_workflow_real_checkpoints_and_parallel_advice(self):
        self.assertIn('infinity', harness.workflows()['run'])
        self.assertFalse(harness.workflows('infinity')['phases'])
        self.assertIn('consult', harness.workflows('infinity')['actions'])
        self.assertIn('revise', harness.workflows('infinity')['actions'])
        self.assertEqual(self.ctl().selected_flow(), 'infinity')
        self.backend.plans = [proposal('consult', ('risk', 'test_strategy'), title='首拍与异常路径'),
                              proposal('criteria'), proposal('verification'), proposal('rtl')]
        ctl = self.ctl()
        state = ctl.run(2)
        self.assertEqual(state['phases'][-1]['name'], '首拍与异常路径')
        self.assertEqual(state['tasks']['2.criteria'], 'PENDING')
        ids = [k for k in state['tasks'] if k.endswith(('.w1', '.w2'))]
        self.assertEqual(len(ids), 2)
        before = ctl.state['counters']['agent_calls']
        a.write_json(self.block/'state/pause-request.json', {})
        self.assertEqual(self.ctl().run(100)['status'], 'PAUSED')
        self.ctl().resume()
        self.assertEqual(self.ctl().run(2)['counters']['agent_calls'], before + 2)
        ctl = self.ctl()
        result = ctl.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(result['acceptance']['workflow_id'], 'infinity')
        package = self.block/'delivery'/result['run_id']
        self.assertIn('Infinity 已结束，验收结果为 PASS', (package/'Block验收报告.md').read_text())
        stages = result['infinity']['stages']
        self.assertEqual([s['action'] for s in stages[:5]], ['input', 'consult', 'criteria', 'verification', 'rtl'])
        self.assertEqual([s['action'] for s in stages[-3:]], ['challenge', 'audit', 'release'])
        self.assertTrue(all(s['status'] == 'DONE' for s in stages))
        self.assertEqual(len(self.backend.requests), len(stages) - 1)
        self.assertIn('infinity/e0.s002/note2.json', self.backend.inputs['3.1-a1'])
        self.assertNotIn('infinity/e0.s002/note2.json', self.backend.inputs['3.plan.gpt-a1'])
        self.assertEqual(result['counters']['agent_calls'], len(self.backend.agent_calls))
        self.assertEqual([r['stage'] for r in ctl.state['collab']['reviews']], ['plan', 'exit'])
        self.assertEqual(self.ctl().summary()['phases'], result['phases'])
        self.assertEqual(ctl.state['baseline']['workflow_id'], 'infinity')
        self.assertEqual(ctl.state['flow'], 'collab')
        with self.assertRaisesRegex(a.HarnessError, '固定'):
            self.ctl().run(flow='collab')

    def test_author_retry_keeps_this_stage_plan_and_expert_advice(self):
        self.backend.plans = [proposal('consult', ['risk']), proposal('criteria'), proposal('coauthor')]
        submit = self.backend.agent

        def blocked_once(block, framework, state, task):
            packet, out = submit(block, framework, state, task)
            if task['id'] == '3.1' and task['attempt'] == 1:
                packet.update(status='BLOCKED', artifacts=[], notes='请确认本侧输入')
            return packet, out

        self.backend.agent = blocked_once
        result = self.ctl().run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN', result['wait'])
        self.ctl().resume('按原文重交本侧内容', retry=True)
        result = self.ctl().run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        seen = self.backend.inputs['3.1-a2']
        self.assertIn('infinity/e0.s002/note1.json', seen)
        self.assertIn('infinity/e0.s004/plan.json', seen)
        self.assertNotIn('infinity/e0.s003/plan.json', seen)

    def test_private_inspectors_revise_and_author_side_only(self):
        self.backend.plans = [proposal('criteria'), proposal('coauthor'),
                              proposal('consult', ['rtl_review', 'tb_review']), proposal('revise')]
        ctl = self.ctl()
        result = ctl.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        seen = self.backend.inputs
        self.assertIn('engineering/design/dut.sv', seen['2.inf.e0.s004.w1-a1'])
        self.assertNotIn('engineering/verification/dut.sv', seen['2.inf.e0.s004.w1-a1'])
        self.assertNotIn('engineering/design/dut.sv', seen['2.inf.e0.s004.w2-a1'])
        for side, allow, forbid in (('3.1', 1, 2), ('3.2', 2, 1)):
            files = seen[side + '-a2']
            self.assertIn('infinity/e0.s005/plan.json', files)
            self.assertIn('infinity/e0.s004/note%d.json' % allow, files)
            self.assertNotIn('infinity/e0.s004/note%d.json' % forbid, files)
        request = self.backend.requests[3]
        self.assertNotIn('分别核对两种输入', a.canonical(request))
        self.assertIn('medium', a.canonical(request))
        for k in ('3.1', '3.2'):
            self.assertEqual([m['attempt'] for s in result['infinity']['stages'] for m in s['members']
                              if m['task'] == k], [1, 2])

    def test_fail_closed_and_retry_uses_new_attempt(self):
        self.backend.plans = [proposal('release'), proposal('criteria', command='unsafe'),
                              proposal('consult', ['rtl_review']), proposal('criteria')]
        for i in range(3):
            result = self.ctl().run(10)
            self.assertEqual(result['status'], 'NEEDS_HUMAN')
            self.assertEqual(result['wait']['category'], 'infinity')
            self.assertEqual(result['tasks']['3.1'], 'PENDING')
            self.assertEqual(result['tasks']['4'], 'PENDING')
            self.assertIsNone(self.ctl().state['approved_snapshot'])
            with self.assertRaisesRegex(a.HarnessError, 'retry'):
                self.ctl().resume('replay')
            self.ctl().resume('请遵守已授权阶段', retry=True)
        result = self.ctl().run(2)
        self.assertEqual(result['tasks']['2.criteria'], 'DONE', result['wait'])
        stage = result['infinity']['stages'][-1]
        self.assertEqual([m['status'] for m in stage['members']], ['BLOCKED'] * 3 + ['DONE', 'DONE'])
        self.assertIn('infinity/clarifications/2.inf.e0.s002.plan-a4.json', self.backend.inputs['2.inf.e0.s002.plan-a4'])

    def test_no_role_or_output_escalation(self):
        self.backend.plans = [proposal('consult', ['architecture'])]
        ctl = self.ctl()
        ctl.run(2)
        item = ctl.state['tasks']['2.inf.e0.s002.w1']
        ctl.begin(item)
        check_workspace(ctl.block, ctl.state, item, framework=F)
        for key, bad in [('sources', item['sources'] + ['engineering:*']), ('outputs', ['contracts/acceptance.json']),
                         ('role_type', 'collab_design')]:
            with self.assertRaises(a.HarnessError):
                check_workspace(ctl.block, ctl.state, dict(item, **{key:bad}), framework=F)
        bad = deepcopy(ctl.state)
        bad['tasks'][item['id']]['sources'].append('?input:verification_constraints')
        with self.assertRaisesRegex(a.HarnessError, '授权'):
            check_workspace(ctl.block, bad, bad['tasks'][item['id']], framework=F)

    def test_full_coverage_is_required_even_with_lower_approved_threshold(self):
        self.backend.functional = [99, 100]
        ctl = self.ctl()
        result = ctl.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        stages = result['infinity']['stages']
        runs = [s for s in stages if s['action'] == 'verify']
        self.assertEqual([(r['status'], r['evidence']['functional']) for r in runs], [('FAILED',99), ('DONE',100)])
        self.assertIn('RETURNED', [s['status'] for s in stages])
        self.assertEqual(ctl.state['tasks']['3.1']['attempt'], 1)
        self.assertEqual(ctl.state['tasks']['3.2']['attempt'], 2)
        self.assertEqual([r['threshold'] for r in result['acceptance']['coverage_results']], [100,100])
        self.assertEqual([r['declared_threshold'] for r in result['acceptance']['coverage_results']], [90,95])
        evidence = ctl.state['artifacts']
        name = next(k for k in evidence if k.endswith('/check_lint/lint.log'))
        evidence.pop(name)
        self.assertFalse(eda_runner.acceptance_gate(ctl.block,ctl.state)['passed'])

    def test_code_and_functional_minimum_across_seeds_and_missing_measure(self):
        spec = acceptance_spec(['spec'])
        spec['regression_matrix'] = [dict(config='default', seeds=[1,2])]
        indexed = {}
        for seed in (1,2):
            points = [dict(t, value=(98 if seed == 2 and t['kind']=='code' else 100))
                      for t in spec['coverage_targets'] if not (seed == 2 and t['kind'] == 'functional')]
            indexed['simulate', ('default',seed)] = dict(status='PASS',checks=[dict(id='CHK-001',status='PASS')])
            indexed['coverage', ('default',seed)] = dict(status='PASS',coverage=points)
        gate = dict(measures={}, failures=[], matrix_results=[], coverage_results=[], execution_errors=[])
        execution_matrix.evaluate(gate, spec, dict(workflow_id='infinity'), indexed)
        self.assertEqual([r['passed'] for r in gate['coverage_results']], [True, True, False, False])
        self.assertEqual(gate['coverage_results'][-1]['actual'], None)
        self.assertIn('COV-FUNC', gate['failures'])
        self.assertIn('COV-CODE', gate['failures'])

    def test_vcs_receipts_and_matrix_mandate(self):
        ctl = self.ctl()
        ctl.start()
        spec = acceptance_spec(['spec'])
        with self.assertRaisesRegex(a.HarnessError, 'check_lint'):
            policy.check_matrix(ctl.state,spec)
        tools = ctl.state['baseline']['configs']['tools']['tools']
        slot = tools['build']
        slot['command'] = list(policy.VCS)
        tools['check_lint']['enabled'] = False
        policy.check_matrix(ctl.state,spec)
        proof = {'vcs/build.log': b'fixture', 'vcs/commands.json': b'[{"exit_code":0,"argv":["vcs"],"log":"build.log"}]',
                 'vcs/urgReport/dashboard.txt': b'Total Coverage Summary\nLINE GROUP\n100 99'}
        result = dict(checks=[dict(id='VCS-BUILD', status='PASS', evidence=['vcs/commands.json','vcs/build.log'])],
                      coverage=[], selftests=[])
        policy.attest('build',slot,result,slot,proof.__getitem__)
        proof['vcs/commands.json'] = b'[{"exit_code":0,"argv":["other"],"log":"build.log"}]'
        with self.assertRaisesRegex(a.HarnessError, '编译命令'):
            policy.attest('build',slot,result,slot,proof.__getitem__)
        proof['vcs/commands.json'] = b'[{"exit_code":1}]'
        with self.assertRaisesRegex(a.HarnessError, '退出码'):
            policy.attest('build',slot,result,slot,proof.__getitem__)
        result.update(checks=[], coverage=[dict(kind='functional', value=100, evidence=['vcs/urgReport/dashboard.txt'])])
        with self.assertRaisesRegex(a.HarnessError, 'URG'):
            policy.attest('coverage',slot,result,slot,proof.__getitem__)

    def test_rebase_drops_live_grants_and_keeps_route(self):
        self.backend.plans = [proposal('consult', ['interface'])]
        self.ctl().run(2)
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 变更输入说明。\n')
        self.assertEqual(self.ctl().run(1)['wait']['category'], 'changed')
        self.ctl().resume('确认变更', accept_changes=True)
        ctl = self.ctl()
        self.assertFalse(any(k.startswith('2.inf.') for k in ctl.state['tasks']))
        self.assertFalse(any(k.startswith('infinity/') for k in ctl.state['artifacts']))
        old = ctl.state['infinity']['stages'][1]
        self.assertEqual(old['status'], 'CANCELLED')
        result = ctl.run(3)
        self.assertEqual(result['tasks']['2.criteria'], 'DONE', result['wait'])
        self.assertNotIn('e0.', a.canonical(self.backend.requests[-1]))
        self.assertEqual(result['phases'][0]['id'], 'e1.s003')

    def test_no_unbounded_autonomy_or_disabled_review(self):
        path = self.block/'config/workflow.yaml'
        cfg = a.read_config(path)
        a.write_config(path, dict(cfg,paired_reviews=False))
        with self.assertRaisesRegex(a.HarnessError, '评审'):
            self.ctl().start()
        a.write_config(path, cfg)
        path = self.block/'config/project.yaml'
        a.write_config(path, dict(a.read_config(path), max_agent_calls=1))
        self.backend.plans = [proposal('consult',['risk','architecture'])]
        result = self.ctl().run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('预算', result['wait']['reason'])
        self.assertEqual(len(result['wait']['failed_tasks']), 2)
        self.assertEqual(result['counters']['agent_calls'], 1)
        self.assertEqual(result['tasks']['2.criteria'], 'PENDING')

    def test_gate_retry_stays_in_order_and_does_not_rerun_authors(self):
        agent = self.backend.agent

        def bad_review(block, framework, state, item):
            packet, out = agent(block, framework, state, item)
            if item['id'] == '3.plan.gpt' and item['attempt'] == 1:
                a.write_json(out/item['outputs'][0], dict(verdict='PASS'))
            return packet, out

        self.backend.agent = bad_review
        held = self.ctl().run(100)
        self.assertEqual(held['status'], 'NEEDS_HUMAN')
        self.assertEqual(held['wait']['task_id'], '3.plan.gpt')
        self.assertEqual(self.backend.regressions, 0)
        self.ctl().resume('重交独立评审报告', retry=True)
        final = self.ctl().run(100)
        self.assertEqual(final['status'], 'COMPLETE', final['wait'])
        review, = [s for s in final['infinity']['stages'] if s['action'] == 'submit']
        self.assertEqual([(m['task'], m['status']) for m in review['members'][1:]], [
            ('3.sync', 'DONE'), ('3.plan.gpt', 'BLOCKED'), ('3.plan.gpt', 'DONE'), ('3.plan', 'DONE')])
        self.assertEqual(self.backend.agent_calls.count('3.2'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 2)

    def test_peer_survives_failed_expert_and_untrusted_report_does_not_publish(self):
        self.backend.plans = [proposal('consult', ['risk','analysis'])]
        expert = self.backend.expert

        def untrusted(task, inputs):
            report = expert(task, inputs)
            if task['id'].endswith('w2') and task['attempt'] == 1:
                report['findings'][0]['source'] = 'engineering/verification/secret.sv'
            return report

        self.backend.expert = untrusted
        ctl = self.ctl()
        held = ctl.run(6)
        self.assertEqual(held['wait']['failed_tasks'], ['2.inf.e0.s002.w2'])
        self.assertNotIn('infinity/e0.s002/note2.json', ctl.state['artifacts'])
        self.ctl().resume('只引用授权文件', retry=True)
        result = self.ctl().run(1)
        self.assertEqual(result['infinity']['stages'][1]['status'], 'DONE')
        self.assertEqual([item['attempt'] for item in result['infinity']['stages'][1]['members']], [1,1,1,2])
        self.assertEqual(self.backend.agent_calls.count('2.inf.e0.s002.w1'), 1)
        self.assertEqual(self.backend.agent_calls.count('2.inf.e0.s002.w2'), 2)

    def test_grants_rechecked_against_locked_plan(self):
        self.backend.plans = [proposal('consult', ['risk'])]
        ctl = self.ctl()
        ctl.run(2)
        item = ctl.state['tasks']['2.inf.e0.s002.w1']
        ctl.begin(item)
        ctl.state['infinity']['stages'][-1]['experts'][0]['role'] = 'tb_review'
        with self.assertRaisesRegex(a.HarnessError, '已锁定提案'):
            check_workspace(ctl.block, ctl.state, item, framework=F)

    def test_partial_approval_and_frozen_delivery_recheck(self):
        self.backend.plans = [proposal(k) for k in ('criteria','rtl','verification','sync','plan_review','build','regression')]
        ctl = self.ctl()
        while ctl.state is None or not ctl.state['approved_snapshot']:
            out = ctl.run(1)
            self.assertEqual(out['status'], 'READY', out['wait'])
            self.assertLess(out['counters']['steps'], 50)
        seen = [s['action'] for s in out['infinity']['stages']]
        self.assertEqual(seen[1:8], ['criteria','rtl','verification','sync','plan_review','build','regression'])
        self.assertEqual(seen[-1], 'release')
        count = len(self.backend.requests)
        proof = next(e for k,e in ctl.state['artifacts'].items() if k.endswith('/check_lint/lint.log'))
        a.Store(self.block)._object(proof['sha256']).unlink()
        result = self.ctl().run(1)
        self.assertEqual(result['status'], 'COMPLETE')
        self.assertEqual(len(self.backend.requests), count)
        self.assertEqual(result['acceptance']['acceptance_status'], 'FAIL')
        self.assertEqual(result['infinity']['stages'][-1]['status'], 'FAILED')
        delivery = self.block/'delivery'/ctl.state['run_id']
        route = a.read_json(delivery/'infinity-route.json')
        self.assertEqual(route['stages'][-1]['evidence']['acceptance'], 'FAIL')
        self.assertEqual(route['approved_snapshot'], result['acceptance']['approved_snapshot'])
        self.assertEqual(a.read_json(delivery/'manifest.json')['files']['infinity-route.json'],
                         a.digest_file(delivery/'infinity-route.json'))

    def test_mutant_replacement_and_approval_are_independent(self):
        eda = self.backend.eda

        def invalid_mutant(block, framework, state, item):
            result, entries = eda(block, framework, state, item)
            if item['id'] == '3.mutation' and item['attempt'] == 1:
                result['results'][0].update(status='INVALID', detected_by=[])
            return result, entries

        self.backend.eda = invalid_mutant
        result = self.ctl().run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        stages = result['infinity']['stages']
        challenges = [s for s in stages if s['action'] == 'challenge']
        self.assertEqual([s['status'] for s in challenges], ['RETURNED','DONE'])
        self.assertEqual([s['evidence']['killed'] for s in challenges], [0,1])
        self.assertEqual(self.backend.agent_calls.count('3.5.audit'), 1)
        self.assertEqual(self.backend.regressions, 1)

    def test_base_runtime_dynamic_agent_receipts_after_restart(self):
        from unittest.mock import patch
        from test_runtime_flows import PROFILES
        from engine import driver
        self.backend.plans = [proposal('consult', ['risk','analysis'])]
        original = self.backend.agent
        received = []

        def via_base(block, framework, state, item):
            rt = driver.current(block, state)
            receipt = rt.execute(item, 'agent', 'agent', {'input_sha256': a.digest(item['basis_hash'])})
            received.append(receipt['key']['task_id'])
            return original(block, framework, state, item)

        self.backend.agent = via_base
        with patch.object(driver, '_profiles', return_value=PROFILES):
            with driver.scope(self.block):
                first = self.ctl()
                first.run(2)
                self.assertEqual(first.state['tasks']['2.inf.e0.s002.w1']['status'], 'PENDING')
            with driver.scope(self.block):
                second = self.ctl()
                self.assertEqual(second.state, first.state)
                result = second.run(2)
                self.assertIsNone(result['wait'])
                self.assertEqual(set(received), {'2.inf.e0.s002.plan', '2.inf.e0.s002.w1', '2.inf.e0.s002.w2'})
                self.assertEqual(driver.current(self.block, second.state).client.load()['active'], [])
                self.assertEqual(result['infinity']['stages'][-1]['status'], 'DONE')


    def test_seed_extension_between_rounds_replans_only_the_regression(self):
        from unittest.mock import patch
        from capabilities.eda.seed_extension import schedule
        self.backend.plans = [proposal(k) for k in ('criteria','coauthor','submit','verify','regression')]
        ctl = self.ctl()
        prefix = ctl.run(13)
        self.assertEqual(prefix['tasks']['3.4'], 'DONE')
        self.assertEqual(prefix['infinity']['stages'][-1]['status'], 'DONE')
        spec = acceptance_spec(['spec'])
        spec['regression_matrix'] = [dict(config='default', seeds=[1])]
        ctl.artifact('contracts/acceptance.json', a.canonical(spec))
        # Isolate dispatch here. Raw evidence binding is exercised in the adapter tests.
        with patch.object(eda_runner,'acceptance_gate',return_value={'passed':True}):
            schedule(ctl,'default',[2,3])
        result = self.ctl().run(1)
        self.assertEqual(result['infinity']['stages'][-1]['action'], 'regression')
        self.assertEqual(result['tasks']['3.3'], 'DONE')
        self.assertEqual(result['tasks']['3.4'], 'PENDING')
        self.assertEqual(self.backend.requests[-1]['extra_seeds_pending'], 2)
        self.assertNotIn('audit', self.backend.requests[-1]['actions'])
        with self.assertRaises(a.HarnessError):
            schedule(ctl,'default',[4])

    def test_doctor_and_planner_state_mandatory_tools(self):
        self.assertIn('VCS', ' '.join(harness.doctor(self.block)['problems']))
        self.ctl().run(2)
        gates = self.backend.requests[0]['gates']
        self.assertEqual(gates['coverage']['code'], 100)
        self.assertEqual(gates['coverage']['functional'], 100)
        self.assertTrue(gates['check_lint'])
        self.assertFalse(gates['vcs_build'])
        self.assertEqual(gates['unresolved_issues'], 0)
        self.assertEqual(set(self.backend.requests[0]['actions']), {'consult', 'criteria'})
