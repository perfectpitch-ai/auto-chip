"""L2 只生成作业计划和报告。调度、发布、重试与最终验收由工作流负责。"""
import hashlib
import io
from pathlib import Path

from contracts import ProtocolError, dumps, loads, validate, validate_bundle


VERSION = (Path(__file__).resolve().parents[1] / 'VERSION').read_text().strip()
_PROFILES = {'agent.run@1': 'agent@1', 'eda.run@1': 'eda@1'}


def _digest(data):
    return hashlib.sha256(data).hexdigest()


class Reader:
    """The host grants access by supplying a scoped getter, never a storage path."""

    def __init__(self, get):
        self._get = get

    def open(self, ref):
        data = self._get(validate('Digest', ref))
        if _digest(data) != ref:
            raise ProtocolError('INVALID', 'Artifact content does not match its reference')
        return io.BytesIO(data)


class Pack:
    """One immutable bundle. References must be readable through the host's Reader."""

    def __init__(self, put, reader=None):
        self._put = put
        self._reader = reader
        self._files = []
        self._sealed = None

    def _store(self, data):
        ref = self._put(data)
        if ref != _digest(data):
            raise ProtocolError('INVALID', 'Mismatched storage receipt')
        return ref

    def add(self, area, name, source):
        if self._sealed is not None:
            raise ProtocolError('INVALID', 'Bundle already sealed')
        if isinstance(source, str):
            if self._reader is None:
                raise ProtocolError('DENIED', 'No access to existing artifacts')
            source = self._reader.open(source)
        data = source if isinstance(source, bytes) else source.read()
        ref = _digest(data)
        row = dict(area=area, name=name, ref=ref, bytes=len(data), sha256=ref)
        validate_bundle(dict(v=1, files=[row]))
        self._store(data)
        self._files.append(row)

    def seal(self):
        if self._sealed is None:
            rows = sorted(self._files, key=lambda row: (row['area'], row['name']))
            bundle = validate_bundle(dict(v=1, files=rows))
            self._sealed = self._store(dumps(bundle).encode())
        return self._sealed


def build_task(state, item, kind, input_ref):
    key = dict(run_id=state['run_id'], epoch=state['epoch'],
               task_id=item['id'], attempt=item['attempt'])
    capability = kind + '.run@1'
    if capability not in _PROFILES:
        raise ProtocolError('DENIED', 'Unknown capability')
    return validate('Task', dict(key=key, capability=capability, basis_hash=item['basis_hash'],
                                 input_ref=input_ref))


def request_bytes(slot, payload):
    return dumps(dict(slot=slot, payload=payload)).encode()


def plan_job(task, slot, payload, put, files=()):
    """Plan one approved matrix slot from exactly the bytes frozen by the driver."""
    data = request_bytes(slot, payload)
    pack = Pack(put)
    for area, name, raw in files:
        pack.add(area, name, raw)
    plan = advance(task, dict(jobs=[], events=[]), Reader(lambda ref: data), pack)
    return plan['jobs'][0]


def advance(task, facts, reader, pack):
    """One invocation covers one slot. Only the driver may submit the returned plan."""
    validate('Task', task)
    validate('Facts', facts)
    profile = _PROFILES.get(task['capability'])
    if not profile:
        raise ProtocolError('DENIED', 'Unknown capability')
    with reader.open(task['input_ref']) as stream:
        request = loads(stream.read())
    if (not isinstance(request, dict) or request.keys() != {'slot', 'payload'}
            or not isinstance(request['payload'], dict)):
        raise ProtocolError('INVALID', 'Invalid job request')
    slot = validate('Id', request['slot'])
    if (profile == 'agent@1') != (slot == 'agent'):
        raise ProtocolError('DENIED', 'Slot does not match the execution profile')
    key = dict(task['key'], slot=slot)
    if any(row['key'] != key for row in facts['events'] + facts['jobs']):
        raise ProtocolError('STALE', 'Fact belongs to another job')
    if len(facts['jobs']) > 1:
        raise ProtocolError('INVALID', 'Conflicting facts for one job')
    if facts['jobs']:
        job = facts['jobs'][0]
        if job['basis_hash'] != task['basis_hash']:
            raise ProtocolError('STALE', 'Job belongs to another input revision')
        state = job['state']
        if state == 'EXITED':
            if job['exit_code'] != 0 or not job['output_ref']:
                return report(task, 'ERROR', code='INVALID_OUTPUT')
            # A successful worker exit only hands off a candidate. The current
            # task still needs its submission or aggregate evidence checked.
            return report(task, 'DONE', deliverable_ref=job['output_ref'])
        outcome = {'FAILED': 'ERROR', 'CANCELLED': 'CANCELLED'}.get(state, 'BLOCKED')
        return report(task, outcome, code=state)
    if facts['events']:
        # An event does not establish job state. Require a job.get before proceeding.
        return report(task, 'BLOCKED', code='UNKNOWN')
    pack.add('job', 'request.json', io.BytesIO(dumps(request['payload']).encode()))
    spec = dict(key=key, capability=task['capability'], profile=profile,
                basis_hash=task['basis_hash'], input_ref=pack.seal())
    return validate('Plan', dict(kind='PLAN', jobs=[spec]))


