"""Independent reviews of a Ready revision and its final acceptance evidence."""
import re

from contracts import loads
from core import artifacts as a, agent_runner, collab_review, review_delta
from workflow.authorization import PAIRED_SEATS
from . import ORIGINALS, task, assurance
from .stage2_plan import DP, VP, ACC

FEEDBACK = 'feedback/paired-review.json'
REPORT = 'docs/双审记录.md'
HISTORY = 'contracts/paired-reviews.json'
DECISIONS = {'3.plan', '3.exit'}
FAMILIES = ('gpt', 'gemini')


def tasks(phase):
    from . import stage23_collab as collab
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
    seats = []
    for family in FAMILIES:
        key = group + '.' + family
        seats.append(task(key, 'agent', key, 'collab_' + phase + '_review', [dep],
                          sources, ['contracts/' + key + '.json'], purpose))
    return seats + [task(group, 'decision', 'scheduler', '', [s['id'] for s in seats],
                         [s['outputs'][0] for s in seats], [assurance.PROBES] if phase == 'plan' else [], '汇总两份报告，任何未通过都不能放行。')]


def read_report(block, state, seat, entries):
    name = seat['outputs'][0]
    entry = entries.get(name)
    if not entry or entry['task_id'] != seat['id'] or entry['attempt'] != seat['attempt']:
        raise a.HarnessError('缺少本次评审报告 ' + name)
    report = loads(a.Store(block).get(entry['sha256']))
    collab_review.validate(block, state, seat, report)
    return report


def current(ctx, state, phase):
    """Recheck the exact revision and both model receipts, also during frozen delivery."""
    reports, models, issues = {}, {}, []
    for family in FAMILIES:
        key = '3.' + phase + '.' + family
        seat = state['tasks'][key]
        name = 'contracts/' + key + '.json'
        entry = a.require_artifact(state, name)
        record = seat.get('record', {})
        if (seat['status'] != 'DONE' or seat.get('outcome') != 'COMPLETE'
                or seat.get('output_map', {}).get(name) != entry
                or record.get('artifacts', {}).get(name) != entry
                or record.get('packet', {}).get('basis_hash') != seat.get('basis_hash')
                or record.get('sha256') != seat.get('submission_hash')
                or a.read_json(a.task_directory(ctx.block, state, seat)/'submission.json') != record
                or a.digest(a.artifact_path(ctx.run_dir, name).read_bytes()) != entry['sha256']):
            raise a.HarnessError('评审报告未完成或版本不一致 ' + key)
        if ctx.agent_backend is None:
            agent_runner.check_paired_identity(state, seat)
        audit = seat['record'].get('model_audit') or {}
        models[family] = audit.get('actual_model')
        report = read_report(ctx.block, state, seat, seat['output_map'])
        reports[family] = report
        issues.extend(dict(issue, reviewer=family) for issue in report['issues'])
    passed = all(r['verdict'] == 'PASS' for r in reports.values())
    return dict(stage=phase, round=state['collab']['round'], verdict='PASS' if passed else 'FAIL',
                reports=reports, models=models, issues=issues)


def require_pass(ctx, state, phase):
    item = state['tasks']['3.' + phase]
    result = current(ctx, state, phase)
    if (result['verdict'] != 'PASS' or item.get('verdict') != 'PASS'
            or item['status'] != 'DONE' or item.get('submission_hash') != a.digest(result)):
        raise a.HarnessError('双审尚未全部通过 ' + phase)
    return dict(verdict='PASS', models=result['models'],
                suggestions=sum(i['severity'] == 'P2' for i in result['issues']), reports={
        key: state['artifacts']['contracts/3.' + phase + '.' + key + '.json']['sha256']
        for key in FAMILIES})


