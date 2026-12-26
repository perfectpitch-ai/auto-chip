"""L2 合同回归，不启动 Agent、EDA 或 Base 进程。"""
from copy import deepcopy
import hashlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import capabilities as cap
from contracts import ProtocolError, dumps, loads, validate


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.storage = {}
        self.reader = cap.Reader(self.storage.__getitem__)
        self.state = dict(run_id='run-abc', epoch=1)
        self.item = dict(id='3.4', attempt=2, basis_hash='a'*64)
        self.slot = 'simulate-default-3'
        self.payload = dict(input_sha256='b'*64)
        self.task = cap.build_task(self.state, self.item, 'eda',
                                   self.put(cap.request_bytes(self.slot, self.payload)))

    def put(self, data):
        ref = hashlib.sha256(data).hexdigest()
        self.storage[ref] = data
        return ref

    def evaluate(self, jobs=(), events=()):
        facts = dict(jobs=list(jobs), events=list(events))
        return cap.advance(self.task, facts, self.reader, cap.Pack(self.put))

    def test_legacy_import_and_patch_share_the_matrix_implementation(self):
        from capabilities import execution_matrix
        from capabilities import execution_matrix as legacy
        self.assertIs(execution_matrix, legacy)
        with patch('capabilities.execution_matrix.validate_matrix') as check:
            self.assertEqual(execution_matrix.combinations({}, {}), [])
            check.assert_called_once_with({})

    def test_repeated_plan_binds_the_exact_request_and_profile(self):
        before = deepcopy(self.task)
        plan = self.evaluate()
        self.assertEqual(self.task, before)
        self.assertEqual(plan, self.evaluate())
        spec = cap.plan_job(self.task, self.slot, self.payload, self.put)
        self.assertEqual(plan, dict(kind='PLAN', jobs=[spec]))
        self.assertEqual(spec['key'], dict(self.task['key'], slot=self.slot))
        self.assertEqual(spec['profile'], 'eda@1')
        row, = loads(self.storage[spec['input_ref']])['files']
        self.assertEqual((row['area'], row['name']), ('job', 'request.json'))
        self.assertEqual(loads(self.storage[row['ref']]), self.payload)
        with self.assertRaises(ProtocolError):
            cap.plan_job(self.task, 'coverage-default-3', self.payload, self.put)
        with self.assertRaises(ProtocolError):
            cap.plan_job(self.task, self.slot, dict(input_sha256='c'*64), self.put)
        agent = cap.build_task(self.state, self.item, 'agent',
                               self.put(cap.request_bytes('agent', self.payload)))
        self.assertEqual(cap.plan_job(agent, 'agent', self.payload, self.put)['profile'], 'agent@1')
        for capability in ('agent.run@1', 'unsafe.run@1'):
            with self.assertRaises(ProtocolError):
                cap.plan_job(dict(self.task, capability=capability), self.slot, self.payload, self.put)

    def test_immutable_pack_validates_references_and_logical_paths(self):
        existing = self.put(b'already present')
        pack = cap.Pack(self.put, self.reader)
        pack.add('source', 'src/dut.sv', existing)
        pack.add('input', 'spec.md', io.BytesIO(b'input'))
        ref = pack.seal()
        self.assertEqual(pack.seal(), ref)
        rows = loads(self.storage[ref])['files']
        self.assertEqual([r['area'] for r in rows], ['input', 'source'])
        self.assertEqual(rows[1]['ref'], existing)
        with self.assertRaises(ProtocolError):
            pack.add('job', 'late', b'data')
        with self.assertRaises(ProtocolError):
            cap.Pack(self.put).add('source', 'src/dut.sv', existing)
        self.storage[existing] = b'changed'
        with self.assertRaises(ProtocolError):
            self.reader.open(existing)
        for path in ('../escape', '/absolute', 'bad//name', 'a/./b', 'a\\b'):
            with self.assertRaises(ProtocolError):
                cap.Pack(self.put).add('job', path, b'x')
        for collision in ('src', 'src/dut.sv'):
            with self.assertRaises(ProtocolError):
                pack = cap.Pack(self.put)
                pack.add('job', 'src', b'x')
                pack.add('job', collision, b'y')
                pack.seal()

    def test_in_flight_or_unconfirmed_work_is_never_replanned(self):
        key = dict(self.task['key'], slot=self.slot)
        job = dict(key=key, basis_hash=self.task['basis_hash'], job_id='job-1',
                   state='EXITED', exit_code=0, output_ref=None, audit_ref=None)
        event = dict(seq=1, type='job.changed', key=key, payload_ref=None)
        self.assertEqual(self.evaluate(events=[event])['execution'], 'BLOCKED')
        for state, execution in [('QUEUED', 'BLOCKED'), ('RUNNING', 'BLOCKED'), ('STOPPING', 'BLOCKED'),
                                 ('UNKNOWN', 'BLOCKED'), ('FAILED', 'ERROR'), ('CANCELLED', 'CANCELLED'),
                                 ('EXITED', 'ERROR')]:
            report = self.evaluate([dict(job, state=state)])
            self.assertEqual((report['execution'], report['verdict']), (execution, 'NONE'))
        output = self.put(b'candidate only')
        report = self.evaluate([dict(job, output_ref=output)])
        self.assertEqual((report['execution'], report['verdict'], report['deliverable_ref']),
                         ('DONE', 'NONE', output))
        for bad in (dict(job, basis_hash='b'*64), dict(job, key=dict(key, attempt=1)),
                    dict(job, key=dict(key, slot='coverage-default-3'))):
            with self.assertRaises(ProtocolError):
                self.evaluate([bad])
        with self.assertRaises(ProtocolError):
            self.evaluate([job, job])

    def test_agent_submission_and_blocker_are_not_acceptance(self):
        packet = dict(task_id=self.item['id'], attempt=2, basis_hash='a'*64,
                      status='COMPLETE', review=dict(verdict='ready'))
        record = dict(packet=packet, sha256='b'*64)
        result = cap.agent_report(self.state, self.item, record)
        self.assertEqual((result['execution'], result['verdict'], result['decision']),
                         ('DONE', 'NONE', 'ready'))
        packet.update(status='BLOCKED', review=None)
        result = cap.agent_report(self.state, self.item, record)
        self.assertEqual((result['execution'], result['verdict']), ('BLOCKED', 'NONE'))
        packet['attempt'] = 1
        with self.assertRaises(ProtocolError):
            cap.agent_report(self.state, self.item, record)

    def test_behavioral_failure_and_infrastructure_error_take_different_paths(self):
        name = 'evidence/regression.json'
        entries = {name: dict(name=name, task_id='3.4', attempt=2)}
        for status, code, expected in [('FAIL', 'BEHAVIOR_FAILURE', ('DONE', 'FAIL')),
                                       ('INFRA_ERROR', 'LICENSE_ERROR', ('ERROR', 'NONE')),
                                       ('PASS', None, ('DONE', 'PASS'))]:
            result = dict(task_id='3.4', basis_hash='a'*64, status=status, error_kind=code,
                          reports=[dict(tool='simulate', result=dict(status=status))])
            ref = entries[name]['sha256'] = self.put(dumps(result).encode())
            report = cap.eda_report(self.state, self.item, result, entries, self.reader)
            validate('Report', report)
            self.assertEqual((report['execution'], report['verdict']), expected)
            self.assertEqual(report['code'], code or status)
            self.assertEqual(report['evidence_refs'], [ref])
        for outcome in ('PASS', 'FAIL'):
            report = cap.report(self.task, outcome)
            self.assertEqual((report['execution'], report['verdict']), ('ERROR', 'NONE'))
        with self.assertRaisesRegex(ProtocolError, 'frozen aggregate'):
            cap.eda_report(self.state, self.item, dict(result, status='FAIL'), entries, self.reader)
        for rows in ([], [dict(tool='simulate', result=dict(status='FAIL'))]):
            incomplete = dict(result, reports=rows)
            entries[name]['sha256'] = self.put(dumps(incomplete).encode())
            with self.assertRaises(ProtocolError):
                cap.eda_report(self.state, self.item, incomplete, entries, self.reader)
        entries[name]['attempt'] = 1
        with self.assertRaises(ProtocolError):
            cap.eda_report(self.state, self.item, result, entries, self.reader)
