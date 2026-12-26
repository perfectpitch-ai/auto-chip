"""检查按真实预留次数和任务版本聚合的耗时、模型用量。"""
from datetime import datetime, timezone
import json
import unittest

from metrics import Metrics, _plan_elapsed, dual_actor
import test_server
from stages import plan_checks, stage2_plan


class TimelineTests(unittest.TestCase):
    def test_dual_actors_share_alignment_and_only_verification_diagnoses(self):
        calls = [('1', 0, 1), ('2.1', 1, 4), ('2.2', 2, 5), ('2.3.request', 5, 6),
                 ('2.3.offer', 6, 7), ('2.3.confirm', 7, 8), ('3.1', 8, 9), ('3.2', 8, 9),
                 ('3.3', 9, 10), ('3.4', 10, 11), ('3.5.check', 11, 12), ('3.5', 12, 13), ('4', 13, 14)]
        tasks, events = {}, [(0, 'run_started')]
        audit = dict(source='gateway_https_responses', requests=1, completed=1, input_tokens=2, output_tokens=4)
        for key, start, end in calls:
            tasks[key] = dict(status='DONE', attempt=1, model_audit=audit)
            events.append((start, 'task_started:' + key))
            if key not in ('3.3', '3.4', '3.5', '4'):
                events.append((start, 'agent_budget_reserved:' + key))
            events.append((end, 'task_boundary:' + key))
        state = dict(run_id='test', flow='dual', status='COMPLETE', tasks=tasks,
                     events=[dict(event=name, at=f'2026-01-01T00:00:{second:02d}Z')
                             for second, name in sorted(events, key=lambda event: event[0])])
        data = Metrics(None, test_server.server.TASK_STEP).collect(state)
        self.assertEqual(data['flow'], 'dual')
        self.assertEqual([s['id'] for s in data['stages']], ['1', '23', '4'])
        merged = data['stages'][1]
        self.assertEqual(merged['active_ms'], 12000)
        steps = {s['id']: [(t['task'], t['actor']) for t in s['tasks']] for s in merged['steps']}
        self.assertEqual(list(steps), ['2.1', '2.2', '2.3', '3.1', '3.2', '3.3', '3.4', '3.5'])
        self.assertEqual(steps['2.3'], [('2.3.request', 'verification'), ('2.3.offer', 'design'),
                                      ('2.3.confirm', 'verification')])
        self.assertEqual(steps['3.5'], [('3.5.check', 'verification'), ('3.5', 'scheduler')])
        self.assertEqual(steps['3.4'], [('3.4', 'eda')])
        self.assertIsNone(dual_actor('3.5.r1'))
        self.assertEqual({item['actor']: (item['active_ms'], item['usage']['jobs'], item['usage']['total'])
                          for item in data['actors']},
                         {'design': (5000, 3, 18), 'verification': (7000, 5, 30), 'input_check': (1000, 1, 6)})

    def test_dual_untimed_call_keeps_role_without_inventing_duration(self):
        state = dict(run_id='test', flow='dual', status='PAUSED', tasks={'3.5.check': dict(status='DONE')},
                     events=[dict(event=name) for name in ('run_started', 'task_started:3.5.check',
                             'agent_budget_reserved:3.5.check', 'task_boundary:3.5.check')])
        data = Metrics(None, {'3.5.check': '3.5'}).collect(state)
        self.assertTrue(data['timing_incomplete'])
        self.assertIsNone(data['elapsed_ms'])
        self.assertIsNone(data['active_ms'])
        row, = data['stages'][1]['steps'][0]['tasks']
        self.assertTrue(row['agent'])
        self.assertEqual(row['actor'], 'verification')
        self.assertTrue(all(row[k] is None for k in ('started_at', 'finished_at', 'active_ms', 'offset_ms')))
        self.assertEqual(data['usage']['jobs'], 1)

    def test_frozen_duration_uses_latest_baseline_and_includes_waits(self):
        state = dict(tasks={'2.6': dict(status='DONE', outcome='COMPLETE', frozen={'design':'hash'})},
                     events=[dict(event=name, at=f'2026-01-01T00:00:{second:02d}Z',
                                  input_changed=name=='human_resolution')
                             for second, name in [(1, 'task_started:2.1'), (3, 'human_resolution'),
                                                  (5, 'task_started:2.2'), (6, 'task_started:2.1'),
                                                  (9, 'task_boundary:2.6'), (10, 'paused'), (20, 'resumed'),
                                                  (24, 'task_started:2.6'), (25, 'task_boundary:2.6'),
                                                  (40, 'task_started:3.1')]])
        self.assertEqual(_plan_elapsed(state), 20000)
        state['tasks']['2.6'].pop('frozen')
        self.assertIsNone(_plan_elapsed(state))
        state['tasks'].clear()
        self.assertIsNone(_plan_elapsed(state))

    def test_parallel_review_overlap_and_draining_after_human_required(self):
        def event(second, name):
            return dict(at=f'2026-01-01T00:00:{second:02d}Z', event=name)

        steps = {'2.4.r1': '2.4', '2.4.r2': '2.4', '2.5.r1': '2.5'}
        state = dict(run_id='test', status='NEEDS_HUMAN',
                     tasks={k: dict(status='DONE', attempt=1) for k in steps},
                     events=[event(0, 'run_started')])
        metrics = Metrics(None, {**steps, '2.3.judge': '2.3.judge', '2.6': '2.6'})
        for start, task in enumerate(steps, 1):
            state['events'].extend([event(start, 'task_started:' + task),
                                    event(start, 'agent_budget_reserved:' + task)])
        state['events'].extend([event(4, 'task_boundary:2.4.r1'), event(5, 'task_boundary:2.4.r2'),
                                event(6, 'human_required')])
        state['tasks']['2.5.r1']['status'] = 'RUNNING'
        data = metrics.collect(state, datetime(2026, 1, 1, 0, 0, 7, tzinfo=timezone.utc))
        plans = data['stages'][1]
        self.assertEqual([s['id'] for s in plans['steps']], ['2.4', '2.5'])  # 旧版无判断和终检
        self.assertEqual((plans['active_ms'], plans['review_overlap_ms']), (6000, 2000))
        self.assertTrue(plans['steps'][1]['tasks'][0]['running'])
        state['events'].append(event(8, 'task_boundary:2.5.r1'))
        state['tasks']['2.5.r1']['status'] = 'DONE'
        data = metrics.collect(state)
        self.assertEqual((data['elapsed_ms'], data['active_ms']), (8000, 7000))
        self.assertFalse(data['timing_incomplete'])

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

    def job(self, task, attempt, model, inputs, outputs, source='gateway_https_responses'):
        audit = dict(source=source, actual_model=model, requested_model=model,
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

    def test_collab_skipped_debug_keeps_first_call_and_usage(self):
        self.backend.fail_rounds = 1
        result = self.controller.run(100, flow='collab')
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['tasks']['3.5.debug'], 'SKIPPED')
        self.assertEqual(self.controller.state['tasks']['3.5.debug']['attempt'], 2)
        self.job('3.5.debug', 1, 'debug-model', 100, 17)
        self.job('3.5.debug', 2, 'never-started', 999, 999)
        self.job('3.5.audit', 1, 'never-started', 999, 999)
        self.job('3.5.audit', 2, 'audit-model', 27, 13)
        calls = self.get('/api/interactions')['items']
        self.assertEqual([r['id'] for r in calls if r['task'] == '3.5.debug'], ['3.5.debug-a1'])
        self.assertEqual([r['id'] for r in calls if r['task'] == '3.5.audit'], ['3.5.audit-a2'])
        data = self.get('/api/metrics')
        for key, who, attempt, model, total in [('3.5.debug', 'debug', 1, 'debug-model', 117),
                                                ('3.5.audit', 'auditor', 2, 'audit-model', 40)]:
            step, = [s for s in data['stages'][1]['steps'] if s['id'] == key]
            row, = step['tasks']
            self.assertEqual((row['attempt'], row['model'], row['actor']), (attempt, model, who))
            actor, = [r for r in data['actors'] if r['actor'] == who]
            for level in (step, actor):
                usage = level['usage']
                self.assertEqual((usage['jobs'], usage['reported'], usage['total']), (1, 1, total))
        self.assertEqual(data['usage']['total'], 157)

    def test_budget_blocked_review_seats_are_not_agent_calls(self):
        config = test_server.read_config(self.config)
        test_server.write_config(self.config, dict(config, max_agent_calls=8))
        result = self.controller.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.job('2.4.r1', 1, 'm1', 25, 5)
        self.job('2.4.r3', 1, 'unreserved', 999, 999)
        usage = self.get('/api/metrics')['usage']
        self.assertEqual((usage['jobs'], usage['reported'], usage['total']), (8, 1, 30))

    def test_audit_return_and_single_side_review_keep_actual_attempts(self):
        original = self.controller.agent_backend

        def agent(block, framework, state, task):
            packet, outbox = original(block, framework, state, task)
            key = task['id']
            if key == plan_checks.AUDIT and task['attempt'] == 1:
                finding = dict(side='verification', requirement_id='SPEC-001', symptom='reset_error',
                               path=stage2_plan.VP, line=1, detail='未涵盖复位清零')
                test_server.write_json(outbox / plan_checks.OUTPUTS[key],
                                       dict(action='revise', scope='verification', findings=[finding],
                                            reason='补回验证场景'))
            elif key == plan_checks.JUDGE and task['attempt'] == 2:
                test_server.write_json(outbox / plan_checks.OUTPUTS[key],
                                       dict(action='review', scope='verification', findings=[],
                                            reason='只复核验证变更'))
            if task['attempt'] == 2 and stage2_plan.VP in task['outputs']:
                with (outbox / stage2_plan.VP).open('a') as fp:
                    fp.write('SPEC-001 补回复位场景。')
            return packet, outbox

        self.controller.agent_backend = agent
        result = self.controller.run(100, until_stage='2')
        self.assertEqual(result['tasks']['2.6'], 'DONE', result['wait'])
        self.job('2.6', 1, 'first', 10, 1)
        self.job('2.6', 2, 'second', 20, 2)
        self.job('2.4.r1', 2, 'reused', 999, 999)
        self.job('2.4.r1', 1, 'chat', 30, 3, source='gateway_https_chat_completions')
        data = self.get('/api/metrics')
        steps = {s['id']: s for s in data['stages'][1]['steps']}
        self.assertGreaterEqual(data['stages'][1]['plan_elapsed_ms'], data['stages'][1]['active_ms'])
        self.assertFalse(data['timing_incomplete'])
        self.assertEqual(data['usage']['jobs'], result['counters']['agent_calls'])
        self.assertEqual(data['usage']['total'], 66)
        self.assertEqual(steps['2.3']['usage']['jobs'], 6)
        for key in ('2.3.judge', '2.6'):
            self.assertEqual([t['attempt'] for t in steps[key]['tasks']], [1, 2])
        self.assertTrue(steps['2.4']['reused'])
        self.assertEqual([t['attempt'] for t in steps['2.4']['tasks']], [1] * 4)
        self.assertEqual(steps['2.4']['usage']['jobs'], 3)
        self.assertFalse(steps['2.5']['reused'])
        self.assertEqual(steps['2.5']['usage']['jobs'], 6)
