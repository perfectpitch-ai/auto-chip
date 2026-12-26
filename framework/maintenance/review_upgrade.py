"""Explicit, fail-closed migration of a stopped collab plan review."""
from contracts import loads
from capabilities.agents import agent_runner
from capabilities import artifacts as a
from capabilities.verification import collab_criteria
from engine.nodes import assurance, paired, collaboration as collab, review_policy
from engine import driver


# No changes to workflow definitions, Base, EDA, validators for the retained
# input/criteria tasks, or the sign-off policy are part of this migration.
REVIEW_FILES = {
    'AGENTS.md', 'harness.py', 'engine/controller.py', 'engine/driver.py', 'maintenance/review_upgrade.py',
    'capabilities/artifacts.py', 'capabilities/agents/agent_runner.py', 'capabilities/agents/reviewer_chat.py',
    'capabilities/review/collab_review.py', 'capabilities/review/review_delta.py', 'capabilities/agents/collab_submission.py',
    'engine/nodes/paired.py', 'engine/nodes/collaboration.py', 'engine/nodes/assurance.py',
    'roles/collab_design.md', 'roles/collab_verification.md',
    'roles/collab_plan_review.md', 'roles/collab_exit_review.md',
    'schemas/collab-review.schema.json', 'schemas/submission.schema.json', 'schemas/task.schema.json',
}


def _compatible_release(ctx, previous, latest):
    from engine.controller import framework_files
    baseline = ctx.state['baseline']
    if dict(latest, framework_hash=baseline['framework_hash']) != baseline:
        raise a.HarnessError('评审升级不允许同时更改输入、批准范围或配置')
    old, new = framework_files(previous), framework_files(ctx.framework)
    if a.digest(old) != baseline['framework_hash']:
        raise a.HarnessError('旧框架目录与原运行版本不匹配')
    changes = sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))
    forbidden = [name for name in changes if name not in REVIEW_FILES and not name.startswith('tests/')]
    if forbidden or not changes:
        raise a.HarnessError('评审升级范围不符 ' + ', '.join(forbidden))
    tasks = ctx.state['tasks']
    fields = ('kind', 'role_type', 'role_base', 'deps', 'sources', 'outputs')
    program = ctx.program
    saved = a.read_json(ctx.run_dir / 'config.snapshot.json')['workflow']
    if (tasks.keys() != program.tasks.keys() or saved.get('sequence') != program.sequence
            or saved.get('handoffs') != program.handoffs.rules
            or saved.get('checkpoints') != program.checkpoints
            or saved.get('on_failure') != program.on_failure
            or any(tasks[key].get(f) != contract.get(f)
                   for key, contract in program.tasks.items() for f in fields)):
        raise a.HarnessError('任务、权限或交接定义变化，不能沿用原检查点')
    return dict(from_framework=baseline['framework_hash'], to_framework=a.digest(new),
                changes=changes, retained_epoch=ctx.state['epoch'])


def resume(ctx, previous, latest, resolution):
    state = ctx.state
    wait = state.get('wait') or {}
    if (ctx.owner or ctx.flow != 'collab' or not ctx.program.paired_reviews
            or state['status'] != 'NEEDS_HUMAN' or wait.get('task_id') != '3.plan'
            or wait.get('category') != 'decision' or state.get('approved_snapshot')
            or 'review_upgrade' in state['collab']):
        raise a.HarnessError('只能在独立 collab 方案评审提前暂停、仍有剩余轮次时升级一次')
    tasks = state['tasks']
    history = state['collab'].get('reviews', [])
    failures = sum(r['stage'] == 'plan' and r['verdict'] == 'FAIL' for r in history)
    limit = state['baseline']['configs']['workflow']['total_repair_limit']
    review_policy.check_new_round(ctx)
    if (not failures or ctx.program.routes.target(ctx.program.groups['3.plan'], failures, limit) != 'pause'
            or tasks['3.plan']['status'] != 'WAITING' or tasks['3.plan'].get('verdict') != 'FAIL'
            or any(tasks[key]['status'] != 'DONE' for key in ('1', '2.criteria', collab.SYNC))
            or any(t['status'] == 'RUNNING' for t in tasks.values())
            or driver.unresolved(ctx.block, ctx.owner, state)):
        raise a.HarnessError('评审停点不完整或有未决作业')
    change = _compatible_release(ctx, previous, latest)
    agent_runner.check_review_models(latest['configs'], ctx.flow, paired_reviews=ctx.agent_backend is None)
    collab.preflight(ctx, tasks['3.plan'])
    last = paired.current(ctx, state, 'plan')
    if last['verdict'] != 'FAIL' or history[-1] != last:
        raise a.HarnessError('方案评审记录与停点不符')
    criteria = a.require_artifact(state, assurance.CRITERIA)
    if (tasks['2.criteria']['output_map'].get(assurance.CRITERIA) != criteria
            or tasks['1']['basis_hash'] != a.task_basis(state, tasks['1'])):
        raise a.HarnessError('输入或冻结场景与原检查点不符')
    collab_criteria.validate(ctx.block, state, tasks['2.criteria'], loads(a.Store(ctx.block).get(criteria['sha256'])))
    change['criteria_sha'] = criteria['sha256']
    # Build repair inputs while the previous reviewers still belong to the old
    # epoch. Reopen both authors and invalidate all downstream evidence.
    collab.resume_route(ctx, 'replan-both', resolution)
    state['collab']['review_upgrade'] = change
    state['baseline'] = dict(latest, framework_hash=change['to_framework'])
    state['epoch'] += 1
    state['sessions'] = {}
    state['events'].append(dict(at=a.now(), event='review_upgrade', **change))
