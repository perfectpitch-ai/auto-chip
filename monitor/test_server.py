"""用真实调度器与合成后端检查只读监控接口。"""
from http.client import HTTPConnection
import json
import os
import socket
from pathlib import Path
import sys
import tempfile
import threading
import unittest

import server

FRAMEWORK = Path(__file__).resolve().parents[1] / 'framework'
sys.path[:0] = [str(FRAMEWORK), str(FRAMEWORK / 'tests')]
from core.artifacts import read_json, write_json
from core.controller import Controller
from test_harness import SyntheticBackend
import test_plan_checks


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name) / 'block'
        self.backend = backend = SyntheticBackend()
        self.controller = Controller(self.block, FRAMEWORK, backend.agent, backend.eda)
        self.controller.initialize('monitor_test')
        (self.block / 'inputs/BlockSPEC.md').write_text('# SPEC-001 合成测试')
        self.config = self.block / 'config/project.yaml'
        write_json(self.config, dict(read_json(self.config), max_agent_calls=200,
                                    max_storage_bytes=128 * 1024 * 1024))
        httpd = server.create_server(self.block, port=0)
        self.addCleanup(httpd.server_close)
        self.address = httpd.server_address
        self.assertEqual(self.address[0], '127.0.0.1')
        thread = threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)

    def request(self, path, method='GET'):
        conn = HTTPConnection(*self.address, timeout=5)
        try:
            conn.request(method, path)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def get(self, path='/api/status'):
        code, data = self.request(path)
        self.assertEqual(code, 200, data[:200])
        return json.loads(data)

    def statuses(self):
        return {node['id']: node['status'] for node in self.get()['nodes']}

    def through(self, key):
        """到指定任务已完成为止，避免把整个流程的绝对步数写死。"""
        for _ in range(60):
            result = self.controller.run(1)
            if result['tasks'][key] == 'DONE':
                return
            self.assertEqual(result['status'], 'READY', result['wait'])
        self.fail(f'{key} 未结束')

    @unittest.skipUnless(hasattr(socket, 'AF_UNIX'), 'Unix domain sockets only')
    def test_ssh_socket_requires_private_directory(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            path = Path(tmp) / 'test.sock'
            os.chmod(tmp, 0o755)
            with self.assertRaises(ValueError):
                server.create_server(self.block, socket_path=path)
            os.chmod(tmp, 0o700)
            with server.create_server(self.block, socket_path=path) as app:
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(5)
                    client.connect(str(path))
                    client.sendall(b'GET /api/status HTTP/1.0\r\nHost: 127.0.0.1:8877\r\n\r\n')
                    app.handle_request()
                    with client.makefile('rb') as response:
                        self.assertIn(b'NOT_STARTED', response.read())

    def test_follows_live_run_and_groups_subtasks(self):
        self.assertEqual(self.get()['status'], 'NOT_STARTED')
        self.assertFalse(self.controller.state_path.exists())
        self.through('2.3.confirm')
        nodes = self.statuses()
        self.assertEqual(len(nodes), 14)
        self.assertEqual(nodes['2.3'], 'DONE')
        self.assertEqual(nodes['2.3.judge'], 'READY')
        self.assertEqual(nodes['2.4'], 'PENDING')
        self.controller.run(1)
        for group in ('2.4', '2.5'):
            self.assertEqual(self.statuses()[group], 'READY')
        self.through('2.5')
        self.assertEqual(self.statuses()['2.6'], 'READY')
        self.assertEqual(self.statuses()['3.1'], 'PENDING')
        self.controller.run(1)
        self.assertTrue(self.get()['plan_ready'])
        self.controller.run(100)
        before = self.controller.state_path.read_bytes()
        view = self.get()
        self.assertEqual((view['status'], view['acceptance']), ('COMPLETE', 'PASS'))
        self.assertEqual(view['run_id'], self.controller.state['run_id'])
        files = {item['name']: item for item in view['files']}
        self.assertEqual(files['alignment.json']['node'], '2.3')
        self.assertIn('offer_hash', self.get('/api/files/' + files['confirmation.json']['id'])['text'])
        self.assertFalse(set(files) & {'plan-judge.json', 'plan-approvals.json', 'plan-audit.json'})
        self.assertEqual(files['详细设计方案.md']['node'], '2.1')
        self.assertEqual(files['覆盖率报告.md']['node'], '3.4')
        report = files['Block验收报告.md']
        self.assertEqual(report['node'], '4')
        preview = self.get('/api/files/' + report['id'])
        self.assertIn('验收结论', preview['text'])
        self.assertFalse(preview['truncated'])
        self.assertEqual(self.controller.state_path.read_bytes(), before)

    def test_legacy_snapshot_uses_original_steps(self):
        self.controller.run(1)
        state = read_json(self.controller.state_path)
        for key in ('2.3.judge', '2.6'):
            del state['tasks'][key]
        write_json(self.controller.state_path, state)
        view = self.get()
        self.assertEqual(len(view['nodes']), 12)
        self.assertFalse(view['plan_ready'])
        self.assertEqual(next(n['title'] for n in view['nodes'] if n['id'] == '2.3'), '接口对接')

    def test_freeze_after_reuse_and_incremental_review(self):
        flow = test_plan_checks.PlanCheckFlow()
        flow.s, flow.backend = self.controller, self.backend
        flow.inject('2.6', 'verification')
        self.controller.run(100, until_stage='2')
        view = self.get()
        self.assertTrue(view['plan_ready'])
        nodes = {n['id']: n for n in view['nodes']}
        self.assertEqual(nodes['2.4']['status'], 'REUSED')
        self.assertIn('仅评验证', nodes['2.3.judge']['progress']['summary'])
        self.assertIn('复用', nodes['2.4']['progress']['summary'])
        self.assertIn('3 席', nodes['2.5']['progress']['detail'])
        self.assertIn('冻结', nodes['2.6']['progress']['summary'])
        self.assertEqual(nodes['3.1']['status'], 'READY')
        self.assertFalse(any(f['name'].endswith('.patch') for f in view['files']))
        self.controller.run(1)
        self.assertFalse(self.get()['plan_ready'])

    def test_spec_wait_blocks_implementation(self):
        flow = test_plan_checks.PlanCheckFlow()
        flow.s, flow.backend = self.controller, self.backend
        flow.inject('2.6', 'both', ask=True)
        self.controller.run(100)
        view = self.get()
        self.assertTrue(view['spec_wait'])
        self.assertFalse(view['plan_ready'])
        nodes = {n['id']: n for n in view['nodes']}
        self.assertEqual(nodes['2.6']['status'], 'WAITING')
        self.assertIn('SPEC', nodes['2.6']['progress']['summary'])
        self.assertEqual(nodes['3.2']['status'], 'PENDING')

    def test_parallel_failures_do_not_attribute_spec_to_the_other_side(self):
        def blocked(block, framework, state, task):
            packet, box = self.backend.agent(block, framework, state, task)
            if task['id'] in ('2.1', '2.2'):
                packet.update(status='BLOCKED', artifacts=[],
                              notes='SPEC 优先级冲突' if task['id'] == '2.1' else '验证执行异常')
            return packet, box
        self.controller.agent_backend = blocked
        self.controller.run(100)
        summaries = {n['id']: n['progress']['summary'] for n in self.get()['nodes']}
        self.assertIn('SPEC', summaries['2.1'])
        self.assertNotIn('SPEC', summaries['2.2'])

    def test_budget_denied_review_does_not_report_diff_dispatch(self):
        flow = test_plan_checks.PlanCheckFlow()
        flow.s, flow.backend = self.controller, self.backend
        flow.inject('2.6', 'verification')
        write_json(self.config, dict(read_json(self.config), max_agent_calls=19))
        self.controller.run(100)
        review = next(n for n in self.get()['nodes'] if n['id'] == '2.5')
        self.assertEqual(review['status'], 'WAITING')
        self.assertNotIn('累计差异', review['progress']['detail'])

    def test_parallel_nodes_visible_while_backend_runs(self):
        observed = []
        agent = self.controller.agent_backend

        def inspect(block, framework, state, task):
            if task['id'] == '2.1':
                observed.append(self.statuses())
            return agent(block, framework, state, task)

        self.controller.agent_backend = inspect
        self.controller.run(3)
        self.assertEqual(len(observed), 1)
        self.assertEqual({k for k, v in observed[0].items() if v == 'RUNNING'}, {'2.1', '2.2'})

    def test_activity_updates_without_exposing_agent_events(self):
        agent = self.controller.agent_backend
        views = []

        def inspect(block, framework, state, task):
            if task['id'] == '2.1':
                job = block / 'state/jobs/agent' / f"{state['run_id']}-2.1-{task['attempt']}.json"
                write_json(job, dict(runtime='singularity', state='RUNNING'))
                with job.with_suffix('.stdout').open('w') as log:
                    for event in [
                        {'type': 'turn.started'},
                        {'type': 'item.started', 'item': {'type': 'reasoning', 'text': 'private-note'}},
                        {'type': 'item.started', 'item': {'type': 'command_execution', 'command': 'private-input'}},
                    ]:
                        print(json.dumps(event), file=log, flush=True)
                        views.append(self.get())
                write_json(job, dict(runtime='singularity', state='EXITED', exit_code=0))
                views.append(self.get())
            return agent(block, framework, state, task)

        self.controller.agent_backend = inspect
        self.controller.run(2)
        views.append(self.get())
        self.assertNotIn('private-', json.dumps(views))
        self.assertEqual([n['activity'] for view in views for n in view['nodes'] if n['id'] == '2.1'],
                         [{'2.1': 'processing'}, {'2.1': 'thinking'}, {'2.1': 'tool'},
                          {'2.1': 'collecting'}, {}])

    def test_activity_ignores_previous_attempt_and_incomplete_event(self):
        self.controller.run(1)
        self.controller.invalidate(['1'])
        agent = self.controller.agent_backend
        observed = []

        def inspect(block, framework, state, task):
            event = '{"type":"item.started","item":{"type":"reasoning"}}\n'
            for attempt, text in [(1, event), (2, event[:-2])]:
                job = block / 'state/jobs/agent' / f"{state['run_id']}-1-{attempt}.json"
                write_json(job, dict(runtime='singularity', state='RUNNING'))
                job.with_suffix('.stdout').write_text(text)
                observed.append(next(n['activity'] for n in self.get()['nodes'] if n['id'] == '1'))
            return agent(block, framework, state, task)

        self.controller.agent_backend = inspect
        self.controller.run(1)
        self.assertEqual(observed, [{'1': 'processing'}, {'1': 'processing'}])

    def test_review_wait(self):
        write_json(self.config, dict(read_json(self.config), max_agent_calls=7))
        self.controller.run(100)
        view = self.get()
        self.assertEqual(view['status'], 'NEEDS_HUMAN')
        self.assertTrue(view['wait'])
        self.assertIn(('人工介入说明.md', '2.4'), [(f['name'], f['node']) for f in view['files']])
        self.assertEqual(self.statuses()['2.4'], 'WAITING')

    def test_repair_hides_old_design_and_regression(self):
        self.controller.eda_backend = SyntheticBackend(fail_rounds=1).eda
        self.through('3.4')
        self.assertEqual(self.statuses()['3.4'], 'FAIL')
        old = next(f for f in self.get()['files'] if f['node'] == '3.1' and f['kind'] == 'code')
        self.controller.run(4)
        self.assertEqual(self.statuses()['3.1'], 'READY')
        self.assertTrue((self.controller.run_dir / old['path']).exists())
        self.assertEqual(self.request('/api/files/' + old['id'])[0], 404)
        self.assertNotIn('3.4', [f['node'] for f in self.get()['files']])
        self.controller.run(100)
        self.assertEqual(self.statuses()['3.4'], 'DONE')
        self.assertIn('设计修复记录.md', [f['name'] for f in self.get()['files']])

    def test_completed_node_metrics(self):
        self.controller.run(100)
        progress = {n['id']: n['progress'] for n in self.get()['nodes']}
        for step, metric in progress.items():
            with self.subTest(step=step):
                self.assertRegex(metric['summary'], r'[\u4e00-\u9fff]')
                self.assertIsInstance(metric['detail'], str)
        for step in ('2.3', '2.4', '2.5', '3.3', '3.5'):
            self.assertIn('3/3', progress[step]['summary'], step)
        for token in ('1/1', '功能 100%', '代码 100%'):
            self.assertIn(token, progress['3.4']['summary'])
        self.assertIn('验收', progress['4']['summary'])

    def test_failed_check_counts_as_tested_only_until_repair(self):
        def regression():
            return next(n for n in self.get()['nodes'] if n['id'] == '3.4')

        self.controller.eda_backend = SyntheticBackend(fail_rounds=1).eda
        self.through('3.3')
        self.assertNotIn('100%', str(regression()['progress']))
        self.controller.run(1)
        result = regression()
        self.assertEqual(result['status'], 'FAIL')
        metric = result['progress']
        self.assertIn('1/1', metric['summary'])
        self.assertRegex(metric['summary'] + ' ' + metric['detail'], r'0/1|通过 ?0|失败|未通过')
        self.controller.run(4)
        self.assertNotIn('100%', str(regression()['progress']))

    def test_large_preview_limits_output_and_checks_its_version(self):
        self.controller.run(1)
        task = self.controller.state['tasks']['1']
        text = 'a' * server.PREVIEW_LIMIT + 'END'
        self.controller.artifact('docs/共同输入基线.md', text, task)
        self.controller.save('large_document')
        item = next(f for f in self.get()['files'] if f['name'] == '共同输入基线.md')
        path = '/api/files/' + item['id']
        report = self.get(path)
        self.assertTrue(report['truncated'])
        self.assertEqual(report['text'], text[:server.PREVIEW_LIMIT])
        (self.controller.run_dir / item['path']).write_text(text + 'changed')
        self.assertEqual(self.request(path)[0], 404)

    def test_completion_does_not_imply_acceptance(self):
        self.through('3.5')  # 已批准，交付前当前工程被改动
        (self.controller.run_dir / 'engineering/design/dut.sv').write_text('changed')
        self.controller.run(1)
        view = self.get()
        self.assertEqual((view['status'], view['acceptance']), ('COMPLETE', 'FAIL'))

    def test_preview_rejects_unlisted_paths_and_replaced_files(self):
        self.controller.run(1)
        view = self.get()
        self.assertNotIn('baseline', view)
        self.assertNotIn('configs', view)
        for path in ('/config/cli.json', '/state/state.json', '/api/files/../../config/cli.json'):
            self.assertEqual(self.request(path)[0], 404)
        self.assertIn(self.request('/api/status', 'POST')[0], (405, 501))
        item = next(f for f in view['files'] if f['name'] == '共同输入基线.md')
        preview = '/api/files/' + item['id']
        self.assertIn('共同输入基线', self.get(preview)['text'])
        source = self.controller.run_dir / 'documents/共同输入基线.md'
        for link in (os.symlink, os.link):
            source.unlink()
            link(self.block / 'config/cli.json', source)
            self.assertEqual(self.request(preview)[0], 404)
