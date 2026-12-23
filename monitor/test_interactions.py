"""以实际派发的输入包核对任务间交接和预览版本。"""
import hashlib
import json
from pathlib import Path
import unittest

import test_server
import interactions


class InteractionTests(unittest.TestCase):
    setUp = test_server.MonitorTests.setUp
    request = test_server.MonitorTests.request
    get = test_server.MonitorTests.get

    def amend_outputs(self, amend):
        backend = self.controller.agent_backend

        def agent(block, framework, state, task):
            packet, outbox = backend(block, framework, state, task)
            amend(task["id"], task["attempt"], outbox)
            return packet, outbox

        self.controller.agent_backend = agent

    def test_legacy_feedback_array_and_single_target(self):
        raw = json.dumps([dict(symptom='missing_coverage', requirement_ids=['REQ-1'], observations='private'),
                          dict(symptom='mismatch', requirement_ids=['REQ-2'])]).encode()
        text = interactions._feedback(lambda path, limit: raw, hashlib.sha256(raw).hexdigest())
        self.assertIn('2 项反馈', text)
        self.assertIn('REQ-1、REQ-2', text)
        self.assertNotIn('private', text)
        self.assertEqual(interactions._decision(dict(action='repair', verdict='verification')), '要求验证修复')

    def test_no_future_dispatches(self):
        empty = self.get('/api/interactions')
        self.assertIsNone(empty['run_id'])
        self.assertEqual(empty['items'], [])
        self.controller.run(4)
        view = self.get('/api/interactions')
        self.assertEqual(view['run_id'], self.controller.state['run_id'])
        self.assertEqual(view['updated'], self.get()['updated'])
        tasks = {item['task'] for item in view['items']}
        self.assertIn('2.3.request', tasks)
        self.assertLessEqual(tasks, {'1', '2.1', '2.2', '2.3.request'})

    def test_interface_handshakes_keep_distinct_participants(self):
        self.controller.run(6)
        items = self.get('/api/interactions')['items']
        self.assertEqual(len(items), len({i['id'] for i in items}))
        for source, target, name in [
            ('2.3.request', '2.3.offer', 'observation-request.json'),
            ('2.3.offer', '2.3.confirm', 'observation.json'),
        ]:
            item, = [i for i in items if i['task'] == target]
            self.assertEqual((item['step'], item['attempt']), ('2.3', 1))
            self.assertTrue(item['at'] and item['goal'])
            self.assertIn((source, name), [(m['source'], Path(m['name']).name)
                                           for m in item['materials']])

    def test_alignment_returns_to_both_authors_before_judgment(self):
        def amend(key, attempt, outbox):
            if key == '2.3.confirm' and attempt == 1:
                path = outbox / 'contracts/confirmation.json'
                ack = test_server.read_json(path)
                ack.update(action='revise_both', issues=[dict(id='OBS-001', field='sample')])
                test_server.write_json(path, ack)

        self.amend_outputs(amend)
        self.controller.run(100, until_stage='2')
        feed = self.get('/api/interactions')
        self.assertEqual(feed['unavailable'], 0)
        items = {row['id']: row for row in feed['items']}
        self.assertEqual(items['2.3.confirm-a1']['result'], '退回设计与验证双方修订')
        self.assertNotIn('2.3.judge-a1', items)
        self.assertEqual(items['2.3.judge-a2']['step'], '2.3.judge')
        self.assertEqual(items['2.3.judge-a2']['result'], '设计与验证并行评审')
        for task in ('2.1', '2.2', '2.3.request', '2.3.offer'):
            row = items[task + '-a2']
            self.assertEqual(row['kind'], 'feedback')
            note = row['materials'][0]
            self.assertEqual((note['source'], note['name']), ('2.3.confirm', '1 项功能或接口分歧'))
            self.assertNotIn('file_id', note)
        received = items['2.3.request-a2']['materials']
        self.assertEqual({m['source'] for m in received if m.get('signal')}, {'2.1', '2.2'})
        self.assertNotIn('OBS-001', json.dumps(feed))

    def test_audit_revision_diff_single_side_review_and_reuse(self):
        def amend(key, attempt, outbox):
            if key == '2.6' and attempt == 1:
                issue = dict(side='design', requirement_id='SPEC-001', symptom='reset_error',
                             path='docs/详细设计方案.md', line=1, detail='private-finding')
                test_server.write_json(outbox / 'contracts/plan-audit.json', dict(
                    action='revise', scope='design', reason='private-audit', findings=[issue]))
            if key == '2.3.judge' and attempt == 2:
                test_server.write_json(outbox / 'contracts/plan-judge.json', dict(
                    action='review', scope='design', reason='private-judge', findings=[]))

        self.amend_outputs(amend)
        self.assertEqual(self.controller.run(100)['status'], 'COMPLETE')
        feed = self.get('/api/interactions')
        self.assertEqual(feed['unavailable'], 0)
        items = {row['id']: row for row in feed['items']}
        self.assertEqual(len(items), len(feed['items']))
        self.assertEqual(items['2.6-a1']['result'], '退回设计方案修订')
        author = items['2.1-a2']
        self.assertEqual(author['materials'][0]['source'], '2.6')
        self.assertIn('复位异常', author['materials'][0]['name'])
        self.assertIn('同侧会话', author['goal'])
        self.assertIn('上版详细设计方案', {m['name'] for m in author['materials']})
        self.assertEqual(items['2.3.judge-a2']['result'], '仅评审设计')
        seat = items['2.4.r1-a2']
        history = [m for m in seat['materials'] if m.get('history')]
        self.assertTrue(any('设计侧' in m['name'] and '累计差异' in m['name'] for m in history))
        self.assertFalse(any('验证侧' in m['name'] or 'file_id' in m for m in history))
        self.assertNotIn('2.5.r1-a2', items)
        reuse, = [r for r in items.values() if r['kind'] == 'reuse']
        self.assertEqual((reuse['step'], reuse['status']), ('2.5', 'REUSED'))
        self.assertEqual(reuse['materials'][0]['source'], '2.3.judge')
        self.assertEqual(items['2.6-a2']['result'], '终检通过，冻结方案')
        self.assertIn('验证评审复用原批准', {m['name'] for m in items['2.6-a2']['materials']})
        for row in items.values():
            if row['step'] in ('3.1', '3.2'):
                self.assertIn('2.6', {m['source'] for m in row['materials']})
        for private in ('private-', 'basis_hash', 'sha256', 'plan_history', '.patch', 'sessions'):
            self.assertNotIn(private, json.dumps(feed))

    def test_spec_wait_does_not_publish_private_proposal(self):
        def amend(key, attempt, outbox):
            if key == '2.3.judge':
                spec = dict(clause='SPEC-001', scenario='private-scenario', proposal='private-proposal',
                            keep='private-keep', impact='private-impact')
                test_server.write_json(outbox / 'contracts/plan-judge.json', dict(
                    action='input', scope='none', reason='private-reason', spec=spec, findings=[]))

        self.amend_outputs(amend)
        self.assertEqual(self.controller.run(100)['wait']['category'], 'spec')
        feed = self.get('/api/interactions')
        self.assertNotIn('private-', json.dumps(feed))
        judge = feed['items'][-1]
        self.assertEqual((judge['step'], judge['status'], judge['result']),
                         ('2.3.judge', 'WAITING', '等待用户决定 SPEC'))

    def test_unverified_history_and_legacy_tasks(self):
        name = 'previous/docs/详细设计方案.md'
        package = dict(epoch=1, attempt=2, files={name: 'a' * 64, 'previous/private.log': 'c' * 64})
        task = dict(id='2.1', attempt=2, kind='agent', basis_hash='d' * 64, plan_package=package)
        state = dict(run_id='test', epoch=1, tasks={'2.1': task}, artifacts={})
        contract = dict(task, input_files={name: 'b' * 64, 'previous/private.log': 'c' * 64})
        read = lambda path, limit: json.dumps(contract)
        collector = interactions.Interactions(read, {'2.1': '2.1'}, lambda name: None)
        self.assertEqual(collector._dispatch(state, '2.1')['materials'], [])
        contract['input_files'][name] = 'a' * 64
        package['epoch'] = 2
        self.assertEqual(collector._dispatch(state, '2.1')['materials'], [])
        task.pop('plan_package')
        old = collector._dispatch(state, '2.1')
        self.assertEqual(old['materials'], [])
        self.assertNotIn('同侧会话', old['goal'])

    def test_missing_or_mismatched_contract_is_not_reported_as_sent(self):
        self.controller.run(6)
        tasks = self.controller.run_dir / 'tasks'
        path = tasks / '2.3.offer-a1/task.json'
        packet = json.loads(path.read_text())
        packet['basis_hash'] = '0' * 64
        path.write_text(json.dumps(packet))
        confirm = tasks / '2.3.confirm-a1/task.json'
        confirm.rename(confirm.with_suffix('.bak'))
        confirm.symlink_to(confirm.with_suffix('.bak'))
        feed = self.get('/api/interactions')
        self.assertEqual(feed['unavailable'], 2)
        self.assertEqual({i['task'] for i in feed['items']},
                         {'1', '2.1', '2.2', '2.3.request'})

    def test_repair_feedback_and_versioned_design_inputs(self):
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=1).eda
        self.controller.run(22)
        before = self.get('/api/interactions')['items']
        self.assertFalse(any(i['task'] == '3.1' and i['attempt'] == 2 for i in before))
        self.controller.run(100)
        logs = self.block / 'state/jobs/agent'
        logs.mkdir(parents=True, exist_ok=True)
        (logs / (self.controller.state['run_id'] + '-3.1-2.stdout')).write_text('private-agent-log')
        items = self.get('/api/interactions')['items']
        text = json.dumps(items, ensure_ascii=False)
        for private in ('private-agent-log', '合成评审，仅验证流程控制', '合成调度测试数据', 'basis_hash'):
            self.assertNotIn(private, text)
        feedback, = [i for i in items if i['task'] == '3.1' and i['attempt'] == 2]
        self.assertEqual(feedback['kind'], 'feedback')
        self.assertIn('3.5', {m['source'] for m in feedback['materials']})
        self.assertIn('结果不匹配', feedback['materials'][0]['name'])
        decisions = [i for i in items if i['task'] == '3.5']
        self.assertEqual([i['result'] for i in decisions], ['要求设计修复', '评审批准'])
        self.assertEqual([len(i['materials']) for i in decisions], [3, 3])
        designs = {i['attempt']: m for i in items if i['task'] == '3.3'
                   for m in i['materials'] if m['source'] == '3.1' and m['name'].endswith('dut.sv')}
        self.assertNotIn('file_id', designs[1])
        preview = self.get('/api/files/' + designs[2]['file_id'])
        self.assertIn('task 3.1 attempt 2', preview['text'])
