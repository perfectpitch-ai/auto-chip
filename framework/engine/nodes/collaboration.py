"""两侧共同就绪后执行。失败由 Debug 查因，通过后由独立审查员逐点核验。"""

from capabilities import artifacts as a, direct
from capabilities.agents import agent_runner, collab_channel, collab_workspace
from capabilities.review import collab_audit, collab_debug
from capabilities.eda import eda_runner
from capabilities.agents.collab_submission import (AUTHORS, DEBUG, AUDIT, AUDIT_REPORT, BATCH,
                                             active_batch as _batch, sync_name as _sync_name)
from . import ORIGINALS, task, paired, assurance, repair, review_policy, record_inputs, verify_files, read_artifact
from .planning import DP, VP, ACC
from . import verification as verify

SYNC = '3.sync'
GATE = 'feedback/gate.json'
DRAFTS = {DP, VP, ACC, assurance.MAPPING, 'contracts/integration-tests.json'}
WAIT_POINTS = set(direct.REPORTS) | assurance.TASKS | {'3.4'} | set(AUTHORS) | set(paired.PAIRED_SEATS) | paired.DECISIONS | {SYNC, DEBUG, AUDIT, '3.5'}

def initial():
    return dict(round=1, review_rounds=[], messages=[], batches=[], audits=[], discussions=0, workspace=collab_workspace.initial())


def rebase(state, old):
    """换基线后丢弃讨论和结论。只改配置或框架时，保留可继续复验的功能点身份。"""
    previous = state['collab']
    state['collab'] = initial()
    state['collab']['review_rounds'] = review_policy.rounds(previous)
    if any(old.get(k) != state['baseline'].get(k) for k in ('inputs', 'input_images', 'scope_sha')):
        state['issues'] = {}
    elif previous.get('audits'):
        state['collab']['prior_points'] = collab_audit.catalog(previous['audits'][-1]['points'])
    elif previous.get('prior_points'):
        state['collab']['prior_points'] = previous['prior_points']


FEEDBACK = ['?feedback/thread.json', '?feedback/batch.json', '?feedback/resolution.json']


def author_tasks():
    items = []
    for key, side in AUTHORS.items():
        plans = [DP] if side == 'design' else [VP, ACC]
        inputs = ORIGINALS[:3] if side == 'design' else ORIGINALS
        code = 'engineering/' + side
        items.append(task(key, 'agent', side, 'collab_' + side, ['1'],
                          inputs + ['?' + name for name in plans] + [code + ':*'] + FEEDBACK,
                          plans + [code + '/*', _sync_name(side)],
                          '依据 SPEC 编写和维护本侧方案与代码，与对方同步，按当前批次独立决定修复。'))
    return items


def report_tasks():
    sources = ORIGINALS + [ACC, 'engineering:*', 'diagnostic-evidence:*', GATE] + assurance.PROOFS
    return [task(key, 'agent', key, 'collab_report', ['3.mutation'], sources, [path],
                 '仅根据本轮冻结工程与实测证据编写' + path + '，不得修改工程或验收条件。')
            for key, path in direct.REPORTS.items()]


def direct_contracts(name, items):
    for item in items:
        key = item['id']
        if name == 'authors' or key == DEBUG:
            item['sources'] = [s for s in item['sources'] if s.lstrip('?') not in (DP, VP)]
            item['outputs'] = [s for s in item['outputs'] if s not in (DP, VP)]
            if name == 'authors':
                item['purpose'] = '依据 SPEC 直接实现本侧工程，与对方同步并修复。无需提交方案或报告。'
        if key == SYNC:
            item['outputs'].append(assurance.PROBES)
        if key == AUDIT or key == '3.exit.gpt':
            item['sources'] = [{DP: direct.DESIGN, VP: direct.VERIFICATION}.get(s, s) for s in item['sources']]
            item['purpose'] = item['purpose'].replace('双方方案', '双方报告')
        if key == '3.mutants':
            item['purpose'] = '根据冻结场景与回归证据提出可执行的局部 RTL 变异。'


def sync_tasks():
    return [task(SYNC, 'decision', 'scheduler', '', list(AUTHORS),
                      [_sync_name(side) for side in AUTHORS.values()], [],
                      '交换双方消息，双方同轮 Ready 后锁定工程并开启构建。')]


