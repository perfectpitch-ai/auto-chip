"""Single-run worker for base/v1. The executable and profiles are pinned by the host."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

from contracts import FRAME_LIMIT, METHODS, ProtocolError, dumps, loads, validate
from .store import Blobs, Journal, check, digest, regular

BUILD = 'python-base-v1'
FEATURES = ['jobs.v1', 'state.v1', 'events.v1', 'artifacts.v1', 'channel.v1']


class Server:
    def __init__(self, home):
        self.home = Path(home)
        self.journal = None
        self.changed = threading.Condition()
        self.processes = {}
        self.broken = False
        self.pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix='base-job')

    def close(self):
        self.pool.shutdown(wait=True)
        if self.journal:
            self.journal.close()

    def open(self, args):
        check(self.journal is None, 'BUSY', 'Already bound')
        check(set(args['requires']) <= set(FEATURES), 'INCOMPATIBLE', 'Required feature unavailable')
        with regular(self.home / 'release.json') as src:
            release = loads(src.read())
        check(isinstance(release, dict) and isinstance(release.get('profiles'), dict)
              and type(release.get('epoch')) is int
              and all(release.get(k) == args[k] for k in ('run_id', 'epoch', 'release_ref')),
              'INCOMPATIBLE', 'Run does not match trusted release')
        self.blobs = Blobs(self.home)
        journal = Journal(self.home)
        try:
            journal.bind(digest(dumps([BUILD, release]).encode()))
            journal.deliver(self.blobs)
        except Exception:
            journal.close()
            raise
        self.journal = journal
        self.release = release
        self.channels = {k for k, p in release['profiles'].items() if isinstance(p, dict) and p.get('channel') is True}
        return dict(build_id=BUILD, features=FEATURES)

    def prepare(self, spec):
        check(all(self.release[k] == spec['key'][k] for k in ('run_id', 'epoch')),
              'DENIED', 'Job outside current run')
        profile = self.release['profiles'].get(spec['profile'])
        check(isinstance(profile, dict) and profile.get('capability') == spec['capability'],
              'DENIED', 'Capability or profile not approved')
        argv = profile.get('command')
        check(isinstance(argv, list) and argv and all(isinstance(a, str) and a for a in argv),
              'DENIED', 'Profile has no executable')
        areas = profile.get('input_areas', ['job'])
        check(isinstance(areas, list), 'DENIED', 'Invalid release policy')
        return argv, self.blobs.request(spec, areas)

    def record(self, key, job):
        with self.journal.db:
            self.journal.record(key, job)
        self.changed.notify_all()

    def _finished(self, future):
        # A failed journal transaction in an executor thread must not strand
        # the caller forever on RUNNING. Reopening reconciles interrupted jobs.
        if future.exception() is not None:
            with self.changed:
                self.broken = True
                self.changed.notify_all()

    def _execute(self, key, spec):
        # Reverify bytes on use. Only the deployment profile chooses the executable.
        output = None
        status, code = 'FAILED', None
        try:
            argv, payload = self.prepare(spec)
            request = dumps(payload).encode() + b'\n'
            with self.changed:
                _, job = self.journal.lookup(key)
                if job['state'] == 'CANCELLED':
                    return
                if spec not in self.journal.load()['active']:
                    self.record(key, dict(job, state='CANCELLED'))
                    return
                self.record(key, dict(job, state='RUNNING'))
                proc = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self.processes[key] = proc
                status = 'UNKNOWN'  # External acceptance is now possible.
            raw, _ = proc.communicate(request)
            code = proc.returncode
            if code >= 0:
                status = 'EXITED' if code == 0 else 'FAILED'
                check(isinstance(loads(raw), dict), 'INVALID', 'Invalid worker result')
                output = self.blobs.put(raw)
        except (OSError, ValueError):
            # Do not include worker output, environment or tracebacks on the protocol.
            pass
        with self.changed:
            self.processes.pop(key, None)
            _, job = self.journal.lookup(key)
            if job['state'] != 'CANCELLED':
                if job['state'] == 'STOPPING' and code is not None and code < 0:
                    if self.release['profiles'][spec['profile']].get('local_only') is True:
                        status = 'CANCELLED'
                self.record(key, dict(job, state=status, exit_code=code, output_ref=output))

    def job(self, op, key):
        spec, job = self.journal.lookup(key)
        if op == 'job.submit':
            if not job:
                check(spec in self.journal.load()['active'], 'STALE', 'Inactive plan')
                job = dict(key=spec['key'], basis_hash=spec['basis_hash'], job_id=uuid.uuid4().hex,
                           state='QUEUED', exit_code=None, output_ref=None, audit_ref=None)
                self.record(key, job)
                self.pool.submit(self._execute, key, spec).add_done_callback(self._finished)
            return {'job_id': job['job_id']}
        check(job, 'NOT_FOUND', 'Plan has not been submitted')
        if op == 'job.cancel' and job['state'] in ('RUNNING', 'QUEUED'):
            proc = self.processes.get(key)
            job['state'] = 'STOPPING' if proc else 'CANCELLED'
            self.record(key, job)
            if proc:
                proc.terminate()
        return job

    def dispatch(self, op, args):
        check(not self.broken, 'UNCERTAIN', 'Worker journal failed, reopen the run')
        if op == 'run.open':
            return self.open(args)
        check(self.journal, 'DENIED', 'Open the run first')
        if op == 'artifact.put':
            return self.blobs.upload(args)
        if op == 'artifact.get':
            return self.blobs.download(args)
        if op == 'state.load':
            return self.journal.load()
        if op == 'state.commit':
            check(not args['replies'] or self.channels, 'INCOMPATIBLE', 'No channel enabled')
            receipt = self.journal.commit(args, self.blobs.verify, self.prepare)
            try:
                self.journal.deliver(self.blobs, args['replies'])
            except (OSError, sqlite3.Error, ProtocolError) as exc:
                raise ProtocolError('UNCERTAIN', 'Reopen the run to recover pending replies') from exc
            return receipt
        if op == 'events.read':
            deadline = time.monotonic() + args['wait_ms'] / 1000
            while True:
                check(not self.broken, 'UNCERTAIN', 'Worker journal failed, reopen the run')
                if self.channels:
                    self.journal.collect(self.blobs, self.channels)
                events = self.journal.events(args['after'], args['limit'])
                remaining = deadline - time.monotonic()
                if events or remaining <= 0:
                    return {'events': events}
                self.changed.wait(min(remaining, 0.1) if self.channels else remaining)
        return self.job(op, dumps(args['key']))

    def respond(self, line):
        # Invalid or uncorrelatable frames never reach the dispatcher.
        meta = {'v': 1, 'id': 'invalid', 'op': 'run.open'}
        try:
            check(len(line) <= FRAME_LIMIT, 'INVALID', 'Frame too large')
            msg = loads(line)
            check(isinstance(msg, dict), 'INVALID', 'Expected JSON object')
            meta['id'] = validate('Id', msg.get('id'))
            if msg.get('op') in METHODS:
                meta['op'] = msg['op']
            check(msg.get('v') == 1, 'INCOMPATIBLE', 'Unsupported version')
            validate('Request', msg)
            with self.changed:
                result = self.dispatch(msg['op'], msg['args'])
            answer = dumps(validate('Success', dict(meta, result=result))).encode()
            check(len(answer) <= FRAME_LIMIT, 'INVALID', 'Result too large')
            return answer
        except ProtocolError as exc:
            error = dict(code=exc.code, message=str(exc))
        except (OSError, sqlite3.Error):
            error = dict(code='TEMPORARY', message='Storage or execution error')
        return dumps(dict(meta, error=error)).encode()


def main():
    if sys.argv[1:] != ['--stdio']:
        raise SystemExit('base.server --stdio')
    os.umask(0o077)
    server = Server(os.environ['HARNESS_BASE_HOME'])
    try:
        stream = sys.stdin.buffer
        while True:
            line = stream.readline(FRAME_LIMIT + 2)
            if not line:
                break
            if not line.endswith(b'\n'):
                while line and not line.endswith(b'\n'):
                    line = stream.readline(FRAME_LIMIT + 2)
                line = b'\n'
            sys.stdout.buffer.write(server.respond(line[:-1]) + b'\n')
            sys.stdout.buffer.flush()
    finally:
        server.close()


if __name__ == '__main__':
    main()
