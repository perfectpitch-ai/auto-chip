"""阶段共用的任务合同和独立评审组件。"""

ORIGINALS = ['?input:requirements', 'input:spec', '?input:design_constraints', '?input:verification_constraints']


def task(task_id, kind, role, role_type, deps, sources, outputs, purpose, **extra):
    """任务定义属于阶段；runner 只执行此处给出的授权合同。"""
    return dict(id=task_id, kind=kind, role=role, role_base=role, role_type=role_type,
                deps=list(deps), sources=list(sources), outputs=list(outputs), purpose=purpose,
                status='PENDING', attempt=1, **extra)


def review_group(group, role_prefix, role_type, deps, sources, options, purpose, decision):
    """严格组三席各自提交，只有程序裁决节点能汇合。"""
    seats = [task(f'{group}.r{i}', 'review', f'{role_prefix}-{i}', role_type,
                  deps, sources, [], purpose, review_options=list(options), review_group=group)
             for i in range(1, 4)]
    return seats + [task(group, 'decision', 'scheduler', '', [t['id'] for t in seats],
                         [], [], decision, review_group=group)]
