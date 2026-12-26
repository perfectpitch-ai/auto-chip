"""Freeze physical inputs once. Paired collab checks semantics in the criteria job."""
from capabilities import artifacts as a, scope
from capabilities.agents import agent_runner
from . import ORIGINALS, task

DOCUMENTS = ['docs/共同输入基线.md', 'docs/输入问题清单.md']


def definitions():
    return [task('1', 'agent', 'input-check', 'input_check', [], ORIGINALS, DOCUMENTS,
                 'SPEC 必须提供；检查实际启用的输入、版本、引用与必要信息。未提供可选文档不阻塞；缺失关键行为或验收依据须由人工回补已提供原文（可补入 SPEC）。')]


def precheck_tasks():
    return [task('1', 'decision', 'scheduler', '', [], ORIGINALS, DOCUMENTS,
                 '校验输入文件和批准范围，内容检查与必测场景提取共同进行。')]


def _inventory(ctx, item):
    # snapshot() has checked configured paths, nonempty UTF-8 and image types.
    # Verify the immutable bytes too. Never present a file check as semantic approval.
    base = ctx.state['baseline']
    files = a.allowed_sources(ctx.state, item)
    store = a.Store(ctx.block)
    for sha in files.values():
        store.get(sha)
    entries = a.table(['来源', '状态', 'SHA-256'],
                      [[key, status, base['inputs'].get(key, '—')] for key, status in base['input_scope'].items()])
    note = '文件校验通过。条款、引用、冲突及验收依据由独立场景编制任务 2.criteria 核查，未通过前禁止进入设计。'
    ctx.artifact(DOCUMENTS[0], a.render('共同输入基线', {
        '文档版本与检查范围': a.json_block(files), '实际提供的输入、版本与未提供项': entries,
        '检查结论': note, '阻塞问题与处置': '文件层无阻塞。原文问题需人工处理，详见运行状态与人工介入说明。'}), item)
    ctx.artifact(DOCUMENTS[1], a.render('输入问题清单', {
        '检查范围': '已配置的文档、附图及批准范围。缺省文件不作验收承诺。',
        '问题编号与原文位置': '文件层未发现问题。', '问题及影响': '尚未判断功能语义。',
        '需修改的原始文档': '如有语义阻塞，以 2.criteria 的反馈为准。', '复查结果': note}), item)


def execute(ctx, item, remaining=1):
    submission = None
    if item['kind'] == 'decision':
        _inventory(ctx, item)
    else:
        record = agent_runner.execute_task(ctx, item)
        if item['outcome'] != 'COMPLETE':
            ctx.wait(item, item.get('error') or record['packet']['notes'] or '输入检查阻塞', 'input')
            return
        submission = record['sha256']
    pinned = ctx.state['baseline'].get('scope_sha')
    if pinned:
        ctx.artifact(scope.KEY, a.Store(ctx.block).get(pinned), item)
    ctx.complete(item, submission)
    ctx.decision_record(item, dict(action='advance', verdict=None, reason=item['purpose']))


def on_error(ctx, item, reason):
    ctx.wait(item, reason, 'input' if '输入' in reason else 'execution')