def gate_tasks():
    items = []
    items.append(task(DEBUG, 'agent', 'debug', 'collab_debug', ['3.3', '3.4'],
                      ORIGINALS + [DP, VP, ACC, 'engineering:*', 'diagnostic-evidence:*', GATE,
                                   '?feedback/workspace.json'] + FEEDBACK,
                      [BATCH], '核对本次失败证据，按共同根因归并一批问题，提交到 Issue Pool 等待作者认领。'))
    items.append(task(AUDIT, 'agent', 'auditor', 'collab_audit', ['3.3', '3.4'],
                      ORIGINALS + [DP, VP, ACC, 'engineering:*', 'diagnostic-evidence:*', GATE,
                                   '?' + collab_audit.CATALOG],
                      [AUDIT_REPORT], '按原文拆分功能点，独立核对双方方案、RTL、激励、检查器和实际仿真证据。'))
    return items


def decision_tasks():
    return [task('3.5', 'decision', 'scheduler', '', ['3.3', '3.4', DEBUG, AUDIT],
                      [GATE, '?' + BATCH, '?' + AUDIT_REPORT], [], '复算执行门槛，核对独立审查，按批修复或冻结交付。')]


def _ledger_ids(batch):
    return [key for issue in batch['issues'] for key in issue['ledger_ids']]


def _decision(ctx, item, action, reason, **extra):
    ctx.decision_record(item, dict(action=action, verdict=None, reason=reason, **extra))


def _check_sources(ctx):
    verify_files(ctx, (name for name in ctx.state['artifacts']
                       if name in DRAFTS or name == assurance.CRITERIA
                       or name.startswith('engineering/') or name.endswith('-sync.json')))


def preflight(ctx, item):
    if item['id'] in AUTHORS:
        batch = _batch(ctx.state)
        if batch:
            # 收件与认领分开。交付本批修复前不扣任何问题的复验额度。
            item.update(mode='repair', pool_ids=_ledger_ids(batch), repair_origin=batch['batch_id'])
            if ctx.program.subflow and item['id'] == '3.1':
                from capabilities.verification import hierarchy_integration as integration
                integration.authorize_patches(item, batch)
    elif item['id'] == SYNC:
        data = ctx.state['collab']
        if not data['messages'] or data['messages'][-1]['round'] != data['round']:
            collab_channel.recover(ctx)
    elif (item['id'] in ('3.3', '3.4', '3.mutants', '3.mutation', DEBUG, AUDIT, '3.5')
          or item['id'] in direct.REPORTS or item['id'] in paired.PAIRED_SEATS or item['id'] in paired.DECISIONS):
        if ctx.state['tasks'][SYNC].get('frozen') != eda_runner.source_fingerprint(ctx.state):
            raise a.HarnessError('工程与双方 Ready 时版本不一致')
        _check_sources(ctx)
        if item['id'] in paired.PAIRED_SEATS:
            paired.review_delta.attach(ctx, item)
        if item['id'] == '3.3' and ctx.program.paired_reviews and not ctx.program.direct:
            paired.require_pass(ctx, ctx.state, 'plan')
        if (item['id'] == AUDIT or item['id'] in direct.REPORTS) and ctx.program.paired_reviews:
            assurance.current(ctx, ctx.state)
        if item['id'] == AUDIT and not read_artifact(ctx, GATE)['passed']:
            raise a.HarnessError('执行门槛尚未通过，不能审查')


def redispatch(ctx, target='authors', *, side=None, origin='discussion'):
    review_policy.check_new_round(ctx)
    roots = ctx.program.nodes[target]
    if ctx.state.get('hierarchy', {}).get('repairs'):
        roots = ctx.program.nodes['modules'][-1:]
    elif target == 'authors':
        roots = repair.select(ctx, side, origin)
    ctx.invalidate(roots)
    ctx.state['collab']['round'] += 1
    ctx.state['collab']['workspace']['round'] = ctx.state['collab']['round']
    for key in roots:
        if key in AUTHORS:
            preflight(ctx, ctx.state['tasks'][key])
    return roots


