"""检查按真实预留次数和任务版本聚合的耗时、模型用量。"""
from datetime import datetime, timezone
import json
import unittest

from metrics import Metrics
import test_server


class TimelineTests(unittest.TestCase):
    def test_overlap_pause_and_live_timing(self):
        def instant(second):
            return datetime(2026, 1, 1, 0, 0, second, tzinfo=timezone.utc)

        def event(second, name):
            return dict(at=instant(second).isoformat(), event=name)

        keys = ('2.1', '2.2', '3.1')
        metrics = Metrics(None, {k: k for k in keys})
        state = dict(run_id='test', status='PAUSED', tasks={k: dict(status='DONE', attempt=1) for k in keys},
                     events=[event(0, 'run_started'), event(1, 'task_started:2.1'), event(2, 'task_started:2.2'),
                             event(5, 'task_boundary:2.1'), event(6, 'task_boundary:2.2'), event(7, 'paused')])
        data = metrics.collect(state, instant(15))
        self.assertEqual((data['elapsed_ms'], data['active_ms']), (7000, 5000))
        self.assertEqual([s['active_ms'] for s in data['stages'][1]['steps']], [4000, 4000])
        state['events'].extend([event(12, 'resumed'), event(13, 'task_started:3.1')])
        state['status'] = state['tasks']['3.1']['status'] = 'RUNNING'
        data = metrics.collect(state, instant(15))
        self.assertEqual((data['elapsed_ms'], data['active_ms']), (15000, 7000))
        self.assertEqual([s['active_ms'] for s in data['stages']], [None, 5000, 2000, None])
        task = data['stages'][2]['steps'][0]['tasks'][0]
        self.assertTrue(task['running'])
        self.assertIsNone(task['finished_at'])
        self.assertFalse(data['timing_incomplete'])
        state['events'].extend([event(16, 'human_required'), event(22, 'resumed'), event(23, 'task_boundary:3.1')])
        state['status'], state['tasks']['3.1']['status'] = 'READY', 'DONE'
        data = metrics.collect(state, instant(30))
        self.assertEqual((data['elapsed_ms'], data['active_ms']), (23000, 8000))
        self.assertTrue(data['timing_incomplete'])


class MetricsTests(unittest.TestCase):
    setUp = test_server.MonitorTests.setUp
    request = test_server.MonitorTests.request
    get = test_server.MonitorTests.get

    def job(self, task, attempt, model, inputs, outputs):
        audit = dict(source='gateway_https_responses', actual_model=model, requested_model=model,
                     expected_model=model, requests=1, completed=1,
                     input_tokens=inputs, output_tokens=outputs)
        run = self.controller.state['run_id']
        path = self.block / 'state/jobs/agent' / f'{run}-{task}-{attempt}.json'
        test_server.write_json(path, dict(state='EXITED', runtime='singularity', exit_code=0,
                                          model_audit=audit, request='private-job-request'))
        return audit

    def test_unobserved_tokens_are_not_zero(self):
        data = self.get('/api/metrics')
        self.assertIsNone(data['run_id'])
        self.assertEqual(data['usage']['jobs'], 0)
        self.controller.run(3)
        usage = self.get('/api/metrics')['usage']
        self.assertEqual((usage['jobs'], usage['reported']), (3, 0))
        for key in ('input', 'output', 'total'):
            self.assertIsNone(usage[key])

    def test_partial_gateway_and_direct_cli_are_distinct(self):
        result = self.controller.run(3)
        self.job('1', 1, 'partial', 123, None)
        jobs = self.block / 'state/jobs/agent'
        audit = self.job('2.1', 1, 'unverified', 12, 7)
        path = jobs / (result['run_id'] + '-2.1-1.json')
        test_server.write_json(path, dict(state='EXITED', model_audit=dict(audit, requests=2)))
        cli = jobs / (result['run_id'] + '-2.2-1.json')
        test_server.write_json(cli, dict(state='EXITED', runtime='docker',
                                         started_at='2026-01-01T12:34:54Z', finished_at='2026-01-01T12:34:56Z'))
        event = dict(type='turn.completed', usage=dict(input_tokens=999, output_tokens=66, secret='private-log'))
        cli.with_suffix('.stdout').write_text(json.dumps(event) + '\n')
        data = self.get('/api/metrics')
        usage = data['usage']
        self.assertTrue(usage['partial'])
        self.assertEqual((usage['total'], usage['output'], usage['cli'], usage['reported']), (142, 7, 1, 0))
        self.assertEqual({m['model'] for m in data['models']}, {None, 'partial'})
        row = data['stages'][1]['steps'][1]['tasks'][0]
        self.assertEqual((row['source'], row['cli_input'], row['cli_output'], row['job_ms']), ('cli', 999, 66, 2000))
        self.assertNotIn('private-log', json.dumps(data))

    def test_repair_counts_both_attempts_once_across_job_and_submission(self):
        agent = self.controller.agent_backend

        def audited(block, framework, state, task):
            if task['id'] == '3.1':
                attempt = task['attempt']
                task['model_audit'] = self.job('3.1', attempt, 'm' + str(attempt),
                                               100 * attempt, 17 if attempt == 1 else 0)
            return agent(block, framework, state, task)

        self.controller.agent_backend = audited
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=1).eda
        result = self.controller.run(100)
        self.job('3.1', 3, 'never-started', 999, 999)
        data = self.get('/api/metrics')
        self.assertEqual(data['run_id'], result['run_id'])
        self.assertGreater(data['active_ms'], 0)
        self.assertLessEqual(data['active_ms'], data['elapsed_ms'])
        self.assertEqual(data['usage']['jobs'], result['counters']['agent_calls'])
        stages = {s['id']: s for s in data['stages']}
        self.assertEqual(set(stages), {'1', '2', '3', '4'})
        design, = [s for s in stages['3']['steps'] if s['id'] == '3.1']
        self.assertCountEqual([(t['task'], t['attempt']) for t in design['tasks']],
                              [('3.1', 1), ('3.1', 2)])
        decision = stages['3']['steps'][-1]
        self.assertEqual([t['attempt'] for t in decision['tasks'] if t['task'] == '3.5'], [1, 2])
        self.assertEqual(design['usage']['jobs'], 2)
        for level in (data, stages['3'], design):
            usage = level['usage']
            self.assertEqual((usage['input'], usage['output'], usage['total'], usage['reported']),
                             (300, 17, 317, 2))
        models = {m['model']: m['usage'] for m in data['models']}
        self.assertEqual((models['m1']['total'], models['m2']['total']), (117, 200))
        self.assertEqual(models['m2']['output'], 0)
        text = json.dumps(data, ensure_ascii=False)
        for marker in ('never-started', 'private-job-request', '合成评审，仅验证流程控制', 'basis_hash'):
            self.assertNotIn(marker, text)

    def test_budget_blocked_review_seats_are_not_agent_calls(self):
        config = test_server.read_json(self.config)
        test_server.write_json(self.config, dict(config, max_agent_calls=7))
        result = self.controller.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.job('2.4.r1', 1, 'm1', 25, 5)
        self.job('2.4.r3', 1, 'unreserved', 999, 999)
        usage = self.get('/api/metrics')['usage']
        self.assertEqual((usage['jobs'], usage['reported'], usage['total']), (7, 1, 30))
