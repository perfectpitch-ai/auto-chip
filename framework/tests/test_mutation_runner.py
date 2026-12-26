"""Exercise the real VCS adapter, slots and worker with offline process fixtures."""
import json
from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FRAMEWORK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FRAMEWORK))
sys.path.insert(0, str(FRAMEWORK / 'tests'))
import test_execution_matrix as fixtures
from adapters import vcs_adapter as vcs
from capabilities import artifacts as a
from capabilities.eda import eda_runner as eda, mutation_runner as runner
from plugins import runtime_worker as worker
from contracts import validate
from engine import driver


# Run the actual Base server, SDK and worker in separate processes. Only the
# container boundary is simulated, using the same adapter and frozen bundle.
WORKER = """
import json,sys
from unittest.mock import patch
sys.path.insert(0, 'tests')
from test_execution_matrix import ExecutionMatrixTests
from plugins.runtime_worker import dispatch
fixture = ExecutionMatrixTests()
fixture.jobs = []
fixture.case = 'mismatch'
with patch('capabilities.eda.eda_runner.execute', fixture.execute):
    print(json.dumps(dispatch('eda', json.load(sys.stdin))))
"""


class MutationTests(unittest.TestCase):
    def setUp(self):
        # Same workspaces, adapter, receipts and store as a real 3.4 matrix.
        f = self.f = fixtures.ExecutionMatrixTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.block, self.state = f.root, f.state
        self.state.update(epoch=1, flow='collab')
        self.task = dict(id='3.mutation', kind='eda', attempt=1, status='RUNNING', basis_hash='b' * 64,
                         sources=['engineering:*', 'contracts/mutants.json', 'contracts/acceptance.json',
                                  'evidence/regression.json'])
        self.state['tasks'] = {self.task['id']: self.task}
        self.rtl = 'engineering/design/dut.sv'
        self.tb = 'engineering/verification/tb.sv'
        self.original = 'module dut(input a,b, output y);\n  assign y = a & b;\nendmodule\n'
        f.put(self.rtl, self.original)
        self.mutant = dict(id='M001', path=self.rtl, line=2, before='a & b', after='a | b',
                           scenario_id='SC-001', requirement_id='SPEC-001', check_id='CHK', fault='与变为或')
        self.requests = []
        self.legacy = False

    def baseline(self, *mutants):
        self.f.put('contracts/mutants.json', dict(mutants=list(mutants) or [self.mutant]))
        if self.legacy:
            self.f.spec.pop('regression_matrix')
            self.f.spec['coverage_targets'] = self.f.spec['coverage_targets'][:2]
            self.f.put('contracts/acceptance.json', self.f.spec)
            self.f.put('engineering/verification/vcs.json',
                       dict(self.f.load('engineering/verification/vcs.json'), seed=81))
        self.fixture = self.f.fake_process
        self.f.fake_process = self.process
        self.case = 'baseline'
        result = self.f.stage('3.4')
        self.assertEqual(result['status'], 'PASS', result)
        self.count = len(self.f.jobs)
        a.write_json(self.block / 'state/state.json', self.state)

    def process(self, argv, cwd, stdout, **kwargs):
        if argv[0] == 'vcs':
            self.f.case = 'compile' if self.case == 'compile' else ''
            return self.fixture(argv, cwd, stdout, **kwargs)
        if argv[0] == 'urg':
            if not self.legacy:
                return self.fixture(argv, cwd, stdout, **kwargs)
            (cwd / 'urgReport').mkdir()
            (cwd / 'urgReport/dashboard.txt').write_text('Total Coverage Summary\nLINE GROUP\n97 99\n')
            stdout.write(b'reported')
            return subprocess.CompletedProcess(argv, 0)
        self.assertEqual(argv[0], './simv')
        if self.case == 'baseline' and not self.legacy:
            return self.fixture(argv, cwd, stdout, **kwargs)
        if self.legacy:
            self.assertIn('+ntb_random_seed=81', argv)
            self.assertNotIn('+HARNESS_SEED=81', argv)
        else:
            self.assertIn('+HARNESS_CONFIG=default', argv)
            self.assertIn('+HARNESS_SEED=1', argv)
            stdout.write(b'HARNESS_RUN default 1\nHARNESS_STIMULUS ' +
                         (b'b\n' if self.case == 'diverged' else b'0a\n'))
        (cwd / 'simv.vdb/db').write_text('run')
        if self.case == 'timeout':
            raise subprocess.TimeoutExpired(argv, 30)
        stdout.write(b'HARNESS_SCENARIO SC-001 CHK 1\n')
        if self.case == 'baseline' or (self.case == 'mixed' and 'a ^ b' in (cwd / 'src_0000.sv').read_text()):
            stdout.write(b'HARNESS_CHECK CHK PASS\nHARNESS_DONE simulate\n')
            return subprocess.CompletedProcess(argv, 0)
        if self.case != 'missing_fail':
            stdout.write(b'HARNESS_CHECK ' + (b'OTHER' if self.case == 'unknown' else b'CHK') + b' FAIL\n')
        if self.case in ('complete', 'late_crash'):
            stdout.write(b'HARNESS_DONE simulate\n')
            return subprocess.CompletedProcess(argv, 1 if self.case == 'late_crash' else 0)
        if self.case == 'missing_log':
            (cwd / 'simulate.log').unlink()
        else:
            source = b'src_0000.sv' if self.case == 'dut_fatal' else b'src_0001.sv'
            stdout.write(b'Fatal: "' + source + b'", 132: tb.check: at time 123 ps\ncomparison failed\n')
        if self.case == 'crash':
            stdout.write(b'Segmentation fault\n')
        if self.case == 'license':
            stdout.write(b'Error-[LIC] License checkout failed\n')
        return subprocess.CompletedProcess(argv, -11 if self.case == 'signal' else 1)

    def run_mutants(self, case, *, rpc=False):
        self.case = case
        with patch.object(eda, 'preflight', return_value=[]), patch.object(eda, 'execute', self.f.execute), \
                patch.dict(os.environ, HARNESS_BASE_BLOCK=str(self.block)), \
                patch('capabilities.runtime.current', return_value=self if rpc else None):
            return runner.run(self.block, FRAMEWORK, self.state, self.task)

    def execute(self, task, kind, slot, payload, files):
        validate('Id', slot)
        key = dict(task_id=task['id'], run_id=self.state['run_id'], epoch=1, attempt=1, slot=slot)
        spec = dict(key=key, capability='eda.run@1', profile='eda@1', basis_hash=task['basis_hash'])
        rows = [dict(area=area, name=name, ref=a.digest(data)) for area, name, data in files]
        self.requests.append(dict(spec=spec, bundle=dict(files=rows), payload=payload))
        return worker.dispatch(kind, self.requests[-1])

    def test_worker_separates_sources_reuses_first_job_and_validates_frozen_tb(self):
        other = dict(self.mutant, id='M002', after='a ^ b')
        self.baseline(self.mutant, other)
        report, entries = self.run_mutants('mixed', rpc=True)
        rows = report['results']
        self.assertEqual([r['status'] for r in rows], ['KILLED', 'SURVIVED'], rows)
        self.assertEqual(rows[0]['detected_by'], ['CHK'])
        self.assertEqual(len(self.f.jobs), self.count + 2)
        base = eda.workspace(self.block, self.state, self.task)
        for i, (row, m) in enumerate(zip(rows, [self.mutant, other])):
            slot = self.requests[i]['spec']['key']['slot']
            source = base / slot / 'source'
            self.assertEqual((source / self.rtl).read_text(), self.original.replace(m['before'], m['after']))
            self.assertEqual(a.digest((source / self.tb).read_bytes()), self.state['artifacts'][self.tb]['sha256'])
            self.assertEqual(self.f.jobs[self.count+i], dict(self.f.jobs[0],
                             source_fingerprint=self.f.jobs[self.count+i]['source_fingerprint'], mutation_id=m['id']))
            self.assertNotEqual(self.f.jobs[0]['source_fingerprint'], self.f.jobs[self.count+i]['source_fingerprint'])
            self.assertIn(row['evidence_prefix'] + 'vcs/simulate.log', row['evidence_refs'])
            for name in row['evidence_refs']:
                raw = self.f.store.get(entries[name]['sha256'])
                self.assertEqual(raw, (base / slot / ('job' if name.endswith('/job.json') else 'work')
                                       / name.removeprefix(row['evidence_prefix'])).read_bytes())
        self.assertEqual((self.block / 'runs/unit' / self.rtl).read_text(), self.original)
        self.assertEqual((base.parent / '3.4-a1/source' / self.rtl).read_text(), self.original)
        # Even a forged bundle matching modified files must fail the checkpoint reconstruction.
        (source / self.tb).write_text('module forged; endmodule')
        request = self.requests[-1]
        for item in request['bundle']['files']:
            if item['name'] == self.tb:
                item['ref'] = a.digest((source / self.tb).read_bytes())
        with patch.dict(os.environ, HARNESS_BASE_BLOCK=str(self.block)), \
                patch.object(eda, 'execute') as execute, self.assertRaises(a.NeedsHuman):
            worker.dispatch('eda', request)
        execute.assert_not_called()

    def test_legacy_job_uses_original_seed_and_no_matrix_plusargs(self):
        self.legacy = True
        self.baseline()
        report, _ = self.run_mutants('complete')
        self.assertEqual(report['results'][0]['status'], 'KILLED', report)
        self.assertEqual((report['config'], report['seed']), ('default', 81))
        self.assertEqual(report['stimulus_binding'], 'command_seed_only')

    def test_base_reuses_receipt_after_restart(self):
        self.baseline()
        profiles = driver._profiles()
        profiles['eda@1']['command'] = [sys.executable, '-B', '-c', WORKER]
        with patch.object(driver, '_profiles', return_value=profiles), patch.object(eda, 'preflight', return_value=[]):
            with driver.scope(self.block):
                driver.save(self.block, FRAMEWORK, self.block, self.state)
                first = runner.run(self.block, FRAMEWORK, self.state, self.task)
                self.assertEqual(first[0]['results'][0]['status'], 'KILLED', first[0])
                runtime = driver.current(self.block, self.state)
                key = runtime.active[0]['key']
                self.assertEqual(key['slot'], 'mutation-M001')
                identifier = runtime.client.job(key)['job_id']
            with driver.scope(self.block):
                state = driver.load(self.block, FRAMEWORK, self.block)
                again = runner.run(self.block, FRAMEWORK, state, state['tasks'][self.task['id']])
                self.assertEqual(again, first)
                self.assertEqual(driver.current(self.block, state).client.job(key)['job_id'], identifier)

    def test_recompute_kills_from_archived_evidence(self):
        self.baseline(self.mutant, dict(self.mutant, id='M002', after='a ^ b'))
        report, entries = self.run_mutants('complete')
        self.state['artifacts'].update(entries)
        rows = report['results']
        self.assertEqual([row['status'] for row in rows], ['KILLED', 'KILLED'])
        runner.verify_kills(self.block, self.state, self.task, report)
        for override in (dict(detected_by=['OTHER']), dict(mutant_sha256='f'*64),
                         dict(evidence_refs=rows[1]['evidence_refs']), dict(evidence_refs=[])):
            trial = deepcopy(report)
            trial['results'][0].update(override)
            with self.assertRaises(a.HarnessError):
                runner.verify_kills(self.block, self.state, self.task, trial)
        for override in (dict(attempt=2), dict(task_id='3.4'), dict(sha256=self.f.store.put('forged'))):
            state = deepcopy(self.state)
            state['artifacts'][rows[0]['evidence_prefix'] + 'vcs/simulate.log'].update(override)
            with self.assertRaises(a.HarnessError):
                runner.verify_kills(self.block, state, self.task, report)
        # Different slots can have identical checker output. They must still
        # retain different VCS receipts for the exact mutated design.
        key = 'vcs/mutation.json'
        entries[rows[0]['evidence_prefix'] + key]['sha256'] = entries[rows[1]['evidence_prefix'] + key]['sha256']
        with self.assertRaises(a.HarnessError):
            runner.verify_kills(self.block, self.state, self.task, report)

    def test_partial_and_failed_runs_do_not_count_as_kills(self):
        self.baseline()
        cases = ('compile', 'timeout', 'license', 'crash', 'signal', 'late_crash', 'missing_fail', 'dut_fatal',
                 'unknown', 'diverged', 'missing_log')
        for number, case in enumerate(cases, 1):
            with self.subTest(case=case):
                self.task['attempt'] = number
                report, entries = self.run_mutants(case)
                row = report['results'][0]
                self.assertEqual(row['status'], 'INVALID' if case == 'compile' else 'ERROR', row)
                self.assertTrue(row['reason'])
                self.assertIn(row['evidence_prefix'] + 'job.json', entries)
                self.assertIn(row['evidence_prefix'] + 'vcs/build.log', entries)

    def test_interrupted_adapter_preserves_raw_logs_only(self):
        self.baseline()

        def interrupt(config, path, mounts, *args):
            work = next(directory for directory, target, ro in mounts if target == '/work')
            a.atomic_write(work / 'vcs/simulate.log', 'HARNESS_CHECK CHK FAIL')
            a.atomic_write(work / 'vcs/simv', 'large binary')
            raise subprocess.TimeoutExpired('simv', 30)

        self.f.execute = interrupt
        report, entries = self.run_mutants('interrupted')
        row = report['results'][0]
        self.assertEqual(row['status'], 'ERROR')
        self.assertIn(row['evidence_prefix'] + 'vcs/simulate.log', entries)
        self.assertNotIn(row['evidence_prefix'] + 'vcs/simv', entries)

    def test_never_dispatch_with_failed_regression(self):
        self.baseline()
        key = 'evidence/regression.json'
        self.f.put(key, dict(self.f.load(key), status='FAIL'))
        report, entries = self.run_mutants('complete')
        self.assertEqual(report['results'][0]['status'], 'ERROR')
        self.assertFalse(entries)
        self.assertEqual(len(self.f.jobs), self.count)

    def test_reject_unapproved_or_non_rtl_changes_before_execution(self):
        self.baseline(dict(self.mutant, path=self.tb), dict(self.mutant, id='M002', after='$system("bad")'),
                      dict(self.mutant, id='M003', line=1))
        report, _ = self.run_mutants('complete')
        self.assertEqual([r['status'] for r in report['results']], ['ERROR'] * 3)
        self.assertEqual(len(self.f.jobs), self.count)

    def test_scenario_evidence_is_strict_and_distinct_from_witnesses(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'simulate.log'
            good = 'HARNESS_SCENARIO SC-901 CHK 1\n'
            for event in (good, good + good, good.replace('CHK', 'OTHER'), good.replace(' 1', ' 0'),
                          good.replace('SC-901', 'SC-9')):
                log.write_text(event + 'HARNESS_WITNESS SC-901 CHK 1\nHARNESS_CHECK CHK PASS\nHARNESS_DONE simulate\n')
                if event == good:
                    self.assertEqual(vcs.check_results(log, ['CHK']), {'CHK': 'PASS'})
                else:
                    with self.assertRaises(vcs.Failure):
                        vcs.check_results(log, ['CHK'])