def _sync(ctx, item):
    state = ctx.state
    collab = state['collab']
    work = collab['workspace']
    row = dict(round=collab['round'], batch_id=(_batch(state) or {}).get('batch_id'))
    _check_sources(ctx)
    reuse = collab.get('reuse')
    if reuse and reuse['round'] == row['round']:
        peer = reuse['peer']
        repair.verify(ctx, state, peer)
        if reuse['version'] != collab['author_versions'][peer]:
            raise a.HarnessError('复用版本与派发记录不一致')
        row['reuse'] = reuse
    for key, side in AUTHORS.items():
        author = state['tasks'][key]
        name = _sync_name(side)
        if author.get('outcome') != 'COMPLETE' or author['output_map'].get(name) != a.require_artifact(state, name):
            raise a.HarnessError('尚未收到本轮同步文件 ' + side)
        row[side] = read_artifact(ctx, name)
        if row.get('reuse', {}).get('peer') == key:
            # Previous actions belong to their original batch. Keep existing
            # ownership but never count an old claim as a reply to a new issue.
            row[side]['actions'] = []
    if not collab['messages'] or collab['messages'][-1]['round'] != row['round']:
        if 'reuse' in row and row['reuse']['interface'] != repair.interface(ctx):
            work['blocked'] = ['接口或编译清单变化，需要双方重新确认']
        else:
            collab_workspace.synchronize(work, row, state['issues'])
        row['blocked'] = work['blocked']
        collab['messages'].append(row)
        ctx.artifact('feedback/thread.json', a.canonical(dict(messages=collab['messages'])))
        ctx.artifact('feedback/workspace.json', a.canonical(work))
        if work['blocked']:
            collab['discussions'] += 1
    if work['blocked']:
        reason = '，'.join(work['blocked'])
        _decision(ctx, item, 'discuss', reason)
        if collab['discussions'] >= state['baseline']['configs']['workflow'].get('max_sync_rounds', 6):
            ctx.wait(item, '连续讨论达到上限，请确认分歧后用 --route replan-both 继续。' + reason)
        else:
            redispatch(ctx)
        return
    collab['discussions'] = 0
    if work['batch_id']:
        for key, side in AUTHORS.items():
            state['tasks'][key]['issue_ids'] = [i for r in collab_workspace.current(work)
                                               if side in r['owners'] for i in r['ledger_ids']]
    if ctx.program.subflow:
        from capabilities.verification import hierarchy_integration as integration
        if integration.queue_patches(ctx, item):
            _decision(ctx, item, 'repair', '集成方已提交模块补丁，重新验证受影响子线')
            redispatch(ctx)
            return
        integration.assemble(ctx, item)
    elif state.get('unit_context', {}).get('patch'):
        from capabilities.verification import hierarchy_integration as integration
        integration.apply_patch(ctx, item)
    if ctx.program.paired_reviews:
        repair.freeze(state)
        _, mapping = assurance.check_mapping(ctx.block, state, state['artifacts'])
        collab['scenario_checks'] = {r['id']: r['check_id'] for r in mapping['scenarios']}
    collab['matrix_sha'] = a.require_artifact(state, ACC)['sha256']
    item['frozen'] = eda_runner.source_fingerprint(state)
    if ctx.program.paired_reviews:
        if ctx.program.direct:
            review_policy.begin(ctx, item)
            ctx.artifact(assurance.PROBES, a.canonical(assurance.probes([])), item)
        else:
            review_policy.begin(ctx, state['tasks']['3.plan.gpt'])
    reason = ('复核并沿用 ' + AUTHORS[row['reuse']['peer']] + ' 原始提交，锁定本轮工程'
              if 'reuse' in row else '双方 Ready，锁定同轮设计与验证工程')
    _decision(ctx, item, 'advance', reason, snapshot=item['frozen'])
    ctx.complete(item)


def _after_execution(ctx, item):
    if item['id'] == '3.3' and item['outcome'] == 'PASS':
        return
    gate = eda_runner.acceptance_gate(ctx.block, ctx.state)
    # 上批已进入复测。作者必须等待本次结果产生的新批次。
    ctx.state['collab'].pop('active_batch', None)
    ctx.state['collab']['workspace']['batch_id'] = None
    ctx.artifact(GATE, a.canonical(gate), item)
    ctx.state['tasks'][DEBUG]['gate'] = gate
    selected = None if gate.get('infra_error') else ctx.program.branches['PASS' if gate['passed'] else 'FAIL']
    for key in ctx.program.branches.values():
        if key != selected:
            ctx.state['tasks'][key].update(status='SKIPPED', outcome='NOT_RUN')
    if ctx.program.paired_reviews:
        if selected != AUDIT:
            for key in ('3.mutants', '3.mutation', *ctx.program.nodes.get('reports', [])):
                ctx.state['tasks'][key].update(status='SKIPPED', outcome='NOT_RUN')
        else:
            assurance.after_regression(ctx, item)
    if selected == AUDIT:
        if not ctx.program.paired_reviews:
            review_policy.begin(ctx, ctx.state['tasks'][AUDIT])
        data = ctx.state['collab']
        points = (collab_audit.catalog(data['audits'][-1]['points']) if data['audits']
                  else data.get('prior_points'))
        if points:
            ctx.artifact(collab_audit.CATALOG, a.canonical(points))


