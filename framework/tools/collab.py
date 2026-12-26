"""运行于作者容器，使用现有 /input 与 /work 挂载和调度器交换消息。"""
import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import tempfile
import time


INPUT = Path(__file__).resolve().parent
WORK = INPUT.parent / 'work'
LIMIT = 128
MAX_REQUEST = 32 * 1024
MAX_LIVE = 16 * 1024 * 1024
POLL = 0.1


def filename(n):
    return '.collab-%04d.json' % n


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('重复 JSON 字段')
    return result


def read(path, limit=MAX_LIVE):
    """通过同一描述符验证与限量读取。不能让 FIFO 等特殊文件挂住调度器。"""
    # 中继可能在 open 和 fstat 之间原子替换 live.json。旧描述符的链接数
    # 此时为零，重新打开新版本。其他文件及多链接文件仍按原规则拒绝。
    for attempt in range(3):
        folder = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fd = os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=folder)
        finally:
            os.close(folder)
        try:
            info = os.fstat(fd)
        except OSError:
            os.close(fd)
            raise
        if info.st_nlink or path.name != 'live.json' or attempt == 2:
            break
        os.close(fd)
    try:
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError('需要未链接且大小合规的普通文件')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit:
        raise ValueError('文件超出上限')
    value = json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError('需要 JSON 对象')
    return value


def _enqueue(request):
    path = WORK / filename(request['n'])
    raw = json.dumps(request, ensure_ascii=False).encode()
    if len(raw) > MAX_REQUEST:
        raise ValueError('单条请求超过 32 KiB')
    fd, temp = tempfile.mkstemp(dir=WORK, prefix='.collab-tmp-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(fd)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _pause(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError('等待超时，请用 show 查看已处理记录，未确认请求会保留')
    time.sleep(min(POLL, remaining))


def _submit(event, deadline):
    # 同一作者的并行命令依次领取编号；超时后可接续尚未确认的同一请求。
    # NFS 上的独占文件锁需要可写的普通文件。
    if WORK.is_symlink():
        raise ValueError('工作目录不能为符号链接')
    lock = os.open(WORK / '.collab.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(lock)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size:
            raise ValueError('协作锁文件无效')
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                _pause(deadline)
        pending = None
        while True:
            live = read(INPUT / 'live.json')
            receipts = live['receipts']
            if pending is not None:
                if live['channel'] != pending['channel']:
                    raise ValueError('任务已切换')
                if len(receipts) >= pending['n']:
                    return receipts[pending['n'] - 1]
            else:
                n = len(receipts) + 1
                if n > LIMIT:
                    raise ValueError('本次任务已达到请求上限')
                if event['op'] in ('claim', 'release'):
                    event['batch_id'] = live['batch_id']
                request = dict(channel=live['channel'], n=n, event=event)
                try:
                    previous = read(WORK / filename(n), MAX_REQUEST)
                except FileNotFoundError:
                    _enqueue(request)
                    previous = request
                if previous == request:
                    pending = request
            _pause(deadline)
    finally:
        os.close(lock)


def command(argv=None):
    parser = argparse.ArgumentParser(description='查看或更新双方共享的工作区')
    commands = parser.add_subparsers(dest='op', required=True)
    commands.add_parser('show')
    wait = commands.add_parser('wait')
    wait.add_argument('--after', type=int)
    wait.add_argument('--timeout', type=float, default=10)
    for op in ('send', 'put', 'confirm', 'claim', 'release'):
        sub = commands.add_parser(op)
        sub.add_argument('--timeout', type=float, default=10)
        if op in ('put', 'confirm'):
            sub.add_argument('key')
        if op in ('send', 'put'):
            sub.add_argument('text')
        if op == 'put':
            sub.add_argument('--version', type=int, required=True)
        if op == 'confirm':
            sub.add_argument('version', type=int)
        if op in ('claim', 'release'):
            sub.add_argument('issue_id')
    args = vars(parser.parse_args(argv))
    timeout = args.pop('timeout', 0)
    if not math.isfinite(timeout) or not 0 <= timeout <= 120:
        raise ValueError('等待时间应在 0 到 120 秒内')
    deadline = time.monotonic() + timeout
    if args['op'] in ('show', 'wait'):
        workspace = read(INPUT / 'live.json')['workspace']
        after = args.get('after')
        if after is None:
            after = workspace['seq']
        while workspace['seq'] <= after and time.monotonic() < deadline:
            time.sleep(POLL)
            workspace = read(INPUT / 'live.json')['workspace']
        return workspace
    return _submit(args, deadline)


if __name__ == '__main__':
    try:
        result = command()
    except (ValueError, OSError, KeyError, RecursionError) as exc:
        result = dict(ok=False, error=str(exc))
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result.get('ok', True) else 1)
