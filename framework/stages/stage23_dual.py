"""合并方案与实现。两位作者各自从 SPEC 做到定稿，复用原有对齐与 EDA 返修逻辑。"""
from . import stage2_plan as plan, stage3_verify as verify
from .stage1_input import ORIGINALS, task


CHECK = '3.5.check'


def definitions():
    authors = plan.author_tasks()
    implementations = verify.implementation_tasks()
    # 同一侧沿用角色标识和会话。role_type 只选择当前工作的操作说明。
    for item in authors + implementations:
        if item['kind'] != 'agent':
            continue
        side = item['role_type'].split('_')[0]
        item.update(role=side, role_base=side)
        originals = ORIGINALS[:3] if side == 'design' else ORIGINALS
        engineering = 'engineering/' + side
        if item['id'] in ('2.1','2.2'):
            item['outputs'].append(engineering + '/*')
            item['purpose'] += (' 先独立完成方案，再按方案写出首版完整 RTL 并自查。' if side == 'design'
                                else ' 先独立完成验证方案和矩阵，再实现首版完整 TB、参考模型、检查器和自检。')
        elif item['id'].startswith('2.3.'):
            item['sources'] += originals + [engineering + ':*']
            item['purpose'] += ' 结合本侧实际工程核对约定。此步只交约定和任务指定的文档，代码调整留到定稿。'
        else:
            item['deps'] = ['2.3.confirm']
            item['sources'] += originals + [plan.REQ, plan.OBS, engineering + ':*']
            if side == 'verification':
                item['sources'].append(plan.ACC)
            item['purpose'] = ('对照 SPEC、本侧方案与双方确认的接口逐项复核已有工程，完成必要调整。'
                               '不受影响的文件原样保留，交付完整工程和本侧实现问题清单。')

    # 验证作者可以用真实执行证据归因，不能接收设计源码、私有方案或修复记录。
    sources = ORIGINALS + [plan.VP, plan.OBS, plan.ACC, 'engineering/verification:*',
                           'diagnostic-evidence:*', '?'+verify.VERIFICATION_ISSUES, '?docs/验证修复记录.md',
                           'issues/design-status.json', '?issues/verification-impl.json',
                           '?docs/构建与接口检查记录.md', '?docs/验证环境自检记录.md',
                           '?docs/执行结果报告.md', '?docs/覆盖率报告.md']
    return authors + implementations + [
        task(CHECK, 'review', 'verification', 'verification_check',
             ['3.1','3.2','3.3','3.4'], sources, [],
             '由原验证作者对照 SPEC、观测约定、本侧工程和本轮执行证据逐项诊断，提出修复归因或确认就绪。',
             review_group='3.5', review_options=verify.RESULT_OPTIONS.copy()),
        task('3.5', 'decision', 'scheduler', '', [CHECK], [], [],
             '重算验收条件、核对验证作者的诊断，按问题派发修复或冻结交付。', review_group='3.5'),
    ]
