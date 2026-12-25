"""回路采用独立派发和历史检查点，避免将当前成果倒填到先前轮次。"""
import hashlib
import json
import unittest

import comparison
import loops
import test_server
from metrics import Metrics
from server import TASK_STEP, open_file, public_path


class ComparisonTests(unittest.TestCase):
    setUp = test_server.MonitorTests.setUp
    get = test_server.MonitorTests.get
    request = test_server.MonitorTests.request

    def service(self, read=None):
        if read is None:
            def read(path, limit):
                with open_file(self.block, path) as handle:
                    return handle.read(limit)
        return comparison.Comparisons(read, Metrics(read, TASK_STEP), public_path)

    def test_ongoing_repair_ends_at_decision_and_uses_only_its_jobs(self):
        agent = self.controller.agent_backend

        def audited(block, framework, state, task):
            task['model_audit'] = dict(source='gateway_https_responses', expected_model='test',
                                       actual_model='test', input_tokens=10, output_tokens=2,
                                       requests=1, completed=1)
            return agent(block, framework, state, task)

        self.controller.agent_backend = audited
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=1).eda
        self.assertEqual(self.get('/api/comparisons')['items'], [])
        self.controller.run(100, until_stage='2')
        self.controller.run(8)
        self.assertEqual(self.get('/api/comparisons')['items'], [])
        self.controller.run(1)
        opened, = self.get('/api/comparisons')['items']
        self.assertFalse(opened['closed'])
        self.assertIsNone(opened['files'])
        self.assertIsNone(opened['issues'])
        pending, = opened['issue_links']
        self.assertEqual(pending['origin'], 'confirmed')
        self.assertIsNone(pending['result'])
        self.assertIsNone(pending['closed'])
        self.assertIsNone(opened['after'])
        self.assertEqual(opened['usage']['total'], 12)
        self.controller.run(100)
        view = self.get('/api/comparisons')
        self.assertEqual(view['updated'], self.get()['updated'])
        row, = view['items']
        self.assertTrue(row['closed'])
        self.assertFalse(row['incomplete'])
        self.assertEqual(row['started_at'], opened['started_at'])
        self.assertEqual(row['usage']['jobs'], 4)
        self.assertEqual(row['usage']['total'], 48)
        self.assertEqual(sum(job['total'] for job in row['usage_jobs']), 48)
        link, = row['issue_links']
        self.assertEqual(link['id'], pending['id'])
        self.assertEqual(link['result'], 'verified')
        self.assertTrue(link['closed'])
        self.assertEqual(link['dispatches'], ['3.1-a2'])
        self.assertIn('修复', row['before'])
        self.assertIn('批准', row['after'])
        self.assertGreater(row['issues']['resolved'], 0)
        self.assertEqual(row['issues']['remaining'], 0)
        self.assertGreater(row['elapsed_ms'], 0)
        self.assertLess(row['elapsed_ms'], self.get('/api/metrics')['elapsed_ms'])
        self.assertIn('dut.sv', [item['name'] for item in row['files']])
        text = json.dumps(view, ensure_ascii=False)
        for secret in ('sha256', 'basis_hash', 'observations', '合成评审', 'rationale'):
            self.assertNotIn(secret, text)

    def test_missing_history_is_not_reported_as_zero_changes(self):
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=1).eda
        self.controller.run(100)

        def read(path, limit):
            if path.startswith('state/checkpoints/'):
                raise FileNotFoundError
            with open_file(self.block, path) as handle:
                return handle.read(limit)

        service = self.service(read)
        row, = service.collect(self.controller.state)['items']
        self.assertIsNone(row['issues'])
        self.assertIsNone(row['files'])
        link, = row['issue_links']
        self.assertIsNone(link['closed'])
        self.assertIsNone(link['dispatched'])
        self.assertIsNone(link['location'])
        self.assertTrue(row['incomplete'])
        self.assertIsNone(row['usage']['total'])

    def test_dual_verification_repair_links_correct_engineering_and_retest(self):
        self.backend.fail_rounds = 1
        agent = self.controller.agent_backend

        def diagnose(block, framework, state, task):
            packet, outbox = agent(block, framework, state, task)
            if task['id'] == '3.5.check' and task['attempt'] == 1:
                packet['review']['verdict'] = 'verification'
            if task['id'] == '3.2' and task.get('mode') == 'repair':
                with (outbox/'docs/验证修复记录.md').open('a') as report:
                    report.write(task['issue_id'] + ' 修正检查时机\n')
            return packet, outbox

        self.controller.agent_backend = diagnose
        self.controller.run(100, flow='dual')
        row, = self.get('/api/comparisons')['items']
        self.assertEqual(row['usage']['jobs'], 2)
        self.assertEqual((row['before'], row['after']), ('要求验证修复', '验收门槛已满足'))
        self.assertNotIn('通过票', json.dumps(row, ensure_ascii=False))
        self.assertEqual([f['path'] for f in row['files'] if f['path'].startswith('engineering/')],
                         ['engineering/verification/dut.sv'])
        self.assertIn('执行结果报告.md', [f['name'] for f in row['files']])
        link, = row['issue_links']
        self.assertEqual(link['dispatches'], ['3.2-a2'])
        self.assertTrue(link['closed'])
        self.assertEqual(link['records'][0]['name'], '验证修复记录.md')
        self.assertIn('修正检查时机', link['records'][0]['text'])

    def test_dual_recheck_keeps_all_pending_diagnoses(self):
        a, b = ['ISSUE-' + x*16 for x in 'ab']
        events = [dict(at='2', event='task_started:3.5.check')]
        initial = dict(stage='3.5', at='1', action='supplement', recheck=True, issue_decisions=[
            dict(issue_id=a, status='disputed', diagnosis={}),
            dict(issue_id=b, status='confirmed', diagnosis=dict(rationale='private'))])
        loop, = loops.traces(dict(flow='dual', events=events, decisions=[initial]))
        links = self.service()._issue_links(loop, {}, [], None, None, None, None, [])
        self.assertEqual(comparison._reason(loop, dual=True), '2 项问题待复核')
        self.assertEqual([link['id'] for link in links], [a, b])
        self.assertEqual([link['origin'] for link in links], ['disputed', 'confirmed'])
        self.assertNotIn('private', json.dumps(links))

    def test_repeated_repair_does_not_reuse_final_results(self):
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=2).eda
        self.controller.run(100)
        first, second = self.get('/api/comparisons')['items']
        self.assertIn('修复', first['after'])
        self.assertIn('批准', second['after'])
        self.assertLess(first['finished_at'], second['started_at'])
        self.assertEqual(first['issues']['remaining'], second['issues']['before'])
        self.assertEqual(first['usage']['jobs'], 4)
        self.assertEqual(second['usage']['jobs'], 4)
        service = self.service()
        state = self.controller.state
        for ordinal, item in enumerate((first, second), 1):
            file = next(f for f in item['files'] if f['name'] == 'dut.sv')
            self.assertEqual(set(file), {'name', 'change', 'id', 'path'})
            self.assertEqual(file['path'], 'engineering/design/dut.sv')
            self.assertRegex(file['id'], r'^[a-f0-9]{64}$')
            pair = service.versions(state, file['id'])
            self.assertEqual(pair['path'], 'engineering/design/dut.sv')
            self.assertEqual(pair['round'], ordinal)
            self.assertIn(f'task 3.1 attempt {ordinal}\n', pair['before'])
            self.assertIn(f'task 3.1 attempt {ordinal+1}\n', pair['after'])
        added = next(f for f in first['files'] if f['change'] == '新增')
        pair = service.versions(state, added['id'])
        self.assertIsNone(pair['before'])
        self.assertTrue(pair['after'])

    def test_corrupted_history_cannot_be_replaced_with_current_file(self):
        self.controller.eda_backend = test_server.SyntheticBackend(fail_rounds=1).eda
        self.controller.run(100)
        state = self.controller.state
        service = self.service()
        loop, = service.collect(state)['items']
        file = next(f for f in loop['files'] if f['name'] == 'dut.sv')
        pair = service.versions(state, file['id'])
        digest = hashlib.sha256(pair['before'].encode()).hexdigest()
        path = self.block / 'history' / 'objects' / 'sha256' / digest[:2] / digest
        # 无论是原对象摘要、历史路径还是当前预览 ID，都不能充当本轮差异 ID。
        for invalid in (digest, str(path), '0'*64, self.get()['files'][0]['id']):
            with self.assertRaises(FileNotFoundError):
                service.versions(state, invalid)
        path.chmod(0o600)
        path.write_bytes(b'private-content')
        with self.assertRaisesRegex(ValueError, '变更前文件校验失败'):
            service.versions(state, file['id'])
        moved = path.rename(path.with_suffix('.bak'))
        with self.assertRaisesRegex(ValueError, '缺失'):
            service.versions(state, file['id'])
        path.symlink_to(moved)
        with self.assertRaisesRegex(ValueError, '不可读取'):
            service.versions(state, file['id'])

    def test_parallel_panel_recheck_has_its_own_dispatches(self):
        state = dict(events=[dict(at=str(i), event='task_started:' + name) for i, name in
                             [(1, '2.1'), (3, '2.5.r1'), (4, '2.5'), (6, '2.2'), (7, '2.3.request')]],
                     decisions=[dict(at='0', stage='2.4', action='revise', verdict='revise_design_plan'),
                                dict(at='2', stage='2.5', action='supplement', recheck=True),
                                dict(at='5', stage='2.5', action='revise', verdict='revise_verification_plan')])
        revise, recheck = loops.traces(state)
        self.assertEqual(revise.starts, [1, 4, 5])
        self.assertEqual(recheck.starts, [2, 3])

    def test_additions_and_closures_are_not_netted(self):
        self.assertEqual(comparison._issue_delta({'a': False}, {'a': True, 'b': False}),
                         dict(before=1, added=1, resolved=1, remaining=1))
        self.assertIsNone(comparison._issue_delta({'a': False}, {}))

    def test_overlapping_rounds_share_job_keys_and_preserve_missing_measurements(self):
        shared = ('2.5.r1', 'now')
        tasks = {shared: dict(agent=True, input=11, output=2, partial=False, source='gateway')}
        first = comparison._usage_jobs([9], [shared], tasks)
        second = comparison._usage_jobs([9, 12], [shared, ('2.5.r2', 'later')], tasks)
        jobs = {j['key']: j for j in first + second}
        self.assertEqual(sum(j['total'] or 0 for j in jobs.values()), 13)
        self.assertEqual(jobs[12], dict(key=12, total=None, partial=True))

    def test_recheck_excludes_locked_items_and_unrelated_ledger_changes(self):
        a, b, c, other = ['ISSUE-' + x*16 for x in 'abcd']
        events = [dict(at='2', event='task_started:2.5.r1')]
        initial = dict(stage='2.5', at='1', action='supplement', recheck=True, issue_decisions=[
            dict(issue_id=a, status='disputed'), dict(issue_id=b, status='confirmed')])
        final = dict(stage='2.5', at='3', action='advance', issue_decisions=[
            dict(issue_id=a, status='rejected'), dict(issue_id=b, status='confirmed', carried=True),
            dict(issue_id=c, status='disputed'), dict(issue_id='private title', status='confirmed')])
        loop, = loops.traces(dict(events=events, decisions=[initial, final]))
        links = self.service()._issue_links(loop, {}, [], {a: False, b: False},
                                            {a: True, b: False, c: False, other: False}, None, None, [])
        self.assertEqual([item['id'] for item in links], [a, c])
        self.assertTrue(links[0]['closed'])
        self.assertEqual(links[0]['origin'], 'disputed')
        self.assertTrue(links[1]['added'])
        self.assertIsNone(links[1]['origin'])

    def test_location_requires_original_version_and_records_match_exact_new_lines(self):
        key, other = 'ISSUE-'+'a'*16, 'ISSUE-'+'b'*16
        task = '3.2'
        loc = dict(path='engineering/verification/tb.sv', line=1, column=1)
        row = dict(issue_id=key, status='confirmed', target=dict(location=loc))
        origin = dict(stage='3.5', at='1', action='repair', verdict='verification', issue_decisions=[row])
        loop, = loops.traces(dict(events=[dict(at='2', event='task_started:3.2')], decisions=[origin]))
        dispatch = comparison._dispatch(dict(tasks={task: dict(attempt=3, issue_id=other)},
                                               issues={key: dict(dispatches=['3.2-a3'])}), 'task_started:3.2')
        old = (key+' 已有内容\n').encode()
        new = old + (key+'0 无关\n'+key+' 修复\n').encode()
        before, after = hashlib.sha256(old).hexdigest(), hashlib.sha256(new).hexdigest()
        objects = {before: old, after: new}
        service = self.service(lambda path, limit: objects[path.split('/')[-1]])
        record = 'documents/验证修复记录.md'
        paths = [loc['path'], record, 'documents/其他.md']
        changes = comparison._changes('run', 1, {k: (task, before) for k in paths},
                                      {k: (task, after) for k in paths}, {task})
        first = {('3.5', key): (origin, row)}

        def link(digest):
            def snapshot(_):
                return {loc['path']: (task, digest)}, {}, dispatch
            result, = service._issue_links(loop, first, changes, None, None, snapshot,
                                            lambda _: 1, [(task, '2')])
            return result

        result = link(before)
        self.assertEqual(result['dispatches'], ['3.2-a3'])
        self.assertEqual(result['location'], dict(id=changes[0][0]['id'], line=1, column=1))
        self.assertEqual(result['records'], [dict(id=next(r[0]['id'] for r in changes if r[1] == record),
                                                   name='验证修复记录.md', line=3, text=key+' 修复')])
        self.assertIsNone(link(after)['location'])
        loc['line'] = 2
        self.assertIsNone(link(before)['location'])
        loc['line'] = 1
        objects[after] = b'corrupted'
        self.assertEqual(link(before)['records'], [])
        objects[before] = b'corrupted'
        self.assertIsNone(link(before)['location'])


