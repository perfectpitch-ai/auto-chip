"""Independent reviews of a Ready revision and its final acceptance evidence."""
from capabilities import artifacts as a
from capabilities.agents import agent_runner
from capabilities.review import collab_review, review_delta
from capabilities.agents.collab_submission import PAIRED_FEEDBACK as FEEDBACK, read_report
from engine.authorization import PAIRED_SEATS
from . import ORIGINALS, task, assurance, repair, review_policy
from .planning import DP, VP, ACC

REPORT = 'docs/评审记录.md'
SUGGESTIONS = 'docs/评审建议.md'
HISTORY = 'contracts/paired-reviews.json'
DECISIONS = {'3.plan', '3.exit'}


def tasks(phase):
    from . import collaboration as collab
    group = '3.' + phase
    sources = ORIGINALS + [DP, VP, ACC, 'engineering:*', assurance.CRITERIA, assurance.MAPPING]
    if phase == 'plan':
        dep = collab.SYNC
        purpose = '对照原文、两侧方案、验收矩阵和工程，独立找出错漏与双方共同误解。'
    else:
        dep = '3.5'
        sources += ['diagnostic-evidence:*', collab.GATE, collab.AUDIT_REPORT,
                    assurance.SCENARIOS, assurance.PROBES, assurance.MUTANTS, assurance.MUTATION, assurance.RAW]
        purpose = '逐条核对实际实现、刺激、判据与本轮实测见证，判定是否足以验收。'
    key = group + '.gpt'
    name = 'contracts/' + key + '.json'
    return [task(key, 'agent', key, 'collab_' + phase + '_review', [dep],
                 sources, [name], purpose),
            task(group, 'decision', 'scheduler', '', [key], [name],
                 [assurance.PROBES] if phase == 'plan' else [], '核验本轮 GPT 评审报告与版本，通过后放行。')]


def current(ctx, state, phase):
    """Verify the current GPT receipt and report again at frozen delivery."""
    group = '3.' + phase
    key = group + '.gpt'
    seat = state['tasks'][key]
    name = 'contracts/' + key + '.json'
    entry = a.require_artifact(state, name)
    record = seat.get('record', {})
    if (state['tasks'][group]['deps'] != [key] or seat['status'] != 'DONE'
            or seat.get('outcome') != 'COMPLETE'
            or seat.get('output_map') != {name: entry}
            or record.get('artifacts') != {name: entry}
            or record.get('packet', {}).get('basis_hash') != seat.get('basis_hash')
            or record.get('sha256') != seat.get('submission_hash')
            or a.read_json(a.task_directory(ctx.block, state, seat)/'submission.json') != record
            or a.digest(a.artifact_path(ctx.run_dir, name).read_bytes()) != entry['sha256']):
        raise a.HarnessError('评审报告未完成或版本不一致 ' + key)
    if ctx.agent_backend is None:
        agent_runner.check_paired_identity(state, seat)
    model = (record.get('model_audit') or {}).get('actual_model')
    report = read_report(ctx.block, state, seat, seat['output_map'])
    if seat.get('verdict') != report['verdict']:
        raise a.HarnessError('评审结论与原始报告不一致 ' + key)
    # Keep the keyed report format for historical viewers and issue tracking.
    return dict(stage=phase, round=state['collab']['round'], verdict=report['verdict'],
                reports={'gpt': report}, models={'gpt': model},
                issues=[dict(issue, reviewer='gpt', disposition=collab_review.disposition(issue))
                        for issue in report['issues']])


def require_pass(ctx, state, phase):
    item = state['tasks']['3.' + phase]
    result = current(ctx, state, phase)
    if (result['verdict'] != 'PASS' or item.get('verdict') != 'PASS'
            or item['status'] != 'DONE' or item.get('submission_hash') != a.digest(result)):
        raise a.HarnessError('GPT 评审尚未通过 ' + phase)
    return dict(verdict='PASS', models=result['models'],
                suggestions=sum(i['disposition'] == 'advisory' for i in result['issues']),
                reports={'gpt': state['artifacts']['contracts/3.' + phase + '.gpt.json']['sha256']})


def prepare_repair(ctx, result):
    review_delta.remember(ctx, result)
    fields = ('reviewer', 'severity', 'category', 'scenario_id', 'requirement_id', 'check_ids',
              'suggested_side', 'problem', 'action', 'mechanism_id', 'change_reason')
    required = [i for i in result['issues'] if collab_review.blocking(i)]
    feedback = [{k: issue[k] for k in fields if k in issue} for issue in required]
    ctx.artifact(FEEDBACK, a.canonical(dict(stage=result['stage'], round=result['round'], issues=feedback,
                                            batches=review_delta.batches(required))))