def _report(ctx, item, gate):
    data = ctx.state['collab']
    sections = ['# 协作与根因分析报告', '共完成 %d 轮同步、%d 次独立审查，派发 %d 批修复。' %
                (len(data['messages']), len(data['audits']), len(data['batches']))]
    for row in data['messages']:
        sections.append('## 第 %d 轮同步 · %s' % (row['round'], row['batch_id'] or '首次实现'))
        for side, label in [('design', '设计'), ('verification', '验证')]:
            msg = row[side]
            reuse = row.get('reuse', {})
            if reuse and AUTHORS[reuse['peer']] == side:
                label += ' · 沿用原始提交 a%d（%s）' % (reuse['attempt'], reuse['version'])
            sections.append('### ' + label + (' · Ready' if msg['ready'] else ' · 讨论中'))
            sections.append(a.json_block(msg))
    for batch in data['batches']:
        title = '审查批次' if batch.get('origin') == 'audit' else '根因批次'
        sections.extend(['## ' + title + ' ' + batch['batch_id'], a.json_block(batch)])
    work = data['workspace']
    sections.extend(['## 共享白板', a.json_block(work['board']), '## Issue Pool', a.json_block(work['pool']),
                     '## 异步消息与变更记录', a.json_block(work['events'])])
    sections.extend(['## 最终复验', a.json_block(gate)])
    ctx.artifact('docs/协作与根因分析报告.md', '\n\n'.join(sections) + '\n', item)
    sections = ['# 独立功能点审查报告']
    for audit in data['audits']:
        sections.append('## 第 %d 轮 · %s · %d 个功能点' %
                        (audit['round'], audit['verdict'], len(audit['points'])))
        if audit['batch_id']:
            sections.append('修复批次 ' + audit['batch_id'])
        for p in audit['points']:
            sections.extend(['### %s · %s · %s' % (p['id'], p['requirement_id'], p['verdict']),
                             p['behavior'], p['reason'], '检查项 ' + ', '.join(p['check_ids']),
                             a.table(['材料', '定位'], [[label, p[k] or '缺失'] for label, k in zip(
                                 ('原文', '设计报告' if ctx.program.direct else '设计方案', 'RTL', '验证测试点', 'TB 激励', 'Checker', '仿真证据'),
                                 collab_audit.REFS)])])
            if p.get('suggestion'):
                sections.append('建议（不阻塞） ' + p['suggestion'])
    ctx.artifact('docs/独立功能点审查报告.md', '\n\n'.join(sections) + '\n', item)


