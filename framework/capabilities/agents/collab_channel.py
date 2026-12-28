"""调度器持有唯一写权限。作者只写各自 /work 中的定长序号请求。"""
from contextlib import contextmanager
import copy
from pathlib import Path
import threading

from tools import collab as client
from capabilities import artifacts as a


SIDES = {'3.1': 'design', '3.2': 'verification'}


def _scope(state):
    data = state['collab']
    workspace = data['workspace']
    if workspace['round'] != data['round']:
        raise a.HarnessError('协作轮次与公开工作区不一致')
    return dict(run_id=state['run_id'], epoch=state['epoch'], round=data['round'],
                batch_id=workspace['batch_id'])


def _identity(state, task):
    scope = _scope(state)
    channel = a.digest([scope, a.task_key(task), task['basis_hash']])
    return dict(scope, channel=channel, side=SIDES[task['id']])


def _write(path, value, limit=client.MAX_LIVE):
    raw = a.canonical(value).encode()
    if len(raw) > limit:
        raise a.HarnessError('协作记录已超过容量上限')
    a.atomic_write(path, raw)


def setup(base, framework, state, task):
    """prepare 最后一步。live.json 的原子出现表示本次尝试可接收更新。"""
    if state.get('flow') not in ('collab', 'hierarchical') or task['id'] not in SIDES:
        return
    meta = _identity(state, task)
    helper = a.safe_file(framework, 'tools/collab.py').read_bytes()
    a.atomic_write(a.safe_file(base, 'input/collab.py', must_exist=False), helper)
    _write(a.safe_file(base, 'input/live.json', must_exist=False),
           dict(meta, workspace=state['collab']['workspace'], receipts=[]))


def _journal(ctx):
    """只接续同一轮、同一批且从当前检查点演进而来的记录。"""
    scope = _scope(ctx.state)
    path = a.safe_file(ctx.block, Path('runs') / a.identifier(scope['run_id']) / 'collab/live.json',
                       must_exist=False)
    current = copy.deepcopy(ctx.state['collab']['workspace'])
    version = str(current['seq'])
    digest = a.digest(current)
    fresh = dict(scope, workspace=current, receipts={}, versions={version: digest})
    try:
        saved = client.read(path, client.MAX_LIVE * 2)
    except FileNotFoundError:
        return path, fresh
    except (ValueError, OSError, RecursionError) as exc:
        raise a.HarnessError('协作记录损坏，无法恢复') from exc
    if saved.pop('checksum', None) != a.digest(saved):
        raise a.HarnessError('协作记录校验失败')
    if any(saved.get(k) != v for k, v in scope.items()):
        if (saved.get('run_id') == scope['run_id']
                and (saved['epoch'], saved['round']) < (scope['epoch'], scope['round'])):
            return path, fresh
        raise a.HarnessError('协作记录与运行、轮次或批次不一致')
    latest = saved['workspace']
    if (latest['seq'] < current['seq'] or saved['versions'].get(version) != digest
            or saved['versions'].get(str(latest['seq'])) != a.digest(latest)):
        raise a.HarnessError('协作记录与已保存版本冲突')
    return path, saved


