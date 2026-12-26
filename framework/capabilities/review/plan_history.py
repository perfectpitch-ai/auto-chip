"""阶段二的只读底稿与累计差异。只在调度线程写历史，输入摘要也参与 task_basis。"""
import difflib
import json

from capabilities import artifacts as a

# 历史按作者分开，接口对齐任务与本侧作者共用底稿和会话。
AUTHORS = {'2.1': '2.1', '2.3.offer': '2.1',
           '2.2': '2.2', '2.3.request': '2.2', '2.3.confirm': '2.2'}
GROUPS = {'2.4': '2.1', '2.5': '2.2'}
INDEPENDENT = {'2.3.judge', '2.6'}
SIDE = {'2.1': 'design', '2.2': 'verification'}
PRIVATE = {'2.1': {'docs/详细设计方案.md', 'docs/设计方案问题清单.md'},
           '2.2': {'docs/验证方案.md', 'docs/验证方案问题清单.md', 'contracts/acceptance.json'}}
SHARED = {'contracts/observation-request.json', 'contracts/observation.json'}


def _lines(store, name, sha):
    if sha is None:
        return []
    raw = store.get(sha).decode('utf-8')
    if name.endswith('.json'):
        # 对象键顺序无关，数组顺序、嵌套字段和值一律保留。
        raw = json.dumps(json.loads(raw), ensure_ascii=False, sort_keys=True, indent=2)
    return raw.splitlines()


def _diff(store, before, after):
    """比较不可变对象；保留上下文、删除、原始摘要及仅格式变化的记录。"""
    lines = []
    for name in sorted(set(before) | set(after)):
        left, right = before.get(name), after.get(name)
        if left == right:
            continue
        lines.append('文件 %s  %s -> %s' % (name, left or '-', right or '-'))
        old, new = _lines(store, name, left), _lines(store, name, right)
        if old == new:
            lines.append('仅格式或换行变化')
        else:
            lines.extend(difflib.unified_diff(old, new, 'a/' + name, 'b/' + name, lineterm=''))
    return store.put(('\n'.join(lines) or '材料无差异') + '\n')


def _history(state, owner):
    holder = state['tasks'][owner]
    return holder.setdefault('plan_history', {})


def _visible(state, names):
    return {n: state['artifacts'][n]['sha256'] for n in names if n in state['artifacts']}


def received(ctx, task, record):
    """在接口回补被接收时就记下完整新稿，之后 invalidate 可移除所有正式输出。"""
    owner = AUTHORS.get(task['id'])
    if not owner or task['outcome'] != 'COMPLETE':
        return
    history = _history(ctx.state, owner)
    updates = {n: entry['sha256'] for n, entry in record['artifacts'].items()
               if n in PRIVATE[owner] | SHARED}
    latest = history.setdefault('latest', {})
    prior = {n: latest[n] for n in updates if n in latest}
    if prior:
        store = a.Store(ctx.block)
        changes = _diff(store, prior, updates)
        history['last_change'] = changes
        store.materialize(changes, a.task_directory(ctx.block, ctx.state, task) / 'changes.patch')
    latest.update(updates)
    latest.update(_visible(ctx.state, SHARED & {name.lstrip('?') for name in task['sources']}))


def _relocate(ctx, owner, before, after):
    """仅按原文中唯一、完全相同的行移动旧问题定位。无法唯一定位时仍按原编号复核。"""
    store = a.Store(ctx.block)
    cache = {}
    for issue in ctx.state['issues'].values():
        if issue['resolved'] or GROUPS.get(issue.get('group')) != owner:
            continue
        target = issue['target']
        loc = target.get('location')
        if not loc:
            continue
        path = loc['path']
        if path not in before or before[path] == after.get(path):
            continue
        if path not in cache:
            # 定位必须使用实际文件行号，不能取 JSON 格式化后的 Diff 行号。
            old = store.get(before[path]).decode().splitlines()
            new = store.get(after[path]).decode().splitlines() if path in after else []
            cache[path] = old, new
        old, new = cache[path]
        index = loc['line'] - 1
        line = old[index] if 0 <= index < len(old) else ''
        exact = line.strip() and old.count(line) == new.count(line) == 1
        # 替换对象，不修改历史账本中的原始定位或已签票。
        issue['target'] = dict(target, location=dict(loc,line=new.index(line)+1) if exact else None)


def _review_diff(ctx, owner, sending):
    """只有该组实际送审才移动基点。补评、失败席位重试共用本轮固定 Diff。"""
    state = ctx.state
    history = _history(state, owner)
    current = _visible(state, PRIVATE[owner] | SHARED)
    last = history.get('sent')
    # 对齐确认尝试号标识送审轮，与补评导致的评审 attempt 递增无关。
    revision = a.task_key(state['tasks']['2.3.confirm'])
    if last and last['revision'] == revision:
        if sending and last['files'] != current:
            raise a.HarnessError('本轮送审材料已改变，须重新对齐')
        if last['files'] == current:
            return last['patch']
    patch = _diff(a.Store(ctx.block), last['files'], current) if last else None
    if sending:
        if last:
            _relocate(ctx, owner, last['files'], current)
        history['sent'] = dict(files=current, revision=revision, patch=patch)
    return patch


