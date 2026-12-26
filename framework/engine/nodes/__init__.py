"""阶段共用的任务合同和独立评审组件。"""

from capabilities import artifacts as a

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


def record_inputs(ctx, item):
    """Snapshot actual inputs for EDA, deterministic diagnosis and reused plans."""
    contract = {k: item[k] for k in ('id', 'role', 'kind', 'attempt', 'outputs', 'basis_hash', 'purpose')}
    contract.update(input_files=a.allowed_sources(ctx.state, item), review_options=[], submission_correction=None)
    if item.get('handoffs'):
        contract['handoffs'] = item['handoffs']
    a.validate(contract, a.read_json(ctx.framework/'schemas/task.schema.json'))
    a.write_json(a.task_directory(ctx.block, ctx.state, item)/'task.json', contract)


def verify_files(ctx, names):
    """Shared handoff guard for plan approval, author reuse and review."""
    for name in names:
        expected = a.require_artifact(ctx.state, name)['sha256']
        path = a.artifact_path(ctx.run_dir, name)
        if path.is_symlink() or not path.is_file() or a.digest(path.read_bytes()) != expected:
            raise a.HarnessError('已提交材料被修改或丢失 ' + name)


def read_artifact(ctx, name):
    from contracts import loads
    return loads(a.Store(ctx.block).get(a.require_artifact(ctx.state, name)['sha256']))
