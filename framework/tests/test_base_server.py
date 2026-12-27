"""Exercise base/v1 across the real stdio boundary with a local profile only."""
from contextlib import closing
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from contracts import FRAME_LIMIT, ProtocolError, dumps, loads, validate
from sdk.client import BaseClient, digest


WORKER = """
import json, os, sys, time
req = json.load(sys.stdin)
with open(os.path.join(os.environ['HARNESS_BASE_HOME'], 'started'), 'a') as log:
    print(req['spec']['key']['slot'], file=log)
time.sleep(req['payload'].get('delay', 0))
print('private diagnostics', file=sys.stderr)
print(json.dumps({'verdict': 'FAIL'}))
sys.exit(req['payload'].get('rc', 0))
"""
KEY = dict(run_id='trial', epoch=1, task_id='3.4', attempt=1, slot='simulate.default.1')
OPEN = ('trial', 1, 'rel1', 'python-base-v1')


class BaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.release = dict(run_id='trial', epoch=1, release_ref='rel1', profiles={
            'test@1': dict(capability='test.run@1', command=[sys.executable, '-B', '-c', WORKER],
                           local_only=True)})
        self.manifest = self.home / 'release.json'
        self.manifest.write_text(dumps(self.release))

    def client(self, bind=True):
        client = BaseClient(self.home, [sys.executable, '-B', '-m', 'base.server'], cwd=ROOT)
        self.addCleanup(client.close)
        if bind:
            client.open(*OPEN)
        return client

    def error(self, code, method, *args, **kwargs):
        with self.assertRaises(ProtocolError) as err:
            method(*args, **kwargs)
        self.assertEqual(err.exception.code, code)

    def spec(self, client, key=KEY, name='request.json', area='job', **payload):
        data = dumps(payload).encode()
        ref = client.put(data)
        row = dict(area=area, name=name, ref=ref, sha256=ref, bytes=len(data))
        bundle = client.put(dumps(dict(v=1, files=[row])).encode())
        return dict(key=key, capability='test.run@1', profile='test@1', basis_hash='0'*64, input_ref=bundle)

    def wait(self, client, key=KEY, until=None):
        deadline = time.monotonic() + 5
        cursor = 0
        while time.monotonic() < deadline:
            for event in client.events(cursor, wait_ms=100):
                cursor = event['seq']
            job = client.job(key)
            if (job['state'] == until if until else job['state'] not in ('QUEUED', 'RUNNING', 'STOPPING')):
                return job
        self.fail('job did not reach expected state')

    def test_single_writer_and_frozen_release(self):
        client = self.client(False)
        self.error('DENIED', client.load)
        self.error('INCOMPATIBLE', client.open, 'other', *OPEN[1:])
        self.error('INCOMPATIBLE', client.call, 'run.open', run_id='trial', epoch=1,
                   release_ref='rel1', requires=['unsupported.v1'])
        client.open(*OPEN)
        other = self.client(False)
        self.error('BUSY', other.open, *OPEN)
        client.close()
        self.release['profiles'].clear()
        self.manifest.write_text(dumps(self.release))
        self.error('INCOMPATIBLE', other.open, *OPEN)

    def test_malformed_frames_rejected_before_dispatch(self):
        client = self.client()
        for raw in [b'{"id":"a","id":"b"}', b'NaN', b'"\\ud800"', b'"\xff"', b' '*(FRAME_LIMIT+1),
                    b'{"v":1,"id":"a","op":"state.load","args":{"extra":1}}',
                    b'{"v":1,"id":"a","op":"unknown","args":{}}']:
            reply = validate('Response', loads(client._exchange(raw+b'\n')))
            self.assertEqual(reply['error']['code'], 'INVALID')
        self.assertEqual(client.load()['revision'], 0)
        for invalid in [True, -1, 1.0, 2**53]:
            self.error('INVALID', client.events, invalid)

    def test_file_exchange_guards_and_corruption(self):
        client = self.client()
        data = bytes(range(256))*5000
        ref = client.put(data)
        saved = self.home/'objects'/ref
        identity = saved.stat()
        self.assertEqual((client.put(data), client.get(ref)), (ref, data))
        self.assertTrue(identity.st_ino == saved.stat().st_ino and identity.st_mtime_ns == saved.stat().st_mtime_ns)
        args = dict(ticket='t', bytes=len(data), sha256=ref)
        path = self.home/'in'/'t'
        path.symlink_to(self.manifest)
        self.error('DENIED', client.call, 'artifact.put', **args)
        path.unlink()
        os.link(self.manifest, path)
        self.error('DENIED', client.call, 'artifact.put', **args)
        path.unlink()
        path.write_bytes(b'a'*len(data))
        self.error('INVALID', client.call, 'artifact.put', **args)
        link = self.home/'out'/'unsafe'
        link.symlink_to(self.manifest)
        self.error('DENIED', client.call, 'artifact.get', ref=ref, ticket='unsafe')
        link.unlink()
        self.assertEqual(client.get(ref), data)
        (self.home/'objects'/ref).write_bytes(b'tampered')
        self.error('INVALID', client.get, ref)
        self.error('INVALID', client.put, data)
        self.assertEqual(list((self.home/'out').iterdir()), [])

    def test_execution_replay_and_event_cursor(self):
        client = self.client()
        snap = client.put(b'opaque')
        spec = self.spec(client)
        self.error('NOT_FOUND', client.submit, KEY)
        args = (0, 'plan', snap, 0, [spec])
        self.assertEqual(client.commit(*args), 1)
        self.error('NOT_FOUND', client.job, KEY)
        job_id = client.submit(KEY)
        self.assertEqual(client.submit(KEY), job_id)
        job = self.wait(client)
        self.assertEqual((job['state'], job['exit_code']), ('EXITED', 0))
        self.assertEqual(loads(client.get(job['output_ref'])), {'verdict': 'FAIL'})
        self.assertEqual(client.cancel(KEY), job)
        events = client.events(0)
        self.assertEqual([e['seq'] for e in events], [1, 2, 3])
        self.assertEqual(client.events(1, limit=1), events[1:2])
        self.assertEqual(client.load()['cursor'], 0)
        self.assertEqual(client.commit(1, 'consume', snap, 3, []), 2)
        self.error('STALE', client.commit, 2, 'rewind', snap, 2, [])
        self.error('CURSOR_GONE', client.events, 4)
        client.close()
        client = self.client()
        self.assertEqual(client.commit(*args), 1)
        self.assertEqual(client.load()['cursor'], 3)
        self.assertEqual(client.submit(KEY), job_id)
        self.assertEqual(client.job(KEY), job)
        self.assertEqual(client.events(0), events)
        with closing(sqlite3.connect(self.home/'journal.sqlite')) as db:
            changes = db.execute('SELECT seq,at_ns,state,exit_code,output_ref FROM events '
                                 'JOIN job_changes USING(seq) WHERE key=? ORDER BY seq', (dumps(KEY),)).fetchall()
        self.assertEqual([c[0] for c in changes], [1, 2, 3])
        self.assertTrue(all(c[1] > 0 for c in changes))
        self.assertEqual([c[2] for c in changes], ['QUEUED', 'RUNNING', 'EXITED'])
        self.assertEqual(changes[-1][3:], (0, job['output_ref']))
        self.assertEqual((self.home/'started').read_text().splitlines(), [KEY['slot']])

    def test_atomic_plan_validation_and_retirement(self):
        c = self.client()
        snap = c.put(b'snap')
        spec = self.spec(c)
        self.error('NOT_FOUND', c.commit, 0, 'plan', '0'*64, 0, [spec])
        self.error('DENIED', c.commit, 0, 'plan', snap, 0, [self.spec(c, name='../request.json')])
        self.error('DENIED', c.commit, 0, 'plan', snap, 0, [self.spec(c, area='seed')])
        self.error('DENIED', c.commit, 0, 'plan', snap, 0, [dict(spec, profile='unknown')])
        self.error('DENIED', c.commit, 0, 'plan', snap, 0, [dict(spec, capability='other')])
        wrong = dict(spec, key=dict(KEY, epoch=2))
        self.error('DENIED', c.commit, 0, 'plan', snap, 0, [spec, wrong])
        self.error('NOT_FOUND', c.submit, KEY)
        self.error('INCOMPATIBLE', c.commit, 0, 'plan', snap, 0, [], [dict(reply_ref=snap, seq=1)])
        self.assertEqual(c.commit(0, 'plan', snap, 0, [spec]), 1)
        self.error('KEY_CONFLICT', c.commit, 0, 'plan', snap, 0, [])
        self.error('REV_CONFLICT', c.commit, 0, 'next', snap, 0, [])
        self.error('KEY_CONFLICT', c.commit, 1, 'next', snap, 0, [self.spec(c, rc=1)])
        self.assertEqual(c.commit(1, 'next', snap, 0, []), 2)
        self.error('STALE', c.commit, 2, 'old', snap, 0, [spec])
        self.error('STALE', c.submit, KEY)
        self.assertFalse((self.home/'started').exists())

    def test_independent_slots_cancel_and_exit_code(self):
        c = self.client()
        key2 = dict(KEY, slot='simulate.default.2')
        c.commit(0, 'plan', c.put(b''), 0, [self.spec(c, delay=5), self.spec(c, key2, rc=2)])
        self.assertNotEqual(c.submit(KEY), c.submit(key2))
        self.wait(c, until='RUNNING')
        job = self.wait(c, key2)
        self.assertEqual((job['state'], job['exit_code']), ('FAILED', 2))
        self.assertEqual(c.cancel(KEY)['state'], 'STOPPING')
        cancelled = self.wait(c)
        self.assertEqual(cancelled['state'], 'CANCELLED')
        self.assertEqual(c.cancel(KEY), cancelled)

    def channel(self):
        self.release['profiles']['test@1']['channel'] = True
        self.manifest.write_text(dumps(self.release))
        c = self.client(False)
        c.open(*OPEN, requires_channel=True)
        spec = self.spec(c)
        snap = c.put(b'snapshot')
        c.commit(0, 'plan', snap, 0, [spec])
        suffix = digest(dumps(KEY).encode()) + '-'
        return c, spec, snap, self.home/'in'/('req-'+suffix+'1'), self.home/'out'/('reply-'+suffix+'1')

    def test_channel_bound_order_and_atomic_cursor(self):
        c, spec, snap, request, reply = self.channel()
        first = c.post_request(KEY, 1, dict(n=1))
        c.post_request(KEY, 2, dict(n=2))
        self.error('KEY_CONFLICT', c.post_request, KEY, 1, dict(n=999))
        self.error('INVALID', c.post_request, KEY, 129, {})
        self.assertEqual(c.events(0), [])  # registered but not yet submitted
        c.submit(KEY)
        self.wait(c)
        events = c.events(0)
        self.assertEqual([e['type'] for e in events].count('channel.request'), 1)
        event = next(e for e in events if e['type'] == 'channel.request')
        self.assertEqual(event['key'], KEY)
        self.assertEqual(event['payload_ref'], first)
        request.write_bytes(b'{"n":999}')
        self.assertEqual(c.events(0), events)
        self.assertEqual(c.get(event['payload_ref']), b'{"n":1}')
        cursor = events[-1]['seq']
        args = (1, 'confirm', snap, cursor, [spec])
        receipt = dict(seq=event['seq'], reply_ref=c.put(b'accepted'))
        self.error('INVALID', c.commit, *args)
        self.error('INVALID', c.commit, *args, [dict(receipt, seq=1)])
        self.error('KEY_CONFLICT', c.commit, *args, [receipt, receipt])
        self.error('NOT_FOUND', c.commit, *args, [dict(receipt, reply_ref='0'*64)])
        self.assertEqual(c.load()['cursor'], 0)
        self.assertFalse(reply.exists())
        self.assertEqual(c.commit(*args, [receipt]), 2)
        c.confirm_reply(KEY, 1, b'accepted')
        stamp = reply.stat().st_ino
        self.assertEqual(c.commit(*args, [receipt]), 2)
        self.assertEqual((reply.read_bytes(), reply.stat().st_ino), (b'accepted', stamp))
        second, = c.events(cursor)  # terminal job still in the active plan
        self.assertEqual(c.get(second['payload_ref']), b'{"n":2}')
        self.assertEqual(c.commit(2, 'retire', snap, second['seq'], [],
                                  [dict(receipt, seq=second['seq'])]), 3)
        request.with_name(request.name[:-1]+'3').write_bytes(b'{"n":3}')
        self.assertEqual(c.events(second['seq']), [])

    def test_channel_recovery_after_commit_before_delivery(self):
        c, spec, snap, request, reply = self.channel()
        c.submit(KEY)
        self.wait(c)
        request.write_bytes(b'{"excess":"' + b'x'*65536 + b'"}')
        self.error('INVALID', c.events, 3)
        request.write_bytes(b'{}')
        event, = c.events(3)
        args = (1, 'confirm', snap, event['seq'], [spec],
                [dict(seq=event['seq'], reply_ref=c.put(b'recovered'))])
        reply.symlink_to(self.manifest)
        self.error('UNCERTAIN', c.commit, *args)
        self.assertEqual(c.load()['cursor'], event['seq'])
        self.assertTrue(reply.is_symlink())
        c.close()
        reply.unlink()
        c = self.client()
        self.assertEqual(reply.read_bytes(), b'recovered')
        self.assertEqual(c.commit(*args), 2)
        self.assertEqual(c.events(event['seq']), [])

    def test_crash_window_no_blind_resubmission(self):
        # Simulate lost contact after the external executor may have accepted a job.
        from base.store import Journal
        c = self.client()
        spec = self.spec(c)
        c.commit(0, 'plan', c.put(b''), 0, [spec])
        c.close()
        journal = Journal(self.home)
        with journal.db:
            journal.record(dumps(KEY), dict(key=KEY, basis_hash=spec['basis_hash'], job_id='old',
                                           state='RUNNING', exit_code=None, output_ref=None, audit_ref=None))
        journal.close()
        c = self.client()
        self.assertEqual(c.job(KEY)['state'], 'UNKNOWN')
        self.assertEqual(c.submit(KEY), 'old')
        self.assertEqual(len(c.events(0)), 2)
        self.assertFalse((self.home/'started').exists())


if __name__ == '__main__':
    unittest.main()
