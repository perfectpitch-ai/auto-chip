"""Bind a seat's own review history to the exact inputs of its next revision."""
from collections import defaultdict
import difflib
import re

from contracts import loads
from capabilities import artifacts as a
from capabilities.review import collab_review, review_impact

CONTEXT = 'feedback/review-context.json'
# No macro, nested expression, assignment, conditional or timing changes. Only
# a standalone time argument of a diagnostic $display can change precision.
_DISPLAY = re.compile(r'\s*(?:if\s*\(\w+\)\s*)?\$display\("[^"\\]*%[0-9]*t[^"\\]*",[^;"`]*\);\s*')
_TIME = re.compile(r'(?<=,)(\s*)\$time(?=\s*[,\)])')


def _precision(old, new):
    if old == new or 'HARNESS_' in old or not _DISPLAY.fullmatch(old):
        return False
    # A time passed to a nested function may change that function's effects.
    # Accept only direct arguments, never text inside the format string.
    start = old.rfind('"') + 1
    args = old[start:]
    if any(mark in args for mark in ('//', '/*', '{', '}', '[', ']')):
        return False
    for match in _TIME.finditer(args):
        prefix = args[:match.start()]
        if prefix.count('(') != prefix.count(')'):
            return False
    return old[:start] + _TIME.sub(r'\1$realtime', args) == new


def compare(store, previous, current):
    """Return a conservative review scope. Ambiguous edits always require full review."""
    changes = []
    incremental = True
    for path in sorted(set(previous) | set(current)):
        before, after = previous.get(path), current.get(path)
        if before == after:
            continue
        row = dict(path=path, before=before, after=after)
        changes.append(row)
        if before and after and path == 'docs/验证方案.md':
            old, new = [store.get(sha).decode(errors='replace').splitlines(keepends=True)
                        for sha in (before, after)]
            # Accept only a bounded additive timing evidence note. It must be
            # reviewed alongside an actual $display precision change.
            n = len(new) - len(old)
            j = next((i for i, (x, y) in enumerate(zip(old, new)) if x != y), len(old))
            inserted = new[j:j+n]
            if (0 < n <= 4 and old[j:] == new[j+n:] and len(''.join(inserted)) <= 1024
                    and all(not x.strip() or x.startswith(('时间证据复核', '时间日志精度'))
                            and '$realtime' in x and '%0t' in x for x in inserted)):
                row['time_lines'] = [j+i for i, x in enumerate(inserted, 1) if x.strip()]
                continue
        if (not before or not after or not path.startswith('engineering/verification/')
                or not path.endswith(('.sv', '.svh', '.v'))):
            incremental = False
            continue
        try:
            old, new = [store.get(sha).decode().splitlines(keepends=True) for sha in (before, after)]
        except UnicodeDecodeError:
            incremental = False
            continue
        if len(old) == len(new) and all(x == y or _precision(x, y) for x, y in zip(old, new)):
            lines = [i for i, (x, y) in enumerate(zip(old, new), 1) if x != y]
            if len(lines) <= 32 and not any(x.rstrip().endswith('\\') for x in old):
                row['time_lines'] = lines
                continue
        incremental = False
        if len(old) + len(new) <= 25000:
            edits = difflib.SequenceMatcher(None, old, new).get_opcodes()
            row['new_ranges'] = [[max(1, j+1), max(j+1, k)] for tag, _, _, j, k in edits if tag != 'equal'][:32]
    if changes and not any(c['path'].startswith('engineering/') for c in changes):
        incremental = False
    return ('incremental' if incremental else 'full'), changes


def _refs(issue):
    return [ref for ref in issue['evidence_refs'] if ref.startswith('engineering/')]


def _topic(issue):
    """Use a named cause where available. Old reports still have stable source anchors."""
    return (issue['requirement_id'], issue['scenario_id'], issue.get('mechanism_id'))


def _related(old, new):
    if _topic(old)[:2] != _topic(new)[:2]:
        return False
    if old.get('mechanism_id') and new.get('mechanism_id'):
        return old['mechanism_id'] == new['mechanism_id']
    return bool(set(_refs(old)) & set(_refs(new))) or old['problem'] == new['problem']


def ledger(history, phase, family):
    """Only this seat's findings. Absence alone on a failed review cannot close one."""
    rows = []
    for result in history:
        if result['stage'] != phase:
            continue
        report = result['reports'][family]
        for issue in report['issues']:
            previous = next((r for r in rows if r['round'] != result['round'] and _related(r, issue)), None)
            if previous is None:
                previous = dict(id='R-' + a.digest([phase, family, result['round'], issue])[:12],
                                first=result['round'], changes=[])
                rows.append(previous)
            if previous.get('severity') != issue['severity']:
                previous['changes'].append([result['round'], issue['severity']])
            previous.pop('closed_round', None)
            previous.pop('change_reason', None)
            previous.update(issue, round=result['round'], status='reported')
        if report['verdict'] == 'PASS':
            for row in rows:
                if row['round'] < result['round'] and row['status'] != 'closed':
                    row.update(status='closed', closed_round=result['round'])
    return rows