class _Relay:
    """后台只接触独立副本、已授权的端点和运行记录。"""

    def __init__(self, ctx, tasks):
        from capabilities.runtime import current
        self.runtime = current(ctx.block, ctx.state) if not getattr(ctx, 'agent_backend', None) else None
        self.tasks = {}
        self.path, self.data = _journal(ctx)
        self.peers = []
        for task in tasks:
            if task['id'] in SIDES and task.get('basis_hash'):
                base = a.task_workspace(ctx.block, task)
                a.safe_file(ctx.block, base.relative_to(ctx.block), must_exist=False)
                meta = _identity(ctx.state, task)
                self.tasks[meta['channel']] = task
                self.peers.append((base, meta))
        self.published = {}

    def _consume(self, base, meta):
        channel = meta['channel']
        n = len(self.data['receipts'].get(channel, [])) + 1
        if n > client.LIMIT:
            return False
        if (base / 'work').is_symlink():
            raise a.HarnessError('协作工作目录不能为符号链接')
        try:
            request = client.read(base / 'work' / client.filename(n), client.MAX_REQUEST)
            a.canonical(request).encode()
        except FileNotFoundError:
            return False
        except (ValueError, RecursionError, OSError):
            request = None

        def handle(message):
            return self._propose(meta, n, message)

        if self.runtime is None:
            journal, _ = handle(request)
        else:
            journal = self.runtime.exchange(self.tasks[channel], n, request, handle)
            if journal is None:
                return False
        a.atomic_write(self.path, journal)
        self.data = client.read(self.path, client.MAX_LIVE * 2)
        self.data.pop('checksum')
        return True

    def _propose(self, meta, n, request):
        from capabilities.agents.collab_workspace import apply

        channel = meta['channel']
        receipts = self.data['receipts'].get(channel, [])
        workspace = self.data['workspace']
        reply = dict(n=n, ok=False, seq=workspace['seq'])
        if request is None:
            reply['error'] = '仅接受不超过 32 KiB 的独立普通 JSON 文件'
        else:
            try:
                if (set(request) != {'channel', 'n', 'event'} or request['channel'] != channel
                        or type(request['n']) is not int or request['n'] != n
                        or not isinstance(request['event'], dict)):
                    raise a.HarnessError('任务、请求序号或事件格式不正确')
                # 不让异常 Unicode 或过深嵌套进入公开记录。
                a.canonical(request).encode()
                proposed = copy.deepcopy(workspace)
                apply(proposed, meta['side'], request['event'])
                if len(a.canonical(proposed).encode()) > client.MAX_LIVE - 512 * 1024:
                    raise a.HarnessError('公开工作区已达到容量上限')
            except a.HarnessError as exc:
                reply['error'] = str(exc)[:500]
            except (ValueError, RecursionError):
                reply['error'] = '无效的 JSON 事件'
            else:
                if proposed['seq'] <= workspace['seq']:
                    raise a.HarnessError('协作版本未递增')
                workspace = proposed
                reply.update(ok=True, seq=workspace['seq'])
        # 落盘成功后才可回执。拒绝的序号也要记住，不能阻塞本侧后续请求。
        updated = dict(self.data, workspace=workspace,
                       receipts={**self.data['receipts'], channel: receipts + [reply]},
                       versions={**self.data['versions'], str(workspace['seq']): a.digest(workspace)})
        raw = a.canonical(dict(updated, checksum=a.digest(updated))).encode()
        if len(raw) > client.MAX_LIVE * 2:
            raise a.HarnessError('协作记录已超过容量上限')
        return raw, reply

    def poll(self):
        ready = []
        changed = False
        for base, meta in self.peers:
            path = base / 'input/live.json'
            try:
                stamp = path.lstat()
                cached = self.published.get(meta['channel'])
                if not cached or cached[0] != stamp:
                    live = client.read(path)
                    if any(live.get(k) != v for k, v in meta.items()):
                        continue
                    receipts = self.data['receipts'].get(meta['channel'], [])
                    seen = live.get('receipts')
                    if not isinstance(seen, list) or seen != receipts[:len(seen)]:
                        raise a.HarnessError('协作回执与运行记录不一致')
                    version = (self.data['workspace']['seq'], len(receipts))
                    if seen == receipts and live.get('workspace') == self.data['workspace']:
                        self.published[meta['channel']] = (stamp, version)
                    else:
                        self.published.pop(meta['channel'], None)
            except FileNotFoundError:
                continue  # prepare 尚未完成，不创建或写入任务目录。
            ready.append((path, meta))
            changed |= self._consume(base, meta)
        for path, meta in ready:
            channel = meta['channel']
            receipts = self.data['receipts'].get(channel, [])
            version = (self.data['workspace']['seq'], len(receipts))
            cached = self.published.get(channel)
            if not cached or cached[1] != version:
                _write(path, dict(meta, workspace=self.data['workspace'], receipts=receipts))
                self.published[channel] = (path.lstat(), version)
        return changed

    def drain(self):
        while self.poll():
            pass  # 只要还有已提交的请求就继续，单次尝试每侧最多 LIMIT 件。

    def commit(self, ctx):
        current = ctx.state['collab']['workspace']
        if (self.data['versions'].get(str(current['seq'])) != a.digest(current)
                or any(self.data[k] != v for k, v in _scope(ctx.state).items())):
            raise a.HarnessError('协作执行期间主线程修改了公开工作区')
        ctx.state['collab']['workspace'] = copy.deepcopy(self.data['workspace'])


def recover(ctx):
    """重启后、同步前收取同一尝试最后落下的事件。"""
    runner = _Relay(ctx, ctx.state['tasks'].values())
    runner.drain()
    runner.commit(ctx)


@contextmanager
def relay(ctx, tasks):
    runner = _Relay(ctx, tasks)
    runner.commit(ctx)  # 让此后 prepare 使用中断前最新的已确认版本。
    stop = threading.Event()
    errors = []

    def worker():
        try:
            while not stop.is_set():
                runner.poll()
                stop.wait(client.POLL)
            runner.drain()
        except Exception as exc:
            errors.append(exc)

    thread = threading.Thread(target=worker, name='collab-relay', daemon=True)
    if runner.runtime:
        runner.runtime.relay_open = True
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        if runner.runtime:
            runner.runtime.relay_open = False
        runner.commit(ctx)
        if errors:
            if runner.runtime:
                from capabilities.runtime import Interrupted
                raise Interrupted('协作通道未确认，请核对回执 '+str(errors[0])) from errors[0]
            raise a.HarnessError('运行期协作通道异常 ' + str(errors[0])) from errors[0]
