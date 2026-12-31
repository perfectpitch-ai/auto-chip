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
from capabilities.artifacts import Store, read_config, read_json, write_config, write_json
from engine.controller import Controller
from test_harness import SyntheticBackend
import test_plan_checks


class MonitorTests(unittest.TestCase):
    def test_direct_report_sequence(self):
        path = self.block / 'config/workflow.yaml'
        write_config(path, dict(read_config(path), flow='collab-direct', paired_reviews=True))
        for stage in ('preview', 'sync', 'complete'):
            if stage != 'preview':
                result = self.controller.run(100, until_stage='2' if stage == 'sync' else None)
                self.assertFalse(result['wait'])
            view = self.get()
            keys = [n['id'] for n in view['nodes']]
            self.assertNotIn('3.plan', keys)
            self.assertIn('3.exit.gpt', keys)
            self.assertLess(keys.index('3.mutation'), keys.index('3.report.design'))
            self.assertLess(keys.index('3.report.verification'), keys.index('3.5.audit'))
            if stage == 'sync':
                self.assertTrue(view['plan_ready'])
            if stage == 'complete':
                self.assertEqual([k for p in view['phases'] for k in p['tasks']], keys)
                self.assertEqual(view['collab']['reviews'][-1]['stage'], 'exit')

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name) / 'block'
        self.backend = backend = SyntheticBackend()
        self.controller = Controller(self.block, FRAMEWORK, backend.agent, backend.eda)
        self.controller.initialize('monitor_test', flow='classic')
        workflow = self.block / 'config/workflow.yaml'
        write_config(workflow, dict(read_config(workflow), paired_reviews=False))
        (self.block / 'inputs/BlockSPEC.md').write_text('# SPEC-001 合成测试')
        self.config = self.block / 'config/project.yaml'
        write_config(self.config, dict(read_config(self.config), max_agent_calls=200,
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

    def test_progress_is_local_allowlisted_and_read_only(self):
        code, index = self.request('/')
        self.assertEqual(code, 200)
        self.assertIn(b'id="content"', index)
        self.assertNotIn(b'ProgressExample', index)
        for name in ('model.js', 'graphics.js', 'story.js', 'review.js', 'collab-model.js',
                     'collab.js', 'collab.css', 'space.css', 'space-model.js',
                     'space-art.js', 'space.js', 'cards.css', 'cards-model.js', 'cards-stage.js', 'cards.js',
                     'app.js', 'style.css'):
            path = 'progress/' + name
            self.assertIn(path.encode(), index)
            code, body = self.request('/' + path)
            self.assertEqual(code, 200)
            self.assertTrue(body)
        for path in ('/progress/example.js', '/progress/../server.py', '/test_progress.cjs', '/home.html'):
            self.assertEqual(self.request(path)[0], 404)
        self.assertFalse(self.controller.state_path.exists())

    def test_studio_assets_are_local_and_read_only(self):
        code, index = self.request('/inspect')
        self.assertEqual(code, 200)
        self.assertIn(b'href="/#home"', index)
        for view in (b'#canvas', b'#atlas'):
            self.assertIn(b'href="' + view + b'"', index)
        for path in ('/studio.css', '/studio.js', '/canvas.js', '/atlas.js', '/atlas.css', '/panorama.js'):
            self.assertIn(path.encode(), index)
            code, body = self.request(path)
            self.assertEqual(code, 200)
            self.assertNotIn(b'fetch(', body)
        self.assertEqual(self.request('/test_studio.cjs')[0], 404)
        self.assertFalse(self.controller.state_path.exists())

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
        state.pop('flow', None)
        for key in ('2.3.judge', '2.6'):
            del state['tasks'][key]
        write_json(self.controller.state_path, state)
        view = self.get()
        self.assertEqual(len(view['nodes']), 12)
        self.assertFalse(view['plan_ready'])
        self.assertEqual(next(n['title'] for n in view['nodes'] if n['id'] == '2.3'), '接口对接')

    def test_legacy_dual_checkpoint_remains_read_only(self):
        tasks = {'3.5.check': dict(status='DONE', attempt=2, basis_hash='a'*64),
                 '3.5': dict(status='PENDING', deps=['3.5.check'])}
        events = [dict(event='task_started:3.5.check', at='2025-01-01T00:00:00Z')] * 2
        state = dict(flow='dual', status='PAUSED', run_id='run-old', events=events, tasks=tasks, artifacts={})
        write_json(self.controller.state_path, state)
        before = self.controller.state_path.read_bytes()
        view = self.get()
        self.assertEqual(view['flow'], 'dual')
        self.assertEqual(len(view['nodes']), 10)
        check = next(n for n in view['nodes'] if n['id'] == '3.5')
        self.assertEqual((check['status'], check['finished'], check['total']), ('PARTIAL', 1, 2))
        actor, judge = check['parts']
        self.assertEqual((actor['actor'], actor['starts'], actor['dispatch']), ('verification', 2, '3.5.check-a2'))
        self.assertEqual(judge['actor'], 'scheduler')
        self.assertEqual(self.controller.state_path.read_bytes(), before)

    def test_retired_profile_not_offered_before_start(self):
        write_config(self.block/'config/workflow.yaml', dict(flow='dual'))
        view = self.get()
        self.assertNotEqual(view['flow'], 'dual')
        self.assertIn('已移除', view['wait'])
        self.assertFalse(self.controller.state_path.exists())

    def test_gpt_review_limit_binds_to_current_stop_and_keeps_optional_advice(self):
        workflow = self.block / 'config/workflow.yaml'
        write_config(workflow, dict(read_config(workflow), paired_reviews=True, max_review_rounds=1))

        def agent(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            if task['id'] in ('3.plan.gpt', '3.exit.gpt'):
                plan = task['id'] == '3.plan.gpt'
                path = outbox / task['outputs'][0]
                issue = dict(requirement_id='SPEC-001', check_ids=['CHK-001'], suggested_side='verification',
                             severity='P2' if plan else 'P1', category='enhancement' if plan else 'missing_check',
                             scenario_id=None if plan else 'SC-001', problem='检查点命名' if plan else '缺少保持场景',
                             action='名称可更简短' if plan else '补充断言',
                             evidence_refs=['sources/BlockSPEC.md#L1', 'engineering/verification/dut.sv#L4'])
                write_json(path, dict(read_json(path), verdict='PASS' if plan else 'FAIL', issues=[issue]))
            return packet, outbox

        self.controller.agent_backend = agent
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['category'], 'review_limit')
        view = self.get()
        self.assertEqual(view['wait'], result['wait']['reason'])
        status = view['collab']['review_status']
        self.assertEqual((status['round'], status['limit']), (1, 1))
        self.assertEqual(status['stop_id'], self.get()['collab']['review_status']['stop_id'])
        self.assertEqual([(r['stage'], r['verdict'], r['issues'][0]['disposition']) for r in view['collab']['reviews']],
                         [('plan', 'PASS', 'advisory'), ('exit', 'FAIL', 'required')])
        self.assertTrue(any(f['path'] == 'documents/人工介入说明.md' for f in view['files']))
        self.assertNotIn('evidence_refs', json.dumps(view))

    def test_gpt_only_collab_agents_feedback_and_exit(self):
        workflow = self.block / 'config/workflow.yaml'
        write_config(workflow, dict(read_config(workflow), paired_reviews=True, max_parallel_agents=2))

        def agent(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            key = task['id']
            if key in server.collab.REVIEW_SEATS:
                family = server.collab.REVIEW_SEATS[key]
                model = family + '-fixture'
                task['model_audit'] = dict(status='confirmed', source='gateway_https_responses',
                                           expected_model=model, actual_model=model, requests=1, completed=1,
                                           input_tokens=11, output_tokens=8, probe='私有')
                if (key, state['collab']['round']) in {('3.plan.gpt', 1), ('3.exit.gpt', 2)}:
                    path = outbox / task['outputs'][0]
                    issue = dict(requirement_id='SPEC-001', check_ids=['CHK-001'], suggested_side='both',
                                 severity='P1', category='missing_check', scenario_id='SC-001',
                                 problem='缺少保持场景', action='补充断言',
                                 evidence_refs=['sources/BlockSPEC.md#L1', 'engineering/verification/dut.sv#L4'])
                    write_json(path, dict(read_json(path), summary='私有', verdict='FAIL', issues=[issue]))
            return packet, outbox

        self.controller.agent_backend = agent
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        view = self.get()
        nodes = {n['id']: n for n in view['nodes']}
        self.assertEqual(list(nodes), ['1', '2.criteria', '3.1', '3.2', '3.sync', '3.plan.gpt',
                                       '3.plan', '3.3', '3.4', '3.mutants', '3.mutation', '3.5.debug', '3.5.audit', '3.5',
                                       '3.exit.gpt', '3.exit', '4'])
        self.assertEqual([k for p in view['phases'] for k in p['tasks']], list(nodes))
        indexed = self.get('/api/atlas')['flows'][0]
        self.assertEqual(view['phases'], indexed['phases'])
        self.assertEqual(view['epoch'], indexed['epoch'])
        graph = {n['id']: n for n in view['task_graph']}
        self.assertEqual(set(graph), set(nodes))
        self.assertEqual(graph['3.sync']['deps'], ['3.1', '3.2'])
        self.assertNotIn('workflow', view)
        self.assertEqual([(r['round'], r['stage'], r['passed']) for r in view['collab']['assurance']],
                         [(rnd, stage, True) for rnd in (2, 3) for stage in ('scenarios', 'mutation')])
        self.assertIn('检出', nodes['3.mutation']['progress']['summary'])
        reviews = view['collab']['reviews']
        self.assertEqual([(r['stage'], r['verdict']) for r in reviews],
                         [('plan','FAIL'), ('plan','PASS'), ('exit','FAIL'), ('plan','PASS'), ('exit','PASS')])
        self.assertEqual([i['reviewer'] for i in reviews[0]['issues']], ['gpt'])
        self.assertEqual(reviews[2]['reports']['gpt']['verdict'], 'FAIL')
        self.assertEqual(reviews[2]['reports']['gpt']['model'], 'gpt-fixture')
        self.assertEqual(nodes['3.exit.gpt']['progress']['model'], 'gpt-fixture')
        self.assertEqual(reviews[2]['issues'][0]['action'], '补充断言')
        self.assertEqual(reviews[2]['issues'][0]['severity'], 'P1')
        self.assertEqual(reviews[2]['issues'][0]['scenario_id'], 'SC-001')
        self.assertEqual(view['collab']['batches'], [])
        for key in server.collab.REVIEW_STEPS.keys() & nodes.keys():
            self.assertEqual(nodes[key]['progress']['verdict'], 'PASS')
        for secret in ('私有', 'basis_hash', 'evidence_refs', 'paired-reviews.json'):
            self.assertNotIn(secret, json.dumps(reviews, ensure_ascii=False))
        self.assertFalse(any('3.plan' in f['path'] or '3.exit' in f['path'] for f in view['files']))
        self.assertEqual([loop['origin'] for loop in view['loops']], ['plan','exit'])
        self.assertIn(['3.plan.gpt'], view['loops'][0]['steps'])
        self.assertTrue(all(loop['closed'] for loop in view['loops']))
        calls = self.get('/api/interactions')['items']
        self.assertEqual([r['task'] for r in calls if r['task'] in server.collab.ASSURANCE_STEPS],
                         ['2.criteria', '3.mutants', '3.mutation', '3.mutants', '3.mutation'])
        self.assertIn('方案评审', next(r['result'] for r in calls if r['task'] == '3.sync'))
        self.assertEqual([r['task'] for r in calls if r['kind'] == 'feedback'], ['3.1','3.2','3.1','3.2'])
        for loop in view['loops']:
            batch = [r['task'] for r in calls if r.get('batch_id') == loop['batch_id']]
            self.assertEqual(batch, ['3.' + loop['origin'], '3.1', '3.2'])
        self.assertIn('3.exit', [m['source'] for m in calls[-1]['materials']])
        actors = {r['actor']: r['usage']['jobs'] for r in self.get('/api/metrics')['actors']}
        self.assertEqual(actors['gpt'], 5)
        self.assertNotIn('gemini', actors)
        self.assertNotIn('gemini', json.dumps([view, calls], ensure_ascii=False).lower())
        self.assertTrue(all(list(r['reports']) == ['gpt'] for r in reviews))
        self.assertEqual((actors['criteria'], actors['mutants']), (1, 2))
        self.assertEqual(self.get('/api/quality')['review']['votes'], [])
        first, second = self.get('/api/comparisons')['items']
        self.assertIn('方案评审', first['reason'])
        self.assertIn('出口一致性', second['reason'])
        self.assertNotIn('通过票', json.dumps(second, ensure_ascii=False))

    def test_scenario_and_mutation_gaps_have_distinct_repair_paths(self):
        workflow = self.block / 'config/workflow.yaml'
        write_config(workflow, dict(read_config(workflow), paired_reviews=True, max_parallel_agents=2))

        def eda(block, framework, state, task):
            report, entries = self.backend.eda(block, framework, state, task)
            rnd = state['collab']['round']
            if task['id'] == '3.4' and rnd == 1:
                log = report['reports'][0]['evidence_prefix'] + 'vcs/simulate.log'
                entries[log]['sha256'] = Store(block).put('HARNESS_CHECK CHK-001 PASS\nHARNESS_DONE simulate\n')
            if task['id'] == '3.mutation' and rnd == 2:
                report['results'][0].update(status='SURVIVED', detected_by=[])
            return report, entries

        self.controller.eda_backend = eda
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        view = self.get()
        self.assertEqual([lp['origin'] for lp in view['loops'] if lp['closed']], ['scenarios', 'mutation'])
        self.assertEqual([lp['steps'][-1] for lp in view['loops']], [['3.4'], ['3.mutation']])
        self.assertEqual([r['passed'] for r in view['collab']['assurance']], [False, True, False, True, True])
        comparisons = self.get('/api/comparisons')['items']
        self.assertIn('必测场景', comparisons[0]['reason'])
        self.assertIn('变异', comparisons[1]['reason'])
        final = self.get('/api/quality')['review']['mutation']
        self.assertEqual(final['detected'], final['total'])
        calls = self.get('/api/interactions')['items']
        self.assertEqual([r['task'] for r in calls if r['kind'] == 'feedback'], ['3.2', '3.2'])

    def test_collab_discussion_and_clean_pass(self):
        def agent(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            if task['id'] == '3.1' and task['attempt'] == 1:
                path = outbox / 'contracts/design-sync.json'
                write_json(path, dict(read_json(path), ready=False, message='请确认复位采样时机'))
            return packet, outbox

        self.controller.agent_backend = agent
        self.controller.run(100, until_stage='2', flow='collab')
        view = self.get()
        self.assertTrue(view['plan_ready'])
        self.assertEqual(view['flow'], 'collab')
        self.assertEqual(view['loops'], [])
        self.assertEqual([n['id'] for n in view['nodes']], list(server.collab.STEPS))
        first, second = view['collab']['messages']
        self.assertFalse(first['design']['ready'])
        self.assertEqual(first['design']['message'], '请确认复位采样时机')
        self.assertTrue(second['design']['ready'])
        self.assertEqual(self.controller.run(100)['status'], 'COMPLETE')
        self.assertEqual(self.statuses()['3.5.debug'], 'SKIPPED')
        self.assertEqual(self.statuses()['3.5.audit'], 'DONE')
        view = self.get()
        audit, = view['collab']['audits']
        self.assertEqual(audit['verdict'], 'PASS')
        self.assertIsNone(audit['batch_id'])
        node = next(n for n in view['nodes'] if n['id'] == '3.5.audit')
        self.assertEqual(node['parts'][0]['actor'], 'auditor')
        self.assertEqual(node['attempt'], audit['attempt'])
        self.assertIn('审查通过', node['progress']['summary'])
        self.assertIn('独立功能点审查报告.md', [f['name'] for f in view['files']])
        self.assertNotIn('spec-audit.json', [f['name'] for f in view['files']])
        calls = self.get('/api/interactions')
        self.assertEqual(calls['unavailable'], 0)
        self.assertNotIn('3.5.debug', {r['task'] for r in calls['items']})
        call, = [r for r in calls['items'] if r['task'] == '3.5.audit']
        self.assertIn('审查通过', call['result'])
        self.assertIn('独立功能点审查结论', call['expected'])
        decision, = [r for r in calls['items'] if r['task'] == '3.5']
        self.assertIn('3.5.audit', [r['source'] for r in decision['materials']])
        self.assertNotIn('3.5.debug', [r['source'] for r in decision['materials']])
        sync = [r for r in calls['items'] if r['task'] == '3.sync']
        self.assertEqual([r['exchange'] for r in sync], [first, second])
        self.assertIn('继续协作', sync[0]['result'])
        review = self.get('/api/quality')['review']
        self.assertEqual(review['diagnosis']['calls'], 0)
        self.assertEqual(review['audit'], dict(calls=1, status='DONE', job=call['id'], verdict='PASS',
                                               points=len(audit['points']), failed=0))
        self.assertEqual(self.get('/api/comparisons')['items'], [])

    def test_collab_reads_chat_and_board_before_author_return(self):
        from test_collab_workspace import cli, sync
        both = threading.Barrier(2, timeout=12)
        views = []

        def observed(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            side = server.collab.AUTHORS.get(task['id'])
            if side:
                both.wait()
                if side == 'design':
                    views.append(self.get())
                    cli(outbox, 'put', '采样', '上升沿', '--version', 0)
                    cli(outbox, 'send', '请确认采样边沿')
                    views.append(self.get())
                both.wait()
                if side == 'verification':
                    cli(outbox, 'confirm', '采样', 1)
                    views.append(self.get())
                both.wait()
                sync(outbox, side, seen_seq=3)
            return packet, outbox

        self.controller.agent_backend = observed
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(len({v['updated'] for v in views}), 1)
        before, sent, confirmed = [v['collab']['workspace'] for v in views]
        self.assertEqual((before['seq'], sent['seq'], confirmed['seq']), (0, 2, 3))
        self.assertTrue(sent['live'])
        self.assertEqual(sent['events'][-1]['text'], '请确认采样边沿')
        self.assertEqual(sent['board']['采样']['confirmed'], ['design'])
        self.assertEqual(confirmed['board']['采样']['confirmed'], ['design', 'verification'])
        self.assertEqual(self.get()['collab']['workspace'], dict(confirmed, live=False))
        for name in ('receipts', 'versions', 'checksum', 'channel'):
            self.assertNotIn(name, json.dumps(confirmed))

    def test_collab_broadcast_links_both_dispatches_and_only_changed_code(self):
        self.backend.fail_rounds = 1
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        view = self.get()
        batch, = view['collab']['batches']
        note = view['collab']['messages'][-1]
        self.assertEqual(note['batch_id'], batch['batch_id'])
        self.assertEqual(note['design']['actions'][0]['action'], 'fix')
        self.assertEqual(note['verification']['actions'][0]['action'], 'no_change')
        space = view['collab']['workspace']
        issue, = space['pool']
        self.assertEqual((issue['owners'], issue['status']), (['design'], 'verified'))
        self.assertEqual([e['op'] for e in space['events'] if e.get('issue_id') == issue['issue_id']],
                         ['claim', 'submit', 'verify'])
        self.assertEqual({f['node'] for f in view['files'] if f['kind'] == 'code'}, {'3.1', '3.2'})
        self.assertIn('协作与根因分析报告.md', [f['name'] for f in view['files']])
        self.assertNotIn('debug-batch.json', [f['name'] for f in view['files']])
        loop, = view['loops']
        self.assertTrue(loop['closed'])
        self.assertEqual(loop['steps'], [['3.1', '3.2'], ['3.sync'], ['3.3'], ['3.4'], ['3.5.audit'], ['3.5']])
        self.assertEqual(loop['batch_id'], batch['batch_id'])
        calls = self.get('/api/interactions')['items']
        self.assertEqual([r['task'] for r in calls if r.get('batch_id') == batch['batch_id']], ['3.5', '3.1', '3.2'])
        self.assertNotIn('独立评审', json.dumps(calls, ensure_ascii=False))
        actors = {r['actor']: r['usage']['jobs'] for r in self.get('/api/metrics')['actors']}
        self.assertEqual(actors, dict(design=2, verification=2, debug=1, auditor=1, input_check=1))
        quality = self.get('/api/quality')
        self.assertEqual(quality['review']['votes'], [])
        self.assertEqual(quality['issues']['items'][0]['batch_ids'], [batch['batch_id']])
        row, = self.get('/api/comparisons')['items']
        link, = row['issue_links']
        self.assertEqual(batch['issues'][0]['ledger_ids'], [link['id']])
        self.assertEqual(link['dispatches'], [r['id'] for r in calls if r['kind']=='feedback'])
        self.assertTrue(link['closed'])
        self.assertEqual([f['path'] for f in row['files'] if f['path'].startswith('engineering/')],
                         ['engineering/design/dut.sv'])

    def test_collab_audit_failure_is_repaired_and_audited_again(self):
        def agent(block, framework, state, task):
            packet, outbox = self.backend.agent(block, framework, state, task)
            if task['id'] == '3.5.audit' and task['attempt'] == 1:
                path = outbox / 'contracts/spec-audit.json'
                audit = read_json(path)
                audit['points'][0].update(verdict='FAIL', reason='缺少复位后检查', suggested_side='verification',
                                          tb_ref='')
                write_json(path, dict(audit, verdict='FAIL'))
            return packet, outbox

        self.controller.agent_backend = agent
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        view = self.get()
        first, final = view['collab']['audits']
        self.assertEqual([first['verdict'], final['verdict']], ['FAIL', 'PASS'])
        batch, = view['collab']['batches']
        item, = view['collab']['workspace']['pool']
        loop, = view['loops']
        point = first['points'][0]
        for row in (batch, item, loop):
            self.assertEqual(row['origin'], 'audit')
            self.assertEqual(row['batch_id'], first['batch_id'])
        for row in (item, batch['issues'][0]):
            self.assertEqual((row['point_id'], row['requirement_id'], row['check_ids']),
                             (point['id'], point['requirement_id'], point['check_ids']))
        self.assertEqual((item['owners'], item['status']), (['verification'], 'verified'))
        calls = self.get('/api/interactions')['items']
        self.assertNotIn('3.5.debug', {r['task'] for r in calls})
        before, after = [r for r in calls if r['task'] == '3.5.audit']
        self.assertIn('审查未通过', before['result'])
        self.assertIn('审查通过', after['result'])
        self.assertIn('上次审查功能点清单', [m['name'] for m in after['materials']])
        quality = self.get('/api/quality')
        self.assertEqual(quality['review']['audit']['calls'], 2)
        issue, = quality['issues']['items']
        self.assertEqual((issue['origin'], issue['point_id'], issue['closed']), ('audit', point['id'], True))
        comparison, = self.get('/api/comparisons')['items']
        self.assertEqual((comparison['origin'], comparison['usage']['jobs']), ('audit', 3))
        self.assertIn('审查', comparison['reason'])
        self.assertTrue(comparison['issue_links'][0]['closed'])

    def test_hierarchical_children_and_both_repair_routes(self):
        import hierarchical_demo
        from infinity_demo import fixture_tools
        fixture_tools(self.block, calls=150)
        backend = hierarchical_demo.DemoBackend(dict(counter='classic', mask='infinity'))
        self.controller.agent_backend = backend.agent
        self.controller.eda_backend = backend.eda
        (self.block / 'inputs/BlockSPEC.md').write_text(hierarchical_demo.SPEC)
        result = self.controller.run(100, flow='hierarchical', until_stage='2')
        self.assertTrue(self.get()['plan_ready'], result['wait'])
        result = self.controller.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        view = self.get()
        self.assertEqual((view['flow'], view['acceptance']), ('hierarchical', 'PASS'))
        self.assertEqual([n['id'] for n in view['nodes']][1:3], ['2.split', '2.units'])
        book = view['hierarchy']
        self.assertEqual([(u['id'], u['revision']) for u in book['units']], [('counter', 2), ('mask', 1)])
        self.assertEqual([u['flow'] for u in book['units']], ['classic', 'infinity'])
        self.assertFalse(book['legacy'])
        parent, = self.get('/api/atlas')['flows']
        self.assertEqual(parent['missing_units'], 0)
        self.assertEqual({(t['unit'], t['unit_flow']) for t in parent['agents'] if 'unit' in t},
                         {('counter', 'classic'), ('mask', 'infinity')})
        self.assertTrue(all(u['audit']['verdict'] == u['verdict'] == 'PASS' for u in book['units']))
        self.assertEqual([r['route'] for r in book['routes']], ['module', 'integration'])
        self.assertEqual([r['batch_id'] for r in book['routes']], [b['batch_id'] for b in view['collab']['batches']])
        module, integration = view['loops']
        self.assertEqual(module['edges'], [['3.5', '2.units']])
        self.assertEqual(integration['edges'], [['3.5', '3.1'], ['3.5', '3.2']])
        self.assertTrue(module['closed'] and integration['closed'])
        self.assertIn('分层集成报告.md', [f['name'] for f in view['files']])
        self.assertFalse(any(f['path'].startswith(('modules/', 'integration/', 'units/')) for f in view['files']))
        calls = self.get('/api/interactions')
        self.assertEqual(calls['unavailable'], 0)
        by_id = {r['id']: r for r in calls['items']}
        self.assertIn('回派子模块', by_id['3.5-a1']['result'])
        self.assertEqual(by_id['2.units-a2']['batch_id'], module['batch_id'])
        meter = self.get('/api/metrics')
        self.assertFalse(meter['timing_incomplete'])
        self.assertEqual(meter['usage']['jobs'] + sum(u['agent_calls'] for u in book['units']),
                         view['health']['agent_calls'])
        self.assertEqual(self.get('/api/quality')['review']['audit']['verdict'], 'PASS')
        comparison = self.get('/api/comparisons')['items']
        self.assertIn('2.units-a2', comparison[0]['issue_links'][0]['dispatches'])
        self.assertEqual(comparison[1]['issue_links'][0]['dispatches'], ['3.1-a3', '3.2-a3'])

    def test_archived_hierarchy_is_read_only(self):
        state = dict(flow='hierarchical', status='PAUSED', run_id='previous',
                     tasks={}, artifacts={}, events=[], hierarchy=dict(units=[]))
        write_json(self.controller.state_path, state)
        before = self.controller.state_path.read_bytes()
        view = self.get()
        self.assertEqual(view['flow'], 'hierarchical')
        self.assertEqual([n['id'] for n in view['nodes']][1:3], ['2.split', '2.units'])
        self.assertFalse(view['demo'])
        self.assertEqual(self.controller.state_path.read_bytes(), before)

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
        write_config(self.config, dict(read_config(self.config), max_agent_calls=19))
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
        write_config(self.config, dict(read_config(self.config), max_agent_calls=7))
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
        for path in ('/config/cli.yaml', '/config/cli.json', '/state/state.json',
                     '/api/files/../../config/cli.yaml', '/api/files/../../config/cli.json'):
            self.assertEqual(self.request(path)[0], 404)
        self.assertIn(self.request('/api/status', 'POST')[0], (405, 501))
        item = next(f for f in view['files'] if f['name'] == '共同输入基线.md')
        preview = '/api/files/' + item['id']
        self.assertIn('共同输入基线', self.get(preview)['text'])
        source = self.controller.run_dir / 'documents/共同输入基线.md'
        for link in (os.symlink, os.link):
            source.unlink()
            link(self.block / 'config/cli.yaml', source)
            self.assertEqual(self.request(preview)[0], 404)
