"""Rebuildable per-Block index. No execution or acceptance code reads it."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import warnings

from capabilities import artifacts as a

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    run_id TEXT NOT NULL, epoch INTEGER NOT NULL, seq INTEGER NOT NULL, at TEXT NOT NULL,
    kind TEXT NOT NULL, task_id TEXT, attempt INTEGER, name TEXT NOT NULL, sha256 TEXT,
    tool TEXT, status TEXT, attrs TEXT NOT NULL,
    PRIMARY KEY(run_id, seq, kind, name)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS by_task ON records(task_id, attempt, seq DESC);
CREATE INDEX IF NOT EXISTS by_tool ON records(tool, status, seq DESC);
CREATE INDEX IF NOT EXISTS by_hash ON records(sha256) WHERE sha256 IS NOT NULL;
CREATE TABLE IF NOT EXISTS current_refs (
    name TEXT PRIMARY KEY, run_id TEXT, epoch INTEGER, task_id TEXT, attempt INTEGER, sha256 TEXT
) WITHOUT ROWID;
PRAGMA user_version=1;
"""
ATTR_FILTERS = ('config', 'seed', 'plugin', 'error_kind')
FILTERS = ('run_id', 'epoch', 'task_id', 'attempt', 'tool', 'kind', 'sha256', 'status', *ATTR_FILTERS)


def _path(block):
    for suffix in ('-wal', '-shm', '-journal', ''):
        path = a.safe_file(block, 'state/evidence.sqlite' + suffix, must_exist=False)
        if path.exists() and not path.is_file():
            raise a.HarnessError('索引需要普通文件')
    return path


def _connect(path, *, readonly=False):
    if not readonly and not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    db = sqlite3.connect(path.as_uri() + ('?mode=ro' if readonly else '?mode=rw'), uri=True, timeout=1)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version == 0 and not readonly:
            db.executescript(SCHEMA)
        elif version != 1:
            raise a.HarnessError('证据索引版本不匹配，请重建')
        return db
    except Exception:
        db.close()
        raise


def _append(db, state, sha):
    run, epoch = state['run_id'], state['epoch']
    seq = len(state['events'])
    previous = db.execute("SELECT seq,sha256 FROM records WHERE run_id=? AND kind='event' "
                          "ORDER BY seq DESC LIMIT 1", (run,)).fetchone()
    if previous == (seq, sha):
        return
    start = previous[0] if previous else 0
    # resume and review upgrades append a decision just before the save event.
    # Both events belong to the same durable checkpoint.
    extra = state['events'][start:seq - 1]
    if start >= seq or any(e['event'] not in ('human_resolution', 'review_upgrade') for e in extra):
        raise a.HarnessError('证据索引不连续，请使用 evidence --rebuild')
    event = state['events'][-1]
    action, _, task_id = event['event'].partition(':')
    task_id = task_id or (state.get('wait') or {}).get('task_id')
    task = state['tasks'].get(task_id, {})
    prefix = (run, epoch, seq, event['at'])
    rows = [prefix + ('event', task_id, task.get('attempt'), action, sha, None, state['status'],
                      a.canonical(dict(flow=state.get('workflow_id', state.get('flow', 'classic')),
                                       task_status=task.get('status'), outcome=task.get('outcome'),
                                       agent_calls=state.get('counters', {}).get('agent_calls'))))]
    for n, decision in enumerate(extra, start + 1):
        attrs = {k: decision[k] for k in ('route', 'input_changed') if k in decision}
        rows.append((run, epoch, n, decision['at'], 'event', None, None, decision['event'],
                     sha, None, state['status'], a.canonical(attrs)))
    current = {name: tuple(data) for name, *data in db.execute('SELECT * FROM current_refs')}
    entries = dict(state['artifacts'])
    for key, item in state['tasks'].items():
        ref = (item.get('record') or {}).get('sha256')
        if ref:
            entries['submission/' + key] = dict(sha256=ref, task_id=key, attempt=item['attempt'])
    for name in current.keys() - entries.keys():
        db.execute('DELETE FROM current_refs WHERE name=?', (name,))
    tools = state['baseline']['configs']['tools']['tools']
    for name, entry in entries.items():
        owner, attempt, ref = entry['task_id'], entry['attempt'], entry['sha256']
        identity = (run, epoch, owner, attempt, ref)
        if current.get(name) == identity:
            continue
        db.execute('INSERT OR REPLACE INTO current_refs VALUES (?,?,?,?,?,?)', (name, *identity))
        source = state['tasks'].get(owner, {})
        details = {}
        if source.get('attempt') == attempt:
            details['basis_hash'] = source.get('basis_hash')
        tool, status = None, source.get('outcome')
        aggregate = source.get('result')
        for report in aggregate.get('reports', []) if isinstance(aggregate, dict) else []:
            folder = report.get('evidence_prefix')
            if folder and name.startswith(folder):
                tool = report['tool']
                outcome = report['result']
                status = outcome.get('status')
                details.update({k: outcome[k] for k in ('config', 'seed', 'error_kind') if k in outcome})
                slot = tools.get(tool, {})
                if 'plugin' in slot:
                    details.update(plugin=slot['plugin'], plugin_sha256=slot['plugin_sha256'])
                break
        kind = ('log' if name.endswith('.log') else 'submission' if name.startswith('submission/')
                else 'evidence' if name.startswith('evidence/') else 'artifact')
        rows.append(prefix + (kind, owner, attempt, name, ref, tool, status, a.canonical(details)))
    db.executemany('INSERT INTO records VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', rows)