def attach(ctx, task):
    """在 begin 固定角色输入之前调用。旧工作目录与其他评审的原票均不转交。"""
    key = task['id']
    task.pop('plan_package', None)
    owner = AUTHORS.get(key)
    inputs = {}
    if owner:
        history = _history(ctx.state, owner)
        latest = history.get('latest', {})
        # dual 返修方案时一起修订本侧工程。固定上次快照，交新稿后仍可校验原任务依据。
        if ctx.state.get('flow') == 'dual' and key in SIDE:
            prefix = 'engineering/' + SIDE[key] + '/'
            inputs.update({name:entry['sha256'] for name,entry in ctx.state['artifacts'].items()
                           if name.startswith(prefix)})
        if key in ('2.3.request','2.3.offer') and history.get('alignment_feedback'):
            inputs['feedback/alignment-issues.json']=history['alignment_feedback']
        # 显式本轮稿优先于历史。request、offer、confirm 只用本侧材料与授权接口。
        allowed = {name.lstrip('?') for name in task['sources']}
        inputs.update({'previous/' + name: sha for name, sha in latest.items()
                       if name in PRIVATE[owner] | SHARED
                       and not (name in allowed and name in ctx.state['artifacts'])})
        for field, filename in [('last_change', 'diff/last-change.patch'), ('input_change', 'diff/inputs.patch')]:
            if field in history:
                inputs[filename] = history[field]
    elif key in INDEPENDENT or (task['kind'] == 'review' and task.get('review_group') in GROUPS):
        sending = key not in INDEPENDENT
        owners = [GROUPS[task['review_group']]] if sending else SIDE
        for side in owners:
            patch = _review_diff(ctx, side, sending)
            if patch:
                inputs['diff/' + SIDE[side] + '.patch'] = patch
            feedback = _history(ctx.state,side).get('last_feedback')
            if feedback:
                inputs['feedback/' + SIDE[side] + '-last.json'] = feedback
    if inputs:
        task['plan_package'] = dict(epoch=ctx.state['epoch'], attempt=task['attempt'], files=inputs)


def sources(state, task):
    """向 allowed_sources 附加按任务冻结的输入。历史文件名不由模型指定。"""
    package = task.get('plan_package')
    if not package or package['attempt'] != task['attempt']:
        return {}
    key = task['id']
    if key in AUTHORS:
        permit = {'previous/' + name for name in PRIVATE[AUTHORS[key]] | SHARED}
        permit.update({'diff/last-change.patch', 'diff/inputs.patch'})
        if state.get('flow') == 'dual' and key in SIDE:
            permit.update(name for name in package['files'] if name.startswith('engineering/'+SIDE[key]+'/'))
        if key in ('2.3.request','2.3.offer'):
            permit.add('feedback/alignment-issues.json')
    elif key in INDEPENDENT:
        permit = {'diff/design.patch', 'diff/verification.patch',
                  'feedback/design-last.json', 'feedback/verification-last.json'}
    elif task.get('kind') == 'review' and task.get('review_group') in GROUPS:
        side = SIDE[GROUPS[task['review_group']]]
        permit = {'diff/' + side + '.patch', 'feedback/' + side + '-last.json'}
    else:
        permit = set()
    if package['epoch'] != state['epoch'] or not set(package['files']) <= permit:
        raise a.HarnessError('历史材料超出本侧或当前版本授权')
    return package['files']


def instructions(task, files):
    if task['id'] in AUTHORS:
        return (
            '\n优先使用本轮授权输入。若有 /input/previous/，其中为本侧最近完整底稿；'
            '当前要交付的底稿已有独立可编辑副本 /work/<逻辑路径>。'
            '保留未受影响的章节、表格和检查项，按本轮反馈及关联影响局部修改。'
            '若无需变更则逐字沿用，始终提交完整文件至 /outbox。'
            'diff/last-change.patch 是最近一步修订，diff/inputs.patch 是原始输入变化，'
            '均仅在存在时读取；当前原始输入优先于旧稿和会话。\n')
    if any(n.startswith(('diff/', 'feedback/')) for n in files) and task['id'].startswith('2.'):
        return (
            '\n若存在 feedback/*-last.json，逐项核实最近一次对齐或一致性返修是否落实。'
            '\ndiff/ 下按侧提供从本组上次正式送审到本次的累计差异，JSON 已按键排序。'
            '核对变更、删项、关联约束与旧问题，证据定位使用本次完整文件；'
            '差异不能替代当前原文、必查项或全量一致性检查。\n')
    return ''


def rebase(ctx, previous, tasks):
    """仅授权范围和程序配置未变时保留底稿；不跨基线复用会话、旧票和修改指令。"""
    current = ctx.state['baseline']
    if any(previous.get(k) != current.get(k) for k in ('framework_hash', 'config_hash', 'input_scope')):
        return
    if set(previous['inputs']) != set(current['inputs']):
        return
    store = a.Store(ctx.block)
    for owner in SIDE:
        latest = tasks[owner].get('plan_history', {}).get('latest')
        if not latest:
            continue
        authorized = {n.split(':', 1)[1] for n in ctx.state['tasks'][owner]['sources']
                      if n.lstrip('?').startswith('input:')}
        def inputs(baseline):
            return {'sources/' + a.INPUTS[k]: sha for k, sha in baseline['inputs'].items() if k in authorized}
        old, new = inputs(previous), inputs(current)
        history = _history(ctx.state, owner)
        history['latest'] = latest.copy()
        if old != new:
            history['input_change'] = _diff(store, old, new)
