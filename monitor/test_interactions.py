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
