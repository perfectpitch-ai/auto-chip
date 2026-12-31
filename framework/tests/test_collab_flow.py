"""合成闭环测试，使用真实调度器、任务收件和交付校验。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
from engine.scheduler import Workflow
from capabilities import artifacts as a
from engine.controller import Controller, definitions
from engine.nodes.collaboration import AUTHORS, SYNC, DEBUG, AUDIT, AUDIT_REPORT, BATCH, ACC, DP, VP


class CollabFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve()/'block'
        self.backend = SyntheticBackend()
        self.edit = None
        self.s = self.controller()
        self.s.initialize('example', flow='collab')
        workflow = self.block/'config/workflow.yaml'
        a.write_config(workflow, dict(a.read_config(workflow), paired_reviews=False))
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        cfg = self.block/'config/project.yaml'
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=100, max_storage_bytes=100_000_000))

    def controller(self):
        return Controller(self.block, F, self.agent, self.backend.eda)

    def agent(self, block, framework, state, task):
        packet, outbox = self.backend.agent(block, framework, state, task)
        if self.edit:
            self.edit(task, packet, outbox)
        return packet, outbox

    def passed(self):
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS', result['acceptance'])
        self.assertEqual(result['tasks']['4'], 'DONE')

    def test_custom_sequence_is_checked_pinned_and_resumable(self):
        workflow = self.block/'config/workflow.yaml'
        config = a.read_config(workflow)
        steps = Workflow('collab').sequence
        steps.remove('criteria')
        body = steps[1]['loop']
        body.remove('mutants')
        body.remove('mutation')
        body.remove('plan_pair')
        body.remove('exit_pair')
        steps[1]['loop'][0] = 'authors'
        a.write_config(workflow, dict(config, sequence=steps))
        self.s.run(1)
        self.assertEqual(len(self.s.next_batch(10)), 1)
        self.assertEqual(a.read_json(self.s.run_dir/'config.snapshot.json')['workflow']['sequence'], steps)
        a.write_config(workflow, config)
        self.assertEqual(self.controller().run(1)['wait']['category'], 'changed')
        a.write_config(workflow, dict(config, sequence=steps))
        self.s = self.controller()
        self.s.resume('恢复原流程')
        self.assertEqual(len(self.s.next_batch(10)), 1)
        self.passed()

    def test_default_direct_pass_and_fourth_stage(self):
        self.assertEqual(self.s.selected_flow(), 'collab')
        self.assertEqual(set(definitions('collab')), {'1', '3.1', '3.2', SYNC, '3.3', '3.4', DEBUG, AUDIT, '3.5', '4',
                                                  '2.criteria', '3.mutants', '3.mutation',
                                                  '3.plan', '3.plan.gpt',
                                                  '3.exit', '3.exit.gpt'})
        self.assertIn('2.3.confirm', definitions('classic'))
        self.assertIn('2.6', definitions('classic'))
        result = self.s.run(100, until_stage='2')
        self.assertEqual(result['tasks'][SYNC], 'DONE')
        self.assertEqual(self.backend.regressions, 0)
        self.s = self.controller()
        self.passed()
        self.assertCountEqual(self.backend.agent_calls, ['1', '3.1', '3.2', AUDIT])
        self.assertEqual(self.s.state['tasks'][DEBUG]['status'], 'SKIPPED')
        self.assertEqual(self.s.state['collab']['audits'][0]['verdict'], 'PASS')
        frozen = self.s.state['approved_snapshot']['artifacts']
        self.assertIn(AUDIT_REPORT, frozen)
        self.assertIn('docs/协作与根因分析报告.md', frozen)
        self.assertIn('replay/tool_driver.py', frozen)
        self.assertEqual(a.read_json(self.block/'delivery'/self.s.state['run_id']/'manifest.json')['flow'], 'collab')

    def test_discussion_without_code_preserves_peer_draft_and_allows_edits(self):
        def edit(t, packet, out):
            if t['id'] not in AUTHORS:
                return
            name = 'contracts/' + AUTHORS[t['id']] + '-sync.json'
            if t['attempt'] == 1:
                packet['notes'] = '本侧私有说明'
                if t['id'] == '3.1':
                    a.write_json(out/name, dict(message='确认是否在上升沿采样', ready=False, actions=[]))
                    packet['artifacts'] = [x for x in packet['artifacts'] if x['name'] == name]
                return
            thread = (out.parent/'input/feedback/thread.json').read_text()
            self.assertIn('上升沿', thread)
            self.assertNotIn('私有说明', thread)
            if t['id'] == '3.2':
                self.assertTrue((out.parent/'work'/VP).exists())
                self.assertTrue((out.parent/'work'/ACC).exists())
                self.assertFalse((out.parent/'input'/DP).exists())
                with (out/VP).open('a') as f:
                    f.write('按已确认的上升沿采样。')
        self.edit = edit
        self.s.run(4)
        self.assertEqual(self.s.state['collab']['round'], 2)
        self.assertNotIn(DP, self.s.state['artifacts'])
        self.assertEqual(self.backend.regressions, 0)
        self.s = self.controller()
        self.passed()
        self.assertIn('上升沿', a.artifact_path(self.s.run_dir, VP).read_text())
        self.assertEqual(self.backend.regressions, 1)
        self.assertEqual(self.s.state['collab']['batches'], [])

    def test_multi_cause_broadcast_discuss_then_one_retest(self):
        self.backend.fail_rounds = 1
        self.backend.coverage_steps = [30, 100]
        received = {}
        def edit(t, packet, out):
            inputs = out.parent/'input'
            if t['id'] == DEBUG:
                self.assertFalse((out.parent/'work/engineering').exists())
                for side in AUTHORS.values():
                    self.assertTrue((inputs/'engineering'/side/'dut.sv').is_file())
                batch = a.read_json(out/BATCH)
                batch['issues'].append(dict(root_cause='边界激励不足，覆盖未达标', check_ids=['COV-CODE'],
                                            evidence_refs=['evidence/regression.json'], suggested_side='verification'))
                a.write_json(out/BATCH, batch)
            elif t['id'] in AUTHORS and t['attempt'] > 1:
                side = AUTHORS[t['id']]
                self.assertEqual(t['role'], side + '-e0')
                self.assertEqual([x.name for x in (inputs/'engineering').iterdir()], [side])
                self.assertIn('CHK-001', a.read_json(inputs/'feedback/gate.json')['failures'])
                received[(side, t['attempt'])] = [(inputs/path).read_bytes() for path in
                                                  ['feedback/batch.json', 'evidence/regression.json']]
                name = out/'contracts'/(side + '-sync.json')
                reply = a.read_json(name)
                if side == 'design' and t['attempt'] == 2:
                    reply['ready'] = False
                    reply['actions'][0]['action'] = 'discuss'
                    reply['message'] = '请补充边界复测'
                if t['attempt'] == 3:
                    self.assertIn('边界复测', (inputs/'feedback/thread.json').read_text())
                    for row in reply['actions']:
                        row.update(action='fix', reason='两项都需本侧调整')
                a.write_json(name, reply)
        self.edit = edit
        self.passed()
        self.assertEqual(len(received), 4)
        self.assertEqual(len({tuple(x) for x in received.values()}), 1)
        self.assertEqual(self.backend.agent_calls.count(DEBUG), 1)
        self.assertEqual(self.backend.agent_calls.count(AUDIT), 1)
        self.assertEqual(self.backend.regressions, 2)
        state = self.s.state
        self.assertEqual(len(state['issues']), 2)
        for value in state['issues'].values():
            self.assertEqual(value['repairs'], 1)
            self.assertTrue(value['resolved'])
        batch, = state['collab']['batches']
        self.assertEqual(len(batch['issues']), 2)
        self.assertIn('batches/'+batch['batch_id']+'/evidence/regression.json', state['approved_snapshot']['artifacts'])

    def test_deferred_failure_rechecked_in_next_batch(self):
        self.backend.fail_rounds = 1
        self.backend.coverage_steps = [30, 35, 100]
        def edit(t, packet, out):
            if t['id'] == DEBUG and self.backend.regressions == 2:
                value = a.read_json(out/BATCH)
                value['issues'][0].update(check_ids=['COV-CODE'], root_cause='遗漏边界组合', suggested_side='verification')
                a.write_json(out/BATCH, value)
        self.edit = edit
        self.passed()
        first, second = self.s.state['collab']['batches']
        self.assertNotEqual(first['batch_id'], second['batch_id'])
        self.assertEqual(first['deferred'], ['COV-CODE'])
        self.assertEqual(second['deferred'], [])
        self.assertEqual(self.backend.regressions, 3)

    def test_invalid_debug_submission_then_technical_retry(self):
        self.backend.fail_rounds = 1
        def edit(t, packet, out):
            if t['id'] == DEBUG:
                batch = a.read_json(out/BATCH)
                batch['issues'][0]['evidence_refs'] = ['evidence/missing.json']
                a.write_json(out/BATCH, batch)
        self.edit = edit
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], DEBUG)
        self.assertEqual(result['issues'], {})
        self.edit = None
        self.s = self.controller()
        self.s.resume('修正证据路径', retry=True)
        self.passed()
        self.assertEqual(self.backend.regressions, 2)
        self.assertEqual(self.backend.agent_calls.count(DEBUG), 2)

    def test_no_change_and_missing_responses_rejected_without_duplicate_charge(self):
        self.backend.fail_rounds = 1
        def edit(t, packet, out):
            if t['id'] == '3.2' and t['attempt'] == 2:
                (out/'engineering/verification/dut.sv').write_text('changed')
            if t['id'] == '3.2' and t['attempt'] == 3:
                name = out/'contracts/verification-sync.json'
                a.write_json(name, dict(a.read_json(name), actions=[]))
        self.edit = edit
        for error in ['no_change', '逐项']:
            result = self.s.run(100)
            self.assertIn(error, result['wait']['reason'])
            self.assertEqual(self.backend.regressions, 1)
            self.s.resume('重新提交本侧决定', retry=True)
        self.passed()
        self.assertEqual(self.backend.agent_calls.count('3.1'), 2)
        self.assertEqual(next(iter(self.s.state['issues'].values()))['repairs'], 1)

    def test_repair_cannot_lower_acceptance(self):
        self.backend.fail_rounds = 1
        def edit(t, packet, out):
            if t['id'] == '3.2' and t['attempt'] > 1:
                matrix = a.read_json(out/ACC)
                matrix['coverage_targets'][0]['threshold'] = 50
                a.write_json(out/ACC, matrix)
        self.edit = edit
        self.assertIn('验收矩阵', self.s.run(100)['wait']['reason'])
        self.assertEqual(self.backend.regressions, 1)

    def test_discussion_limit_and_explicit_resume(self):
        path = self.block/'config/workflow.yaml'
        a.write_config(path, dict(a.read_config(path), max_sync_rounds=1))
        def edit(t, packet, out):
            if t['id'] == '3.2' and t['attempt'] == 1:
                a.write_json(out/'contracts/verification-sync.json', dict(ready=False, actions=[], message='需核对时序'))
        self.edit = edit
        self.assertEqual(self.s.run(100)['wait']['task_id'], SYNC)
        with self.assertRaisesRegex(a.HarnessError, 'Ready'):
            self.s.resume('不能跳过', route='retest')
        self.s.resume('保持现有时序', route='replan-both')
        self.passed()
        self.assertEqual([r['round'] for r in self.s.state['collab']['review_rounds']], [2])
        self.assertEqual(self.backend.regressions, 1)

    def test_spec_dispute_pauses_before_build(self):
        def edit(t, packet, out):
            if t['id'] == '3.1' and t['attempt'] == 1:
                packet.update(status='BLOCKED', notes='SPEC 缺少复位定义')
        self.edit = edit
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'spec')
        self.assertNotIn(DP, self.s.state['artifacts'])
        self.assertEqual(self.backend.regressions, 0)
        self.s.resume('维持已确认要求', route='replan-design')
        self.passed()

    def test_infrastructure_errors_never_charged_to_authors(self):
        def broken(*_):
            raise a.HarnessError('模拟工具不可用')
        self.s.eda_backend = broken
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.5')
        self.assertEqual(result['issues'], {})
        self.assertNotIn(DEBUG, self.backend.agent_calls)
        self.assertNotIn(AUDIT, self.backend.agent_calls)
        self.assertEqual(self.s.state['tasks']['3.3']['attempt'], 2)
        self.s = self.controller()
        self.s.resume('恢复工具', retry=True)
        self.passed()

    def test_stagnant_repair_stops(self):
        self.backend.fail_rounds = 3
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.5')
        issue, = result['issues'].values()
        self.assertEqual(issue['repairs'], 2)
        self.assertEqual(self.backend.regressions, 3)
        self.assertNotIn(AUDIT, self.backend.agent_calls)
        self.assertNotIn('4', [d['stage'] for d in self.s.state['decisions']])
        with self.assertRaisesRegex(a.HarnessError, 'extra-repairs'):
            self.s.resume('重新协商', route='replan-both')
        self.s.resume('允许追加一轮', issue_id=issue['id'], extra_repairs=1)
        self.passed()
        self.assertEqual(len(self.s.state['collab']['batches']), 3)
        self.assertEqual(self.backend.regressions, 4)

    def test_modified_source_after_sync_blocks_simulation(self):
        self.s.run(100, until_stage='2')
        a.artifact_path(self.s.run_dir, DP).write_text('tampered')
        self.assertEqual(self.s.run(100)['wait']['task_id'], SYNC)
        self.assertEqual(self.backend.regressions, 0)