def author_revision(block, state, side, message):
    """A current plan defect is separate from ownership of the last EDA failure."""
    feedback = state['artifacts'].get(FEEDBACK)
    history = state['collab'].get('reviews', [])
    if not feedback or not history or feedback['task_id'] != 'system':
        return False
    last = history[-1]
    if last['stage'] != 'plan' or last['verdict'] != 'FAIL':
        return False
    shared = loads(a.Store(block).get(feedback['sha256']))
    if shared['round'] != last['round'] or shared['stage'] != 'plan':
        return False
    def cited(key):
        return key and re.search(r'(?<![A-Za-z0-9_.-])' + re.escape(key) + r'(?![A-Za-z0-9_-]|\.[A-Za-z0-9])', message)

    return any(collab_review.blocking(i) and i['suggested_side'] in (side, 'both')
               and (cited(i['requirement_id']) or cited(i['scenario_id']))
               for i in last['issues'])


def prepare_repair(ctx, result):
    review_delta.remember(ctx, result)
    fields = ('reviewer', 'severity', 'category', 'scenario_id', 'requirement_id', 'check_ids',
              'suggested_side', 'problem', 'action', 'mechanism_id', 'change_reason')
    feedback = [{k: issue[k] for k in fields if k in issue} for issue in result['issues']]
    ctx.artifact(FEEDBACK, a.canonical(dict(stage=result['stage'], round=result['round'], issues=feedback,
                                            batches=review_delta.batches(result['issues']))))


def resolve(ctx, item):
    from . import stage23_collab as collab
    from .stage3_verify import freeze_delivery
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
    if result['verdict'] == 'FAIL':
        # Preserve attributed evidence for the owner. Authors receive only shared findings.
        prepare_repair(ctx, result)
        feedback = result['issues']
        reason = f"{label}未通过，合并 {len(feedback)} 条问题，双方修订后重新双审"
        failures = sum(r['stage'] == phase and r['verdict'] == 'FAIL' for r in history)
        limit = state['baseline']['configs']['workflow']['total_repair_limit']
        if failures > limit:
            ctx.wait(item, reason + '。达到自动修复上限，请核对后用 --route replan-both 继续。')
            return
        ctx.decision_record(item, dict(action='repair', verdict='FAIL', reason=reason,
                                       batch_id=archive.split('/')[-1]))
        collab._redispatch(ctx)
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
        require_pass(ctx, state, 'plan')
        assurance.current(ctx, state)
    ctx.decision_record(item, dict(action='advance', verdict='PASS', reason=label + '两席均通过'))
    if phase == 'exit':
        freeze_delivery(ctx, item, submission_hash=a.digest(result))
    else:
        ctx.complete(item, a.digest(result))


def summary(ctx):
    """Keep review findings separate from the Debug and SPEC audit issue pool."""
    history = ctx.state['collab'].get('reviews', [])
    if not history:
        return {}
    return dict(paired_reviews={
        'report': str(a.artifact_path(ctx.run_dir, REPORT)),
        'rounds': [dict(stage=r['stage'], round=r['round'], verdict=r['verdict'],
                        reviewers={key: v['verdict'] for key, v in r['reports'].items()},
                        issue_count=len(r['issues'])) for r in history],
        'latest_issues': history[-1]['issues'],
    })


def render(history):
    lines = ['# 协作双审记录', '每轮两份独立报告均通过才可继续。原始报告见同一运行或交付目录下的 interface/paired-reviews.json。']
    for result in history:
        label = '方案评审' if result['stage'] == 'plan' else '出口一致性检查'
        lines.append(f"## 第 {result['round']} 轮 · {label} · {result['verdict']}")
        for family, report in result['reports'].items():
            name = result['models'][family] or family
            lines.extend([f"### {name} · {report['verdict']}", report['summary']])
            if report['issues']:
                lines.append(a.table(['等级', '分类', '场景', '条款', '检查项', '建议责任方', '问题', '修复要求', '依据'],
                                     [[x['severity'], x['category'], x['scenario_id'] or '—', x['requirement_id'], ', '.join(x['check_ids']), x['suggested_side'],
                                       x['problem'], x['action'], ', '.join(x['evidence_refs'])]
                                      for x in report['issues']]))
    return '\n\n'.join(lines) + '\n'
