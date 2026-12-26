"""Host side of base/v1. One writer per Block, one durable binding per epoch."""
from contextlib import contextmanager
from pathlib import Path
import json
import sys
import threading
import time
import uuid

import capabilities as cap
from contracts import ProtocolError, dumps, loads
from core import artifacts as a
from sdk import BaseClient


class Interrupted(RuntimeError):
    """Stop this dispatch without translating an uncertain job into a business outcome."""


# A scoped registry also reaches the original parallel reviewer and unit pools.
# CLI always opens a scope for mutating workflows. Legacy injected test backends
# and read-only commands do not need a server.
_scopes = {}
_guard = threading.RLock()


@contextmanager
def scope(block):
    root = Path(block).resolve()
    with _guard:
        if root in _scopes:
            raise a.HarnessError('Block 已绑定调度器')
        _scopes[root] = {}
    try:
        yield
    finally:
        with _guard:
            sessions = _scopes.pop(root)
        for runtime in sessions.values():
            runtime.client.close()


def current(block, state):
    block = Path(block).resolve()
    with _guard:
        for root, sessions in _scopes.items():
            if root == block or root in block.parents:
                key = (block, state['run_id'], state['epoch'])
                if key not in sessions:
                    raise a.HarnessError('未提交检查点，不能派发外部作业')
                return sessions[key]
    return None


def _profiles():
    return {kind+'@1': dict(capability=kind+'.run@1', channel=kind == 'agent',
                            input_areas=['job', 'input' if kind == 'agent' else 'source'],
                            command=[sys.executable, '-B', '-m', 'plugins.runtime_worker', kind])
            for kind in ('agent', 'eda')}


def _launch(framework, pinned):
    from core.config_yaml import config_path
    try:
        path = config_path(framework, 'base-launch')
    except ValueError as exc:
        raise a.HarnessError(str(exc)) from exc
    config = a.read_config(a.safe_file(framework, path.name))
    build = pinned or config['default']
    entry = config['builds'].get(build)
    if not entry:
        raise a.HarnessError('未找到运行所固定的 Base 版本 '+build)
    exe = entry['executable']
    if exe == 'python-module':
        code = {p.name: a.digest(p.read_bytes()) for p in (framework/'base').glob('*.py')}
        return build, [sys.executable, '-B', '-m', 'base.server'], a.digest(code)
    path = Path(exe)
    if not path.is_absolute() or a.digest(path.read_bytes()) != entry.get('sha256'):
        raise a.HarnessError('Base 可执行文件路径或摘要不匹配')
    return build, [str(path)], entry['sha256']


def _pointer(block):
    return a.safe_file(block, 'state/base/current.json', must_exist=False)


def _binding(path):
    data = a.read_json(path)
    fields = {'run_id', 'epoch', 'baseline_ref', 'release_ref', 'build_id'}
    if (not isinstance(data, dict) or set(data) != fields
            or any(not isinstance(data[k], str) or not data[k] for k in fields-{'epoch'})
            or type(data['epoch']) is not int or data['epoch'] < 0):
        raise a.HarnessError('Base 运行入口无效')
    return data


def _attach(block, framework, owner, identity, *, restore=False):
    root = Path(owner or block).resolve()
    run_id, epoch = a.identifier(identity['run_id']), identity['epoch']
    if type(epoch) is not int or epoch < 0 or (block != root and root not in block.parents):
        raise a.HarnessError('非法运行身份')
    key = block, run_id, epoch
    with _guard:
        sessions = _scopes[root]
        if key not in sessions:
            sessions[key] = Runtime(block, framework, root, identity, restore)
        return sessions[key]


def load(block, framework, owner):
    path = block/'state/state.json'
    if Path(owner or block).resolve() in _scopes:
        pointer = _pointer(block)
        if pointer.exists():
            binding = _binding(pointer)
            runtime = _attach(block, framework, owner, binding, restore=True)
            if runtime.binding != binding or not runtime.snapshot:
                raise a.HarnessError('Base 运行记录与入口不匹配，拒绝覆盖')
            state = loads(runtime.client.get(runtime.snapshot))
            if (any(state[k] != binding[k] for k in ('run_id', 'epoch'))
                    or a.digest(state['baseline']) != binding['baseline_ref']):
                raise a.HarnessError('检查点身份不匹配')
            runtime.restore_objects(state)
            return state
        if pointer.parent.exists() and any(pointer.parent.iterdir()):
            raise a.HarnessError('缺少 Base 运行入口，拒绝按旧版状态重新派发')
    return a.read_json(path) if path.exists() else None


def unresolved(block, owner, state):
    if Path(owner or block).resolve() not in _scopes or not _pointer(block).exists():
        return {}
    runtime = current(block, state)
    pending = {}
    for spec in runtime.active:
        try:
            job = runtime.client.job(spec['key'])
        except ProtocolError as exc:
            if exc.code == 'NOT_FOUND':
                continue  # Plan committed, submit has not happened.
            raise
        if job['state'] == 'UNKNOWN':
            key = spec['key']
            pending[key['task_id']] = '作业状态未知 '+key['slot']+' '+job['job_id']
    return pending


