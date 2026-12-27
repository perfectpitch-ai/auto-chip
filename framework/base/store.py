"""Run-scoped immutable bytes and the single-writer v1 execution journal."""
import contextlib
import fcntl
import hashlib
import io
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import time

from contracts import ProtocolError, dumps, loads, validate, validate_bundle


def check(ok, code, message):
    if not ok:
        raise ProtocolError(code, message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def ticket(key, n):
    return digest(key.encode()) + '-' + str(n)


@contextlib.contextmanager
def regular(path):
    try:
        fd = os.open(path, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError as exc:
        raise ProtocolError('NOT_FOUND', 'File not found') from exc
    except OSError as exc:
        raise ProtocolError('DENIED', 'Inaccessible file') from exc
    try:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'DENIED', 'Expected a private regular file')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            yield stream
    finally:
        os.close(fd)


class Blobs:
    """Only tickets and content identifiers cross the transport boundary."""

    def __init__(self, home):
        self.home = home
        for name in ('in', 'out', 'objects'):
            path = self.home / name
            path.mkdir(mode=0o700, exist_ok=True)
            check(not path.is_symlink(), 'DENIED', 'Invalid transfer directory')

    def _path(self, area, name):
        validate('Digest' if area == 'objects' else 'Ticket', name)
        check(not (self.home / area).is_symlink(), 'DENIED', 'Invalid transfer directory')
        return self.home / area / name

    @staticmethod
    def _transfer(src, ref, size=None, target=None):
        # Always verify the bytes actually published, including files from previous runs.
        with contextlib.ExitStack() as stack:
            temp = None
            if target is not None:
                temp = stack.enter_context(tempfile.NamedTemporaryFile(dir=target.parent, delete=False))
                stack.callback(Path(temp.name).unlink, missing_ok=True)
            hasher, total = hashlib.sha256(), 0
            for chunk in iter(lambda: src.read(1 << 20), b''):
                total += len(chunk)
                check(size is None or total <= size, 'INVALID', 'Oversized transfer')
                hasher.update(chunk)
                if temp:
                    temp.write(chunk)
            check((size is None or total == size) and hasher.hexdigest() == ref,
                  'INVALID', 'Artifact length or digest mismatch')
            if temp:
                temp.flush()
                os.fsync(temp.fileno())
                os.replace(temp.name, target)
                fd = os.open(target.parent, os.O_DIRECTORY | os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            return total

    def put(self, raw):
        ref = digest(raw)
        path = self._path('objects', ref)
        if os.path.lexists(path):
            self.verify(ref, len(raw))
        else:
            self._transfer(io.BytesIO(raw), ref, len(raw), path)
        return ref

    def upload(self, args):
        ref = args['sha256']
        with regular(self._path('in', args['ticket'])) as src:
            target = self._path('objects', ref)
            if os.path.lexists(target):
                # A hash hit saves the rewrite and fsync, never the two integrity checks.
                self._transfer(src, ref, args['bytes'])
                self.verify(ref, args['bytes'])
            else:
                self._transfer(src, ref, args['bytes'], target)
        return {'ref': ref}

    def download(self, args):
        ref = args['ref']
        check(not args['ticket'].startswith('reply-'), 'DENIED', 'Reserved reply ticket')
        dest = self._path('out', args['ticket'])
        check(not os.path.lexists(dest), 'DENIED', 'Download ticket already used')
        with regular(self._path('objects', ref)) as src:
            size = self._transfer(src, ref, target=dest)
        return {'bytes': size, 'sha256': ref}

    def receive(self, key, n):
        path = self._path('in', 'req-' + ticket(key, n))
        if not os.path.lexists(path):
            return None
        with regular(path) as src:
            data = src.read(65537)
        check(len(data) <= 65536 and isinstance(loads(data), dict), 'INVALID', 'Invalid channel request')
        return self.put(data)

    def publish(self, key, n, ref):
        path = self._path('out', 'reply-' + ticket(key, n))
        if os.path.lexists(path):
            with regular(path) as dst:
                if digest(dst.read()) == ref:
                    return
        with regular(self._path('objects', ref)) as src:
            self._transfer(src, ref, target=path)

    def read(self, ref):
        with regular(self._path('objects', ref)) as src:
            raw = src.read()
        check(digest(raw) == ref, 'INVALID', 'Corrupt artifact')
        return raw

    def verify(self, ref, size=None):
        with regular(self._path('objects', ref)) as src:
            self._transfer(src, ref, size)

    def request(self, spec, areas):
        bundle = validate_bundle(loads(self.read(spec['input_ref'])))
        payload = None
        for row in bundle['files']:
            check(row['area'] in areas and row['area'] != 'output', 'DENIED', 'Unauthorized bundle area')
            if (row['area'], row['name']) == ('job', 'request.json'):
                raw = self.read(row['ref'])
                check(len(raw) == row['bytes'], 'INVALID', 'Wrong request size')
                payload = loads(raw)
            else:
                self.verify(row['ref'], row['bytes'])
        check(isinstance(payload, dict), 'INVALID', 'job/request.json missing')
        return dict(spec=spec, bundle=bundle, payload=payload)


class Journal:
    """One transaction publishes each job change together with its event."""

    def __init__(self, home):
        lock = home / 'lock'
        if os.path.lexists(lock):
            with regular(lock):
                pass
        self.lock = lock.open('a+b')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            self.lock.close()
            raise ProtocolError('BUSY', 'Base already has a writer') from exc
        try:
            for suffix in ('', '-journal', '-shm', '-wal'):
                path = home / ('journal.sqlite' + suffix)
                if os.path.lexists(path):
                    with regular(path):
                        pass
            self.db = sqlite3.connect(home / 'journal.sqlite', check_same_thread=False)
            self.db.executescript("""
              CREATE TABLE IF NOT EXISTS metadata (binding TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS commits (id TEXT PRIMARY KEY, digest TEXT NOT NULL,
                                                   revision INTEGER UNIQUE, state TEXT);
              CREATE TABLE IF NOT EXISTS jobs (key TEXT PRIMARY KEY, spec TEXT NOT NULL, job TEXT);
              CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, key TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS job_changes (seq INTEGER PRIMARY KEY, at_ns INTEGER NOT NULL,
                  state TEXT NOT NULL, exit_code INTEGER, output_ref TEXT);
              CREATE INDEX IF NOT EXISTS by_job ON events(key,seq);
              CREATE TABLE IF NOT EXISTS requests (seq INTEGER PRIMARY KEY, key TEXT NOT NULL,
                  n INTEGER NOT NULL, payload TEXT NOT NULL, reply TEXT, UNIQUE(key,n));
            """)
        except Exception:
            if hasattr(self, 'db'):
                self.db.close()
            self.lock.close()
            raise

    def close(self):
        self.db.close()
        self.lock.close()

    def bind(self, identity):
        with self.db:
            old = self.db.execute('SELECT binding FROM metadata').fetchone()
            if old:
                check(old[0] == identity, 'INCOMPATIBLE', 'Execution release or run changed')
            else:
                self.db.execute('INSERT INTO metadata VALUES (?)', (identity,))
            # The remote scheduler may have accepted the job just before the crash.
            # Do not auto-replay either a submission or an outstanding stop request.
            for key, raw in self.db.execute('SELECT key,job FROM jobs WHERE job IS NOT NULL').fetchall():
                job = loads(raw)
                if job['state'] in {'QUEUED', 'RUNNING', 'STOPPING'}:
                    self.record(key, dict(job, state='UNKNOWN'))

    def load(self):
        row = self.db.execute('SELECT state FROM commits ORDER BY revision DESC LIMIT 1').fetchone()
        return loads(row[0]) if row else dict(revision=0, commit_id=None, snapshot_ref=None, cursor=0, active=[])

    def commit(self, args, verify_ref, verify_plan):
        commit_id = args['commit_id']
        request_hash = digest(dumps(args).encode())
        stored = self.db.execute('SELECT digest,revision FROM commits WHERE id=?', (commit_id,)).fetchone()
        if stored:
            check(stored[0] == request_hash, 'KEY_CONFLICT', 'Commit ID already used')
            return {'revision': stored[1]}
        current = self.load()
        check(current['revision'] == args['expected_rev'], 'REV_CONFLICT', 'Reload the current revision')
        check(current['cursor'] <= args['cursor'] <= self.last_seq(), 'STALE', 'Invalid event cursor')
        verify_ref(args['snapshot_ref'])
        replies = {r['seq']: r['reply_ref'] for r in args['replies']}
        check(len(replies) == len(args['replies']), 'KEY_CONFLICT', 'Duplicate channel reply')
        required = self.db.execute('SELECT seq FROM requests WHERE seq>? AND seq<=?',
                                   (current['cursor'], args['cursor']))
        check(replies.keys() == {row[0] for row in required}, 'INVALID', 'Missing or unexpected reply')
        for ref in replies.values():
            verify_ref(ref)
        previously_active = {dumps(spec['key']) for spec in current['active']}
        seen = set()
        with self.db:
            self.db.executemany('UPDATE requests SET reply=? WHERE seq=?',
                                [(ref, seq) for seq, ref in replies.items()])
            for spec in args['active']:
                key, encoded = dumps(spec['key']), dumps(spec)
                check(key not in seen, 'KEY_CONFLICT', 'Duplicate job key')
                seen.add(key)
                row = self.db.execute('SELECT spec FROM jobs WHERE key=?', (key,)).fetchone()
                if row:
                    check(row[0] == encoded, 'KEY_CONFLICT', 'Job key already bound')
                    check(key in previously_active, 'STALE', 'Job plan was retired')
                else:
                    verify_plan(spec)
                    self.db.execute('INSERT INTO jobs VALUES (?,?,NULL)', (key, encoded))
            revision = current['revision'] + 1
            state = dict(revision=revision, **{k: args[k] for k in ('commit_id', 'snapshot_ref', 'cursor', 'active')})
            validate('State', state)
            self.db.execute('INSERT INTO commits VALUES (?,?,?,?)',
                            (commit_id, request_hash, revision, dumps(state)))
        return {'revision': revision}

    def lookup(self, key):
        row = self.db.execute('SELECT spec,job FROM jobs WHERE key=?', (key,)).fetchone()
        check(row, 'NOT_FOUND', 'Unregistered job')
        return loads(row[0]), loads(row[1]) if row[1] else None

    def record(self, key, job):
        validate('Job', job)
        self.db.execute('UPDATE jobs SET job=? WHERE key=?', (dumps(job), key))
        seq = self.db.execute('INSERT INTO events (key) VALUES (?)', (key,)).lastrowid
        self.db.execute('INSERT INTO job_changes VALUES (?,?,?,?,?)',
                        (seq, time.time_ns(), job['state'], job['exit_code'], job['output_ref']))

    def last_seq(self):
        return self.db.execute('SELECT coalesce(max(seq),0) FROM events').fetchone()[0]

    def collect(self, blobs, channels):
        # The host can only submit the next ticket of an authorized, submitted
        # job. A repeated or changed ticket cannot replace the original bytes.
        for spec in self.load()['active']:
            if spec['profile'] not in channels:
                continue
            key = dumps(spec['key'])
            if not self.lookup(key)[1]:
                continue
            last = self.db.execute('SELECT n,reply FROM requests WHERE key=? ORDER BY n DESC LIMIT 1',
                                   (key,)).fetchone()
            if last and (last[0] >= 128 or not last[1]):
                continue
            n = last[0] + 1 if last else 1
            ref = blobs.receive(key, n)
            if ref:
                with self.db:
                    seq = self.db.execute('INSERT INTO events (key) VALUES (?)', (key,)).lastrowid
                    self.db.execute('INSERT INTO requests VALUES (?,?,?,?,NULL)', (seq, key, n, ref))

    def deliver(self, blobs, replies=None):
        if replies is None:
            rows = self.db.execute('SELECT key,n,reply FROM requests WHERE reply IS NOT NULL ORDER BY seq')
        else:
            rows = (self.db.execute('SELECT key,n,reply FROM requests WHERE seq=?',
                                    (r['seq'],)).fetchone() for r in replies)
        for key, n, ref in rows:
            blobs.publish(key, n, ref)

    def events(self, after, limit):
        check(after <= self.last_seq(), 'CURSOR_GONE', 'Event position is unavailable')
        rows = self.db.execute('''SELECT e.seq,e.key,r.payload FROM events e
            LEFT JOIN requests r ON e.seq=r.seq WHERE e.seq>? ORDER BY e.seq LIMIT ?''', (after, limit))
        return [dict(seq=seq, key=loads(key), type='channel.request' if ref else 'job.changed', payload_ref=ref)
                for seq, key, ref in rows]