class VersionTests(unittest.TestCase):
    def test_deleted_file_and_unlisted_paths(self):
        # 合成完整的历史对象和引用链。空文件仍有原文，移除后才是 None。
        store = {}
        def put(raw):
            digest = hashlib.sha256(raw).hexdigest()
            store[f'history/objects/sha256/{digest[:2]}/{digest}'] = raw
            return digest

        def read(path, limit):
            return store[path][:limit]

        events = [dict(at=at, event=name) for at, name in [
            ('1', 'task_started:3.5'), ('3', 'task_started:3.1'), ('4', 'task_started:3.5'),
            ('6', 'task_boundary:3.5')]]
        state = dict(events=events, run_id='run-A', decisions=[
            dict(at='2', stage='3.5', action='repair', verdict='design'),
            dict(at='5', stage='3.5', action='advance')])
        old = dict(task_id='3.1', sha256=put(b''))
        files = {'engineering/design/empty.sv': old, 'engineering/design/../secret.sv': old,
                 'state/secret.json': old}
        for index, entries in [(1, files), (4, {})]:
            payload = dict(run_id='run-A', events=events[:index], artifacts=entries)
            key = put(json.dumps(payload).encode())
            store[f'state/checkpoints/{index:08d}.json'] = json.dumps(dict(run_id='run-A', state_hash=key)).encode()
        service = comparison.Comparisons(read, None, public_path)
        valid = {'engineering/design/empty.sv': ('3.1', old['sha256'])}
        def removal_id(run='run-A', ordinal=1, paths=valid):
            row, = comparison._changes(run, ordinal, paths, {}, {'3.1'})
            return row[0]['id']
        file_id = removal_id()
        self.assertEqual(service.versions(state, file_id),
                         dict(round=1, name='empty.sv', path='engineering/design/empty.sv',
                              change='移除', before='', after=None))
        for invalid in (removal_id('run-B'), removal_id(ordinal=2),
                        removal_id(paths={'state/secret.json': ('3.1', old['sha256'])})):
            with self.assertRaises(FileNotFoundError):
                service.versions(state, invalid)
        store['state/checkpoints/00000001.json'] = b'{}'
        with self.assertRaises(FileNotFoundError):
            service.versions(state, file_id)

    def test_complete_text_only_and_size_boundary(self):
        for raw, error in [(b'ab\x00cd', 'UTF-8'), (b'ab\xffcd', 'UTF-8'),
                           (b'a' * (comparison.VERSION_LIMIT + 1), '2 MiB'),
                           (b'a' * comparison.VERSION_LIMIT, None), ('一\r\n二'.encode(), None)]:
            with self.subTest(length=len(raw), error=error):
                service = comparison.Comparisons(lambda path, limit: raw[:limit], None, public_path)
                digest = hashlib.sha256(raw).hexdigest()
                if error:
                    with self.assertRaisesRegex(ValueError, error):
                        service._text(digest, '变更后')
                else:
                    self.assertEqual(service._text(digest, '变更后').encode(), raw)