def report(task, outcome, evidence_refs=(), *, deliverable_ref=None, decision=None, code=None):
    """Normalize already checked outcomes. Process success alone never grants PASS."""
    validate('Task', task)
    evidence = sorted(set(evidence_refs))
    verdict = 'NONE'
    if outcome in ('PASS', 'FAIL'):
        if not evidence:
            outcome, code = 'ERROR', 'INVALID_EVIDENCE'
        else:
            verdict = outcome
    execution = {'PASS': 'DONE', 'FAIL': 'DONE', 'COMPLETE': 'DONE',
                 'INFRA_ERROR': 'ERROR', 'UNKNOWN': 'BLOCKED'}.get(outcome, outcome)
    return validate('Report', dict(kind='REPORT', key=dict(task['key']), basis_hash=task['basis_hash'],
                                   execution=execution, verdict=verdict, code=code or outcome,
                                   deliverable_ref=deliverable_ref, evidence_refs=evidence, decision=decision))


def agent_report(state, item, record):
    """After collect has checked the packet, retain the review vote as a suggestion."""
    packet, ref = record['packet'], record['sha256']
    task = build_task(state, item, 'agent', ref)
    if any(packet[k] != task['key'][k] for k in ('task_id', 'attempt')) or packet['basis_hash'] != task['basis_hash']:
        raise ProtocolError('STALE', 'Submission belongs to another task')
    if packet['status'] not in ('COMPLETE', 'BLOCKED'):
        raise ProtocolError('INVALID', 'Invalid submission status')
    decision = (packet.get('review') or {}).get('verdict')
    return report(task, packet['status'], [ref], deliverable_ref=ref, decision=decision)


def eda_report(state, item, result, entries, reader):
    """Only the current, collected aggregate can give an EDA node a verdict."""
    name = 'evidence/integration.json' if item['id'] == '3.3' else 'evidence/regression.json'
    entry = entries.get(name)
    if not entry or entry['name'] != name:
        raise ProtocolError('INVALID', 'Missing EDA aggregate')
    task = build_task(state, item, 'eda', entry['sha256'])
    if (entry['task_id'] != item['id'] or entry['attempt'] != item['attempt']
            or result['task_id'] != item['id'] or result['basis_hash'] != item['basis_hash']):
        raise ProtocolError('STALE', 'EDA evidence belongs to another task')
    with reader.open(entry['sha256']) as stream:
        if loads(stream.read()) != result:
            raise ProtocolError('INVALID', 'EDA outcome differs from the frozen aggregate')
    status = result['status']
    if status not in ('PASS', 'FAIL', 'INFRA_ERROR') or (status != 'INFRA_ERROR' and not result['reports']):
        raise ProtocolError('INVALID', 'Missing or invalid EDA outcome')
    if status == 'PASS' and any(row['result']['status'] != 'PASS' for row in result['reports']):
        raise ProtocolError('INVALID', 'EDA outcome contradicts a collected result')
    return report(task, status, [entry['sha256']], deliverable_ref=entry['sha256'],
                  code=result.get('error_kind'))