def resolve(ctx, item):
    from . import collaboration as collab
    from .verification import freeze_delivery
    state = ctx.state
    phase = item['id'].split('.')[1]
    result = current(ctx, state, phase)
    history = state['collab'].setdefault('reviews', [])
    if not history or history[-1] != result:
        history.append(result)
    item['verdict'] = result['verdict']
    label = '方案评审' if phase == 'plan' else '出口一致性检查'
    archive = f"batches/pair-{phase}-a{item['attempt']}"
    ctx.artifact(archive + '/result.json', a.canonical(result))
    # Keep the owner's report readable even when the repair limit stops the run.
    ctx.artifact(HISTORY, a.canonical(history))
    ctx.artifact(REPORT, render(history))
    write_suggestions(ctx)
    if result['verdict'] == 'FAIL':
        # Preserve attributed evidence for the owner. Authors receive only shared findings.
        required = [i for i in result['issues'] if collab_review.blocking(i)]
        if review_policy.stop(ctx, item, label, [[i['requirement_id'], i['problem'], i['action']] for i in required]):
            return
        prepare_repair(ctx, result)
        reason = f"{label}未通过，合并 {len(required)} 条必修问题，修订后重新评审"
        failures = sum(r['stage'] == phase and r['verdict'] == 'FAIL' for r in history)
        limit = state['baseline']['configs']['workflow']['total_repair_limit']
        target = ctx.program.routes.target(ctx.program.groups[item['id']], failures, limit)
        if target == 'pause':
            ctx.wait(item, reason + '。工作流要求暂停或达到自动修复上限，请核对后用 --route replan-both 继续。')
            return
        ctx.decision_record(item, dict(action='repair', verdict='FAIL', reason=reason,
                                       batch_id=archive.split('/')[-1]))
        collab.redispatch(ctx, target, side=repair.review_owner(result), origin=phase)
        return
    review_delta.remember(ctx, result)
    if phase == 'plan':
        ctx.artifact(assurance.PROBES, a.canonical(assurance.probes(history)), item)
    if phase == 'plan' and FEEDBACK in state['artifacts']:
        # All corrections have now been checked in the shared revision. Keep history
        # in the archived reports without re-sending obsolete findings on new bugs.
        state['artifacts'].pop(FEEDBACK)
        a.artifact_path(ctx.run_dir, FEEDBACK).unlink(missing_ok=True)
    if phase == 'exit':
        if not ctx.program.direct:
            require_pass(ctx, state, 'plan')
        assurance.current(ctx, state)
    ctx.decision_record(item, dict(action='advance', verdict='PASS', reason=label + '通过，已核验 GPT 报告'))
    if phase == 'exit':
        freeze_delivery(ctx, item, submission_hash=a.digest(result))
    else:
        ctx.complete(item, a.digest(result))


def write_suggestions(ctx):
    """Keep a single owner-facing list even when a later revision omits an idea."""
    data = ctx.state['collab']
    rows = [[r['round'], '方案' if r['stage'] == 'plan' else '出口', i['requirement_id'],
             i['problem'], i['action']]
            for r in data.get('reviews', []) for i in r['issues']
            if collab_review.disposition(i) == 'advisory']
    rows.extend([audit['round'], '独审', p['requirement_id'], p['behavior'], p['suggestion']]
                for audit in data['audits'] for p in audit['points'] if p.get('suggestion'))
    if rows:
        rows.sort(key=lambda row: (row[0], ('方案', '独审', '出口').index(row[1])))
        ctx.artifact(SUGGESTIONS, '# 评审建议\n\n以下建议供参考，不要求返修。\n\n' +
                     a.table(['协作轮次', '环节', '条款', '关注点', '建议'], rows) + '\n')


def summary(ctx):
    """Keep review findings separate from the Debug and SPEC audit issue pool."""
    history = ctx.state['collab'].get('reviews', [])
    if not history:
        return {}
    path = REPORT if REPORT in ctx.state['artifacts'] else 'docs/双审记录.md'
    return dict(paired_reviews={
        'report': str(a.artifact_path(ctx.run_dir, path)),
        'review_round': len(review_policy.rounds(ctx.state['collab'])),
        'review_limit': review_policy.limit(ctx),
        'suggestions': (str(a.artifact_path(ctx.run_dir, SUGGESTIONS))
                        if SUGGESTIONS in ctx.state['artifacts'] else None),
        'rounds': [dict(stage=r['stage'], round=r['round'], verdict=r['verdict'],
                        reviewers={key: v['verdict'] for key, v in r['reports'].items()},
                        issue_count=len(r['issues'])) for r in history],
        'latest_issues': history[-1]['issues'],
    })


def render(history):
    lines = ['# 协作评审记录', 'GPT 独立评审，程序核验本轮结论及交付证据。历次报告见 interface/paired-reviews.json。']
    rows = []
    for phase, name in [('plan', '方案'), ('exit', '出口')]:
        for family in sorted({key for r in history if r['stage'] == phase for key in r['reports']}):
            for row in review_delta.ledger(history, phase, family):
                updates = ' → '.join(f"R{n} {grade}" for n, grade in row['changes'])
                status = (f"第 {row['closed_round']} 轮通过，未再报告" if row['status'] == 'closed'
                          else f"第 {row['round']} 轮报告")
                rows.append([row['id'], name, family, row['scenario_id'] or row['requirement_id'],
                             updates, status, row.get('change_reason', '')])
    if rows:
        lines.extend(['## 同类问题跟踪', a.table(['编号', '环节', '评审', '场景或条款', '等级变化', '最近状态', '改级依据'], rows)])
    for result in history:
        label = '方案评审' if result['stage'] == 'plan' else '出口一致性检查'
        lines.append(f"## 协作第 {result['round']} 轮 · {label} · {result['verdict']}")
        for family, report in result['reports'].items():
            name = result['models'][family] or family
            lines.extend([f"### {name} · {report['verdict']}", report['summary']])
            if report['issues']:
                lines.append(a.table(['处置', '分类', '场景', '条款', '检查项', '责任方', '问题', '处理方式', '依据'],
                                     [['必修' if collab_review.blocking(x) else
                                       ('必须实测' if x['category'] == 'empirical' else '建议'), x['category'], x['scenario_id'] or '—', x['requirement_id'], ', '.join(x['check_ids']), x['suggested_side'],
                                       x['problem'], x['action'], ', '.join(x['evidence_refs'])]
                                      for x in report['issues']]))
    return '\n\n'.join(lines) + '\n'
