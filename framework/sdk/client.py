"""base/v1 client. Only the bootstrap manifest and in/out exchange are shared.

There is one writer per run. Short RPCs are serialized, external jobs are not.
No application logic, backend imports, user-supplied shell commands or pickle.
"""
import hashlib
import os
from pathlib import Path
import select
import stat
import subprocess
import threading
import time
import uuid

from . import channel
from contracts import FRAME_LIMIT, ProtocolError, dumps, loads, validate

FEATURES = ['artifacts.v1', 'events.v1', 'jobs.v1', 'state.v1']


def digest(data):
    return hashlib.sha256(data).hexdigest()


class BaseClient:
    def __init__(self, home, command, *, cwd, env=None, timeout=30):
        self.home = Path(home)
        self.timeout = timeout
        self._lock = threading.Lock()
        self._seq = 0
        for name in ('in', 'out'):
            root = self.home/name
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            if root.is_symlink():
                raise ProtocolError('DENIED', 'linked transfer directory')
        self._proc = subprocess.Popen(
            [*command, '--stdio'], cwd=cwd, bufsize=0, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, env=dict(os.environ, **(env or {}), HARNESS_BASE_HOME=str(self.home.resolve())))
        os.set_blocking(self._proc.stdin.fileno(), False)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        with self._lock:
            self._proc.stdin.close()
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait()
            self._proc.stdout.close()

    def _exchange(self, data):
        deadline = time.monotonic() + self.timeout
        send = self._proc.stdin.fileno()
        recv = self._proc.stdout.fileno()
        view = memoryview(data)
        while view:
            if not select.select([], [send], [], max(0, deadline - time.monotonic()))[1]:
                raise TimeoutError('base write timed out')
            view = view[os.write(send, view):]
        buf = bytearray()
        while not buf.endswith(b'\n'):
            if not select.select([recv], [], [], max(0, deadline - time.monotonic()))[0]:
                raise TimeoutError('base read timed out')
            piece = os.read(recv, 65536)
            if not piece:
                raise EOFError
            buf.extend(piece)
            if len(buf) > FRAME_LIMIT + 1:
                raise ProtocolError('INVALID', 'oversized reply')
        return bytes(buf[:-1])

    def call(self, op, **args):
        with self._lock:
            self._seq += 1
            req = dict(v=1, id='m%d' % self._seq, op=op, args=args)
            raw = dumps(validate('Request', req)).encode()
            if len(raw) > FRAME_LIMIT:
                raise ProtocolError('INVALID', 'oversized request')
            try:
                reply = validate('Response', loads(self._exchange(raw + b'\n')))
                if any(reply[k] != req[k] for k in ('v', 'id', 'op')):
                    raise ProtocolError('INCOMPATIBLE', 'mismatched Base reply')
            except (OSError, EOFError, ValueError) as exc:
                # Never send another call on a pipe with unknown framing.
                self._proc.stdin.close()
                raise ProtocolError('UNCERTAIN', 'Base transport failed during '+op) from exc
            if 'error' in reply:
                error = reply['error']
                raise ProtocolError(error['code'], error['message'])
            return reply['result']

    def post_request(self, key, n, request):
        return channel.post(self.home, key, n, request)

    def confirm_reply(self, key, n, raw):
        channel.confirm(self.home, key, n, raw)

    def open(self, run_id, epoch, release_ref, build_id, *, requires_channel=False):
        features = FEATURES + (['channel.v1'] if requires_channel else [])
        result = self.call('run.open', run_id=run_id, epoch=epoch, release_ref=release_ref, requires=features)
        if result['build_id'] != build_id or not set(features).issubset(result['features']):
            raise ProtocolError('INCOMPATIBLE', 'Base build or features mismatch')
        return result

    def put(self, data):
        ticket = uuid.uuid4().hex
        path = self.home/'in'/ticket
        sha = digest(data)
        with open(path, 'xb', opener=lambda p, f: os.open(p, f, 0o600)) as stream:
            stream.write(data)
        try:
            result = self.call('artifact.put', ticket=ticket, bytes=len(data), sha256=sha)
            if result['ref'] != sha:
                raise ProtocolError('INVALID', 'Base content reference mismatch')
            return sha
        finally:
            path.unlink(missing_ok=True)

    def get(self, ref):
        ticket = uuid.uuid4().hex
        path = self.home/'out'/ticket
        try:
            result = self.call('artifact.get', ticket=ticket, ref=ref)
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != result['bytes']:
                    raise ProtocolError('INVALID', 'invalid artifact')
                data = stream.read()
            if result['sha256'] != ref or digest(data) != ref:
                raise ProtocolError('INVALID', 'artifact changed')
            return data
        finally:
            path.unlink(missing_ok=True)

    def load(self):
        return self.call('state.load')

    def commit(self, expected_rev, commit_id, snapshot_ref, cursor, active, replies=()):
        return self.call('state.commit', expected_rev=expected_rev, commit_id=commit_id,
                         snapshot_ref=snapshot_ref, cursor=cursor, active=active, replies=list(replies))['revision']

    def submit(self, key):
        return self.call('job.submit', key=key)['job_id']

    def job(self, key):
        return self.call('job.get', key=key)

    def cancel(self, key):
        return self.call('job.cancel', key=key)

    def events(self, after, limit=64, wait_ms=0):
        return self.call('events.read', after=after, limit=limit, wait_ms=wait_ms)['events']