def _decide(ctx, item):
    state = ctx.state
    gate = eda_runner.acceptance_gate(ctx.block, state)
    if gate != read_artifact(ctx, GATE) or gate != state['tasks'][DEBUG]['gate']:
        raise a.HarnessError('复算结果与本轮执行记录不符')
    if gate.get('infra_error'):
        if state['review_cycles'].get('3.5'):
            ctx.wait(item, '补跑后执行仍异常，请检查工具、资源和证据，恢复后用 --retry 补跑', 'execution')
        else:
            _decision(ctx, item, 'supplement', '执行异常，原工程自动补跑一次')
            state['review_cycles']['3.5'] = 1
            ctx.invalidate(ctx.program.nodes['eda'][:1])
        return
    state['review_cycles']['3.5'] = 0
    audit = collab_audit.current(ctx.block, state) if gate['passed'] else None
    raw = None if gate['passed'] else read_artifact(ctx, BATCH)
    if raw is not None:
        debug = state['tasks'][DEBUG]
        collab_debug.validate(state, debug, raw, a.allowed_sources(state, debug))
        if debug.get('outcome') == 'DIAGNOSED' and raw != collab_debug.syntax_batch(ctx.block, state, gate):
            raise a.HarnessError('自动归因与本轮编译证据不一致')
    batch, reason = collab_debug.account(ctx, gate, raw)
    failed_points = set()
    if audit and not reason:
        reason = collab_audit.account(ctx, audit, batch)
        failed_points = {p['id'] for p in audit['points'] if p['verdict'] == 'FAIL'}
        # 人工追加额度后可能重新进入同一裁决，不重复记录本次审查。
        history = state['collab']['audits']
        attempt = state['tasks'][AUDIT]['attempt']
        if not history or history[-1]['attempt'] != attempt:
            history.append(dict(audit, attempt=attempt, round=state['collab']['round'],
                                batch_id=batch['batch_id'] if failed_points else None))
    work = state['collab']['workspace']
    collab_workspace.results(work, state['issues'], collab_debug.observed_failures(state, gate), failed_points)
    ctx.artifact('feedback/workspace.json', a.canonical(work))
    if audit:
        paired.write_suggestions(ctx)
    if review_policy.exhausted(ctx) and (reason or not audit or audit['verdict'] != 'PASS'):
        findings = [[row.get('requirement_id') or ', '.join(row['check_ids']),
                     row['root_cause'], '修复后复核 ' + ', '.join(row['check_ids'])]
                    for row in batch['issues']]
        findings.extend([check, '本轮检查未通过', '核对原始执行证据'] for check in batch['deferred'])
        review_policy.stop(ctx, item, '独立功能审查' if audit else '工程验证',
                           findings or [['3.5', reason, '核对未解决的问题']])
        return
    if reason:
        _decision(ctx, item, 'human', reason)
        ctx.wait(item, reason)
    elif audit and audit['verdict'] == 'PASS':
        if ctx.program.subflow:
            from capabilities.verification import hierarchy_integration as integration
            integration.verify(ctx.block, state)
            integration.report(ctx, item)
        _decision(ctx, item, 'advance', '执行及独立审查通过，全部功能点与问题已复核')
        _report(ctx, item, gate)
        if ctx.program.paired_reviews:
            ctx.complete(item)
        else:
            verify.freeze_delivery(ctx, item)
    else:
        collab = state['collab']
        if ctx.program.subflow:
            from capabilities.verification import hierarchy_integration as integration
            integration.route(ctx, batch, audit)
        collab['batches'].append(batch)
        collab['active_batch'] = batch['batch_id']
        collab_workspace.enqueue(work, batch)
        collab['source_files'] = {n: e['sha256'] for n, e in state['artifacts'].items()
                                  if n.startswith('engineering/') and e['task_id'] != SYNC}
        collab['evidence'] = {n: e['sha256'] for n, e in state['artifacts'].items()
                              if a._diagnostic_evidence(n) or n == GATE}
        ctx.artifact('feedback/batch.json', a.canonical(batch))
        archive = 'batches/' + batch['batch_id'] + '/'
        ctx.artifact(archive + 'batch.json', a.canonical(batch))
        if audit:
            ctx.artifact(archive + AUDIT_REPORT, a.Store(ctx.block).get(state['artifacts'][AUDIT_REPORT]['sha256']))
        for name, sha in collab['evidence'].items():
            ctx.artifact(archive + name, a.Store(ctx.block).get(sha))
        # Ambiguous diagnosis or deferred issues need both authors. A clear
        # audit gap can be repaired by the named owner with all checks intact.
        side = None if batch['deferred'] else repair.owner(batch['issues'])
        judged = item.copy()
        roots = redispatch(ctx, side=side, origin=batch.get('origin', 'debug'))
        recipients = [AUTHORS[k] for k in roots if k in AUTHORS] or list(AUTHORS.values())
        _decision(ctx, judged, 'repair', ('审查缺口' if audit else '根因') + '和证据已进入问题池，等待责任方认领',
                  batch_id=batch['batch_id'], batches={name: _ledger_ids(batch) for name in recipients})