def needs_projection(block, owner, state):
    # state.json is published last. Missing or stale means the whole export may
    # be incomplete. Never import a projection over a committed Base snapshot.
    if Path(owner or block).resolve() not in _scopes or not _pointer(block).exists():
        return False
    path = block/'state/state.json'
    return not path.exists() or path.read_bytes() != projection_bytes(state)


def projection_bytes(state):
    return (json.dumps(state, ensure_ascii=False, indent=2)+'\n').encode()


def save(block, framework, owner, state):
    if Path(owner or block).resolve() not in _scopes:
        return
    try:
        runtime = _attach(block, framework, owner, state)
        runtime.save(state)
        pointer = _pointer(block)
        if not pointer.exists() or _binding(pointer) != runtime.binding:
            a.write_json(pointer, runtime.binding)
    except (ProtocolError, OSError) as exc:
        raise Interrupted('无法确认 Base 检查点，请重开运行核对记录 '+str(exc)) from exc


class Runtime:
    def __init__(self, block, framework, owner, identity, restore):
        self.block = block
        self.lock = threading.RLock()
        self.stored = set()
        self.relay_ref = None
        self.relay_open = False
        run_id, epoch = identity['run_id'], identity['epoch']
        pinned = identity['build_id'] if restore else None
        if not restore:
            # Epoch changes and newly-created units stay with the original run.
            pointer = _pointer(block)
            if pointer.exists():
                previous = _binding(pointer)
                if previous['run_id'] != run_id or previous['epoch'] >= epoch:
                    raise a.HarnessError('不能覆盖其他运行或回退基线')
                pinned = previous['build_id']
            elif owner != block:
                pinned = _binding(_pointer(owner))['build_id']
        build, command, binary = _launch(framework, pinned)
        profiles = _profiles()
        baseline = identity['baseline_ref'] if restore else a.digest(identity['baseline'])
        release_ref = a.digest(dict(build=build, binary=binary, profiles=profiles, baseline=baseline))
        self.binding = dict(run_id=run_id, epoch=epoch, build_id=build, release_ref=release_ref,
                            baseline_ref=baseline)
        release = dict(run_id=run_id, epoch=epoch, release_ref=release_ref, profiles=profiles)
        path = a.safe_file(block, Path('state/base')/run_id/('e%d' % epoch)/'release.json', must_exist=False)
        if restore or path.exists():
            if not path.exists() or a.read_json(path) != release or (restore and self.binding != identity):
                raise a.HarnessError('运行固定的 Base 或执行模板已改变，拒绝启动')
        else:
            a.write_json(path, release)
        self.client = BaseClient(path.parent, command, cwd=framework,
                                 env=dict(HARNESS_BASE_BLOCK=str(block), HARNESS_BASE_OWNER=str(owner),
                                          HARNESS_BASE_CWD=str(Path.cwd())))
        try:
            self.client.open(run_id, epoch, release_ref, build, requires_channel=True)
            saved = self.client.load()
            self.revision = saved['revision']
            self.snapshot = None
            if saved['snapshot_ref']:
                checkpoint = loads(self.client.get(saved['snapshot_ref']))
                if checkpoint.get('format') != 'workflow.v1':
                    raise a.HarnessError('未知工作流快照版本')
                self.snapshot = checkpoint['state_ref']
                self.relay_ref = checkpoint['relay_ref']
            self.cursor = saved['cursor']
            self.active = saved['active']
            if not restore and self.revision:
                raise a.HarnessError('Base 已有检查点，不能覆盖未核对的运行')
        except BaseException:
            self.client.close()
            raise

    def _commit(self, snapshot, active, *, reply=None):
        # The workflow and live relay are independent immutable objects. A single
        # CAS publishes both references together with the exact event position.
        relay = self.relay_ref
        cursor = self.cursor
        replies = []
        if reply:
            cursor, relay, ref = reply
            replies = [dict(seq=cursor, reply_ref=ref)]
        checkpoint = self.client.put(dumps(dict(format='workflow.v1', state_ref=snapshot,
                                                relay_ref=relay)).encode())
        revision = self.client.commit(self.revision, uuid.uuid4().hex, checkpoint, cursor, active, replies)
        if revision != self.revision + 1:
            raise ProtocolError('REV_CONFLICT', 'Base 返回的版本不连续')
        self.revision, self.snapshot, self.active = revision, snapshot, active
        self.relay_ref, self.cursor = relay, cursor

    @staticmethod
    def _objects(state):
        # Keep the content hashes used in published contracts and history intact.
        baseline = state['baseline']
        yield from baseline['inputs'].values()
        for images in baseline.get('input_images', {}).values():
            yield from images.values()
        if baseline.get('scope_sha'):
            yield baseline['scope_sha']
        for entry in state['artifacts'].values():
            yield entry['sha256']
        data = state.get('collab') or {}
        for entry in data.get('review_inputs', {}).values():
            yield entry['sha256']
        for snapshot in data.get('review_baselines', {}).values():
            yield from snapshot['sources'].values()
        for task in state['tasks'].values():
            if (task.get('record') or {}).get('sha256'):
                yield task['record']['sha256']

    def restore_objects(self, state):
        store = a.Store(self.block)
        for ref in set(self._objects(state)):
            if not (store.base/ref[:2]/ref).exists():
                store.put(self.client.get(ref))
            self.stored.add(ref)
        if self.relay_ref:
            path = a.safe_file(self.block, Path('runs')/state['run_id']/'collab/live.json', must_exist=False)
            raw = self.client.get(self.relay_ref)
            if not path.exists() or path.read_bytes() != raw:
                a.atomic_write(path, raw)

    def save(self, state):
        store = a.Store(self.block)
        for ref in set(self._objects(state)) - self.stored:
            self.client.put(store.get(ref))
            self.stored.add(ref)
        snapshot = self.client.put(projection_bytes(state))
        with self.lock:
            active = []
            for spec in self.active:
                key = spec['key']
                task = state['tasks'].get(key['task_id'])
                if (task and (task['status'] != 'DONE' or self.relay_open)
                        and task['attempt'] == key['attempt'] and task.get('basis_hash') == spec['basis_hash']):
                    active.append(spec)
            self._commit(snapshot, active)

    def _next_request(self):
        # Job-change events are hints. job.get is authoritative for every slot.
        # A channel event must never be acknowledged without its matching reply.
        while True:
            events = self.client.events(self.cursor)
            for event in events:
                if event['seq'] != self.cursor + 1:
                    raise Interrupted('Base 事件不连续，请核对运行记录')
                if event['type'] == 'channel.request':
                    return event
                self.cursor = event['seq']
            if len(events) < 64:
                return None

    def exchange(self, task, n, request, handle):
        """Apply one live request, returning only after the reply is durable."""
        with self.lock:
            spec = next((s for s in self.active if s['key']['task_id'] == task['id']
                         and s['key']['attempt'] == task['attempt'] and s['key']['slot'] == 'agent'
                         and s['basis_hash'] == task['basis_hash']), None)
            if not spec:
                raise Interrupted('协作请求缺少有效的作业身份')
            key = spec['key']
            ref = self.client.post_request(key, n, dict(n=n, request=request))
            event = self._next_request()
            if not event or event['key'] != key:
                return None  # The other author has the next event.
            if event['payload_ref'] != ref:
                raise Interrupted('已登记的协作请求发生变化')
            journal, reply = handle(loads(self.client.get(ref))['request'])
            raw = dumps(reply).encode()
            row = event['seq'], self.client.put(journal), self.client.put(raw)
            self._commit(self.snapshot, self.active, reply=row)
            self.client.confirm_reply(key, n, raw)
            return journal

    def execute(self, item, kind, slot, payload, files=()):
        try:
            return self._execute(item, kind, slot, payload, files)
        except (ProtocolError, OSError) as exc:
            raise Interrupted('Base 作业状态待核对，已停止本轮调度 '+slot+' '+str(exc)) from exc

    def _execute(self, item, kind, slot, payload, files):
        client = self.client
        source = client.put(cap.request_bytes(slot, payload))
        task = cap.build_task(self.binding, item, kind, source)
        spec = cap.plan_job(task, slot, payload, client.put, files)
        key = spec['key']
        with self.lock:
            previous = next((s for s in self.active if s['key'] == key), None)
            if previous is None:
                self._commit(self.snapshot, self.active + [spec])
            elif previous != spec:
                raise a.NeedsHuman('相同作业键的输入已变化，禁止重复派发')
        # An ambiguous submit is recovered via job.get on the next connection.
        # Never retry an external command directly. Only submit a registered key.
        try:
            job = client.job(key)
        except ProtocolError as exc:
            if exc.code != 'NOT_FOUND':
                raise
            job_id = client.submit(key)
            job = client.job(key)
            if job['job_id'] != job_id:
                raise Interrupted('作业回执身份不匹配')
        while job['state'] in ('QUEUED', 'RUNNING', 'STOPPING'):
            # Keep long waits off the shared SDK lock so parallel agents can submit.
            time.sleep(0.05)
            job = client.job(key)
        with self.lock:
            self._next_request()
        if job['state'] == 'UNKNOWN':
            raise Interrupted('作业状态未知，禁止自动重发，请核对外部调度记录 '+slot+' '+job['job_id'])
        report = cap.advance(task, dict(jobs=[job], events=[]), cap.Reader(client.get), cap.Pack(client.put))
        if report['execution'] != 'DONE' or not report['deliverable_ref']:
            raise a.NeedsHuman('作业未确认完成，请先核对外部作业 '+slot+' '+report['code'])
        record = loads(client.get(report['deliverable_ref']))
        if 'worker_error' in record:
            raise a.NeedsHuman(record['worker_error'])
        return record