def project(block, state, sha):
    """An unavailable secondary index must never resubmit an accepted job."""
    try:
        target = _path(block)
        if not target.exists() and len(state['events']) > 1:
            return rebuild(block)
        with closing(_connect(target)) as db, db:
            _append(db, state, sha)
    except (a.HarnessError, OSError, sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        warnings.warn('证据索引未更新，检查点已保留。可运行 evidence --rebuild。' + str(exc), RuntimeWarning)


def rebuild(block):
    target = _path(block)
    fd, raw = tempfile.mkstemp(dir=target.parent, prefix='.index-')
    os.close(fd)
    tmp = Path(raw)
    try:
        with closing(_connect(tmp)) as db, db:
            store = a.Store(block)
            folder = a.safe_file(block, 'state/checkpoints', must_exist=False)
            for path in sorted(folder.glob('*.json')):
                point = a.read_json(a.safe_file(block, path.relative_to(block)))
                if not isinstance(point, dict) or not isinstance(point.get('state_hash'), str):
                    raise a.HarnessError('检查点缺少状态摘要 ' + path.name)
                sha = point['state_hash']
                state = json.loads(store.get(sha))
                if (not isinstance(state, dict) or not state.get('events')
                        or point.get('run_id') != state.get('run_id') or int(path.stem) != len(state['events'])
                        or point.get('at') != state['events'][-1]['at']):
                    raise a.HarnessError('检查点身份不一致 ' + path.name)
                _append(db, state, sha)
            if not _fresh(db, block):
                raise a.HarnessError('检查点与当前状态不一致，不替换原索引')
        os.replace(tmp, target)
    except (KeyError, IndexError, TypeError) as exc:
        raise a.HarnessError('检查点结构无效，保留原证据索引') from exc
    finally:
        tmp.unlink(missing_ok=True)


def _fresh(db, block):
    state = a.read_json(a.safe_file(block, 'state/state.json'))
    last = db.execute("SELECT sha256 FROM records WHERE run_id=? AND kind='event' ORDER BY seq DESC LIMIT 1",
                      (state['run_id'],)).fetchone()
    return bool(last and last[0] == a.digest(state))


def query(block, *, limit=50, verify=False, **filters):
    path = _path(block)
    if not path.exists():
        raise a.HarnessError('此 Block 尚无证据索引，请使用 evidence --rebuild')
    if type(limit) is not int or not 1 <= limit <= 1000 or filters.keys() - set(FILTERS):
        raise a.HarnessError('筛选条件无效或 limit 不在 1 到 1000')
    where = {k: v for k, v in filters.items() if v is not None}
    sql = 'SELECT * FROM records'
    if where:
        sql += ' WHERE ' + ' AND '.join(
            (f"json_extract(attrs,'$.{k}')" if k in ATTR_FILTERS else k) + '=?' for k in where)
    with closing(_connect(path, readonly=True)) as db:
        fresh = _fresh(db, block)
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute(sql + ' ORDER BY seq DESC,kind,name LIMIT ?',
                                            [*where.values(), limit])]
    corrupt = []
    for row in rows:
        row['attrs'] = json.loads(row['attrs'])
        if verify:
            try:
                a.Store(block).verify(row['sha256'])
                row['verified'] = True
            except (a.HarnessError, OSError):
                row['verified'] = False
                corrupt.append(row['name'])
    return dict(current=fresh, status='OK' if fresh and not corrupt else 'NEEDS_HUMAN',
                verified=len(rows) - len(corrupt) if verify else None, corrupt=corrupt, records=rows)