def execute(ctx, item, remaining=1):
    if item['id'] == DEBUG and ctx.program.paired_reviews:
        batch = collab_debug.syntax_batch(ctx.block, ctx.state, item['gate'])
        if batch and not item.get('resource_blocker') and item.get('charged_attempt') != item['attempt']:
            record_inputs(ctx, item)
            collab_debug.validate(ctx.state, item, batch, a.allowed_sources(ctx.state, item))
            ctx.artifact(BATCH, a.canonical(batch), item)
            item['outcome'] = 'DIAGNOSED'
            _decision(ctx, item, 'repair', '已从本次 VCS 日志定位单个语法错误文件，省略模型诊断')
            ctx.complete(item)
            return
    if item['id'] == '3.mutants' and assurance.reuse_plan(ctx, item):
        return
    if item['kind'] == 'agent':
        finish_agent(ctx, item, agent_runner.execute_task(ctx, item))
    elif item['id'] in paired.DECISIONS:
        paired.resolve(ctx, item)
    elif item['id'] == SYNC:
        _sync(ctx, item)
    elif item['id'] == '3.mutation':
        assurance.execute(ctx, item)
    elif item['kind'] == 'eda':
        verify.execute(ctx, item)
        _after_execution(ctx, item)
    else:
        _decide(ctx, item)


def finish_agent(ctx, item, record):
    if item.get('outcome') != 'COMPLETE':
        reason = item.get('error') or record['packet']['notes'] or '提交阻塞'
        ctx.wait(item, reason, 'spec' if reason.lstrip().startswith('SPEC') else 'execution')
        return
    ctx.complete(item, record['sha256'])
    if item['id'] in paired.PAIRED_SEATS:
        report = read_artifact(ctx, item['outputs'][0])
        item['verdict'] = report['verdict']
        _decision(ctx, item, 'advance', 'GPT 评审报告已锁定，等待程序核验')
        return
    if item['id'] in direct.REPORTS:
        _decision(ctx, item, 'advance', '本轮实测报告已提交')
        return
    reason = {'2.criteria': '必测场景已冻结', '3.mutants': '变异计划已锁定，等待隔离执行',
              DEBUG: '根因批次已提交，等待复算', AUDIT: '独立审查已提交，等待裁决'}.get(
        item['id'], '本侧提交完成，等待双方同步')
    _decision(ctx, item, 'advance', reason)


def on_error(ctx, item, reason):
    if item['id'] == '3.mutation':
        ctx.wait(item, reason, 'execution')
    elif item['kind'] == 'eda':
        if item.get('status') != 'DONE':
            verify.on_error(ctx, item, reason)
            _after_execution(ctx, item)
        else:
            ctx.wait(ctx.state['tasks']['3.5'], reason, 'execution')
    else:
        ctx.wait(item, reason, 'execution')


def resume_route(ctx, route, resolution):
    tasks = ctx.state['tasks']
    if ctx.program.subflow and tasks['2.units']['status'] != 'DONE':
        raise a.HarnessError('子模块尚未通过验收。请在等待的子线上使用 --unit，或重试当前拆分任务')
    wait = ctx.state.get('wait') or {}
    if wait.get('task_id') == '3.5' and wait['category'] == 'decision':
        raise a.HarnessError('当前批次未获派发，不能跳过裁决。达到修复上限时请用 --issue 和 --extra-repairs 追加轮次')
    if route == 'retest':
        if tasks[SYNC]['status'] != 'DONE':
            raise a.HarnessError('双方未共同 Ready，不能重跑验证')
        preflight(ctx, tasks['3.3'])
        ctx.invalidate(ctx.program.nodes['eda'][:1])
    elif route in ('replan-both', 'replan-design', 'replan-verification', 'replan-interface'):
        if tasks['1']['status'] != 'DONE':
            raise a.HarnessError('请先完成输入检查')
        if ctx.program.paired_reviews and tasks['2.criteria']['status'] != 'DONE':
            raise a.HarnessError('必须先完成输入语义检查和场景冻结')
        review_policy.check_new_round(ctx)
        collab = ctx.state['collab']
        collab['discussions'] = 0
        if wait.get('task_id') in paired.DECISIONS and collab.get('reviews'):
            latest = collab['reviews'][-1]
            if latest['verdict'] == 'FAIL' and wait['task_id'] == '3.' + latest['stage']:
                paired.prepare_repair(ctx, latest)
        if not _batch(ctx.state):
            collab.pop('evidence', None)
            collab.pop('source_files', None)
        ctx.artifact('feedback/resolution.json', a.canonical(dict(resolution=resolution, route=route)))
        side = route.split('-')[1] if route in ('replan-design', 'replan-verification') else None
        redispatch(ctx, side=side, origin='manual')
    else:
        raise a.HarnessError('collab 由设计和验证自行决定修复，请使用 replan-both 或 retest')
