"""运行中的工具数据暂计、重复检查和跨种子覆盖率。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import server
from verification import metrics


class VerificationProgressTests(unittest.TestCase):
    def setUp(self):
        self.spec = {
            'required_checks': ['A', 'B'],
            'regression_matrix': [{'config': 'default', 'seeds': [7]}],
            'coverage_targets': [
                {'id': 'line', 'kind': 'code', 'config': 'default'},
                {'id': 'group', 'kind': 'functional', 'config': 'default'}],
        }
        self.task = dict(status='RUNNING', attempt=2)
        self.state = dict(tasks={'3.4': self.task}, status='RUNNING', run_id='run-test',
                          baseline={}, artifacts={})
        self.work = 'workspaces/eda/run-test/3.4-a2/simulate-default-7/work'

    def test_current_attempt_and_complete_markers_only(self):
        files = {self.work + '/vcs/simulate.log':
                 b'HARNESS_RUN default 7\nHARNESS_CHECK A PASS\nHARNESS_CHECK A PASS\n'
                 b'HARNESS_CHECK OTHER PASS\nHARNESS_CHECK B FAIL'}
        def read(path, limit):
            self.assertIn('3.4-a2/', path)
            return files.get(path, b'')[:limit]
        def progress():
            return metrics(self.state, self.spec, read).get('3.4', {})
        self.assertIn('已测 1/2', progress()['summary'])
        self.assertIn('通过数待确认', progress()['detail'])
        files[self.work + '/vcs/simulate.log'] += b'\n'
        self.assertIn('已测 2/2', progress()['summary'])
        files[self.work + '/vcs/simulate.log'] = b'HARNESS_RUN default 8\nHARNESS_CHECK A PASS\n'
        self.assertEqual(progress(), {})

    def test_large_live_log_and_invalidated_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            block = Path(tmp)
            matrix = block / 'runs/run-test/documents/acceptance.json'
            matrix.parent.mkdir(parents=True)
            matrix.write_text(json.dumps(self.spec))
            self.state['artifacts']['contracts/acceptance.json'] = dict(
                sha256=hashlib.sha256(matrix.read_bytes()).hexdigest(), task_id='system', attempt=0)
            self.task.update(kind='eda', deps=[])
            (block / 'state').mkdir()
            (block / 'state/state.json').write_text(json.dumps(self.state))
            log = block / self.work / 'vcs/simulate.log'
            log.parent.mkdir(parents=True)
            log.write_bytes(b'HARNESS_RUN default 7\n' + b'stimulus\n' * 130000 +
                            b'HARNESS_CHECK A PASS\n')
            def summary():
                return next(n['progress']['summary'] for n in server.snapshot(block)['nodes']
                            if n['id'] == '3.4')
            self.assertIn('已测 1/2', summary())
            matrix.write_text('{}')
            self.assertNotIn('1/2', summary())

    def test_multiple_seeds_require_complete_results_and_keep_real_zero(self):
        reports = []
        self.task.update(status='DONE', result={'reports': reports})
        self.state['additional_seeds'] = {'default': [11]}
        def add(seed, value):
            reports.append(dict(tool='simulate', result=dict(
                config='default', seed=seed, status='PASS',
                checks=[dict(id=k, status='PASS') for k in ('A', 'B')])))
            reports.append(dict(tool='coverage', result=dict(
                config='default', seed=seed, status='PASS',
                coverage=[dict(point, value=v) for point, v in
                          zip(self.spec['coverage_targets'], value)])))
        def summary():
            return metrics(self.state, self.spec, None)['3.4']['summary']
        add(7, [100, 95])
        self.assertIn('上报 2/4', summary())
        self.assertIn('功能 —', summary())
        add(11, [87.5, 0])
        self.assertEqual(summary(), '已测 2/2 · 功能 0% · 代码 87.5%')
