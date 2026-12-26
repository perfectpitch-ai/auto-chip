"""协作区。运行中仅接收两侧公开事件，收件后由调度器执行共同就绪和复验。"""
from capabilities import artifacts as a

SIDES = ('design', 'verification')
FIELDS = {
    'send': {'text'}, 'put': {'key', 'text', 'version'}, 'confirm': {'key', 'version'},
    'claim': {'issue_id', 'batch_id'}, 'release': {'issue_id', 'batch_id'},
}


def initial():
    return dict(seq=0, round=1, batch_id=None, events=[], board={}, pool=[], blocked=[])


def _record(work, side, op, **fields):
    work['seq'] += 1
    event = dict(seq=work['seq'], at=a.now(), round=work['round'], side=side,
                 op=op, batch_id=work['batch_id'])
    event.update(fields)
    work['events'].append(event)
    return event


def _check_text(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 and c not in '\n\t' or 0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise a.HarnessError('公开内容不能为空、包含非法字符或超过 %d 字' % limit)


def _board(work, side, op, key, version, text=None):
    _check_text(key, 96)
    if (key != key.strip() or '\n' in key or '\t' in key
            or key in ('__proto__', 'prototype', 'constructor')):
        raise a.HarnessError('白板标题须为单行普通文本')
    board = work['board']
    entry = board.get(key)
    current = entry['version'] if entry else 0
    if type(version) is not int or version != current:
        raise a.HarnessError('白板版本已变化，请重读，当前版本为 %d' % current)
    if op == 'put':
        if entry and entry['text'] == text:
            raise a.HarnessError('内容相同，请确认现有版本')
        event = _record(work, side, op, key=key, text=text, version=current + 1)
        # 编辑者确认新版本。旧版确认不能自动沿用。
        board[key] = dict(key=key, text=text, version=current + 1, author=side,
                          confirmed=[side], updated_at=event['at'])
    else:
        if not entry or side in entry['confirmed']:
            raise a.HarnessError('条目不存在或本侧已经确认该版本')
        event = _record(work, side, op, key=key, version=version)
        entry['confirmed'].append(side)
        entry['updated_at'] = event['at']


def _change_owner(work, side, row, claim):
    owners = row['owners']
    if (side in owners) == claim:
        raise a.HarnessError('本侧已认领' if claim else '只能释放本侧已认领的问题')
    if claim:
        owners.append(side)
    else:
        owners.remove(side)
    row['status'] = 'claimed' if owners else 'open'
    _record(work, side, 'claim' if claim else 'release', issue_id=row['issue_id'])


def current(work):
    return [row for row in work['pool'] if row['batch_id'] == work['batch_id']]


def apply(workspace, side, event):
    """只认可中继绑定的作者身份。失败的请求不得改变白板、归属或事件序号。"""
    op = event.get('op') if isinstance(event, dict) else None
    if (side not in SIDES or not isinstance(op, str) or op not in FIELDS
            or set(event) != FIELDS[op] | {'op'}):
        raise a.HarnessError('无效协作操作或字段')
    if 'text' in event:
        _check_text(event['text'], 2000)
    if op == 'send':
        _record(workspace, side, op, text=event['text'])
    elif op in ('put', 'confirm'):
        _board(workspace, side, **event)
    else:
        if not workspace['batch_id'] or event['batch_id'] != workspace['batch_id']:
            raise a.HarnessError('本次认领或释放不属于当前批次')
        row = next((r for r in current(workspace) if r['issue_id'] == event['issue_id']), None)
        if not row or row['status'] not in ('open', 'claimed'):
            raise a.HarnessError('当前批次没有这个待处理问题')
        _change_owner(workspace, side, row, op == 'claim')


def enqueue(work, batch):
    """建议侧只作参考，批内每个根因独立开放认领。"""
    work['batch_id'] = batch['batch_id']
    work['blocked'] = []
    for issue in batch['issues']:
        work['pool'].append(dict(issue, batch_id=batch['batch_id'], owners=[], status='open'))


def synchronize(work, row, ledger):
    """按最终同步文件确定本批归属。只在所有问题落实到人后一次性记账。"""
    blocked = []
    issues = {r['issue_id']: r for r in current(work)}
    latest = work['seq']
    for side in SIDES:
        submission = row[side]
        seen = submission.get('seen_seq', 0)
        unread = any(e['op'] == 'send' and e['side'] != side and e['seq'] > seen
                     for e in reversed(work['events']))
        if not submission['ready']:
            blocked.append(side + ' 尚未 Ready')
        if unread or seen > latest:
            blocked.append(side + ' 需要读取最新消息并更新 seen_seq')
        for action in submission['actions']:
            if action['action'] == 'discuss':
                continue
            item = issues[action['issue_id']]
            # fix 同时可作认领声明。no_change 仅撤回自己的认领。
            claim = action['action'] == 'fix'
            if (side in item['owners']) != claim:
                _change_owner(work, side, item, claim)
    for entry in work['board'].values():
        if set(entry['confirmed']) != set(SIDES):
            blocked.append('白板待确认 %s v%d' % (entry['key'], entry['version']))
    for issue in issues.values():
        if not issue['owners']:
            blocked.append('待认领 ' + issue['issue_id'])
    work['blocked'] = blocked
    if blocked:
        return
    for issue in issues.values():
        batch = issue['batch_id']
        issue['status'] = 'pending_verification'
        _record(work, 'system', 'submit', issue_id=issue['issue_id'])
        for key in issue['ledger_ids']:
            record = ledger[key]
            if batch in record.setdefault('dispatches', []):
                continue
            record['dispatches'].append(batch)
            record['repairs'] += 1
            record['awaiting_evaluation'] = True
            record['history'].append(dict(status='submitted', batch_id=batch,
                                          owners=list(issue['owners']), issue_id=key))


def results(work, ledger, failed, failed_points=()):
    """旧批次保留本次复验的结论。上游失败时，未被测到的下游目标继续等证据。"""
    for item in work['pool']:
        if item['status'] != 'pending_verification':
            continue
        checks = [ledger[key] for key in item['ledger_ids']]
        # 审查问题和运行失败可能共用检查 ID；只能由同一功能点的复审结果重开。
        if (item['point_id'] in failed_points if item.get('origin') == 'audit'
                else failed.intersection(item['check_ids'])):
            item['status'] = 'reopened'
            op = 'reopen'
        elif all(record['resolved'] for record in checks):
            item['status'] = 'verified'
            op = 'verify'
        else:
            continue
        _record(work, 'system', op, batch_id=item['batch_id'], issue_id=item['issue_id'])