def _sources(state, task):
    return {k: v for k, v in a.allowed_sources(state, task).items() if k != CONTEXT}


def remember(ctx, result):
    """Called only after the scheduler verifies both submissions against this revision."""
    state = ctx.state
    phase = result['stage']
    sources = [_sources(state, state['tasks']['3.' + phase + '.' + f]) for f in result['reports']]
    if sources[0] != sources[1]:
        raise a.HarnessError('双审基础材料不一致')
    state['collab'].setdefault('review_baselines', {})[phase] = dict(
        round=result['round'], sources=sources[0], result_hash=a.digest(result))


def attach(ctx, task):
    """Build a private, immutable navigation file before begin() pins the task basis."""
    if task['status'] != 'PENDING':
        return
    state = ctx.state
    data = state['collab']
    _, phase, family = task['id'].split('.')
    store = a.Store(ctx.block)
    current = _sources(state, task)
    index = review_impact.index(store, current)
    context = dict(mode='full', task_id=task['id'], attempt=task['attempt'], sources_hash=a.digest(current),
                   index=index, changes=[], history=[])
    prior = data.get('review_baselines', {}).get(phase)
    if prior:
        history = data['reviews']
        result = next(r for r in reversed(history) if r['stage'] == phase)
        if prior['result_hash'] != a.digest(result) or prior['round'] != result['round']:
            raise a.HarnessError('双审历史与已锁定记录不一致')
        findings = ledger(history, phase, family)
        recent = sorted(findings, key=lambda x: (x['status'] != 'closed', collab_review.blocking(x),
                                                  x['round']), reverse=True)[:24]
        context.update(previous_round=prior['round'], previous_verdict=result['reports'][family]['verdict'],
                       history=[dict(r, problem=r['problem'][:200], action=r['action'][:120],
                                     evidence_refs=_refs(r)[:6]) for r in recent])
        # Exit always checks a complete new set of observations. Avoid diffing
        # the simulation logs or feeding a second copy of their paths to a model.
        if phase == 'plan':
            mode, changes = compare(store, prior['sources'], current)
            context['changes'] = changes
            if result['verdict'] == 'PASS':
                context['mode'] = mode
            elif result['verdict'] == 'FAIL':
                # A peer's issue can veto narrow scope. Neither its text nor
                # its location is ever used to populate the other seat's input.
                pending = [row for seat in result['reports'] for row in ledger(history, phase, seat)
                           if row['status'] != 'closed' and collab_review.blocking(row)]
                impact = review_impact.local_repair(store, prior['sources'], current, changes,
                                                    pending, index['scenarios'])
                if impact:
                    context.update(mode='incremental', impact=impact)
    data.setdefault('review_inputs', {})[task['id']] = dict(
        attempt=task['attempt'], sha256=store.put(a.canonical(context)))


def validate_context(store, available, report, blocking):
    if CONTEXT not in available:
        return
    context = loads(store.get(available[CONTEXT]))
    if 'sources_hash' in context and (
            context['task_id'] != report['task_id'] or context['attempt'] != report['attempt']
            or context['sources_hash'] != a.digest({k: v for k, v in available.items() if k != CONTEXT})):
        raise a.HarnessError('评审索引与本席身份、尝试或材料版本不一致')
    refs = set(report['evidence_refs'])
    refs.update(ref for issue in report['issues'] for ref in issue['evidence_refs'])
    if any(ref.startswith(CONTEXT + '#') for ref in refs):
        raise a.HarnessError('索引和历史不得替代当前原始证据')
    if context['mode'] == 'incremental':
        if report.get('task_id', '').startswith('3.exit.'):
            raise a.HarnessError('出口必须全审')
        required = set(context.get('impact', {}).get('required_refs', []))
        required.update(row['path'] + '#L' + str(n) for row in context['changes'] for n in row.get('time_lines', []))
        if required - refs:
            raise a.HarnessError('增量评审缺少变更行证据或影响场景定位 ' + sorted(required - refs)[0])
    for issue in report['issues']:
        if not blocking(issue):
            continue
        for row in context['history']:
            if (_related(row, issue) and (not blocking(row) or row['status'] == 'closed'
                                         or issue['severity'] < row['severity'])
                    and not issue.get('change_reason', '').strip()):
                raise a.HarnessError('已关闭问题重开或升级须说明新证据或反例 ' + row['id'])


def batches(issues):
    """Group related repairs, never discard distinct findings or let a vote decide."""
    members = defaultdict(list)
    for i, issue in enumerate(issues):
        refs = _refs(issue)
        anchor = issue.get('mechanism_id') or (refs[0] if refs else issue['requirement_id'])
        members[(issue['suggested_side'], anchor)].append(i)
    return [dict(id='B-' + a.digest(key)[:12], side=key[0], issue_indexes=ids,
                 scenarios=sorted({issues[i]['scenario_id'] for i in ids if issues[i]['scenario_id']}),
                 blocking=any(issues[i]['category'] not in ('enhancement', 'empirical') for i in ids))
            for key, ids in members.items()]
