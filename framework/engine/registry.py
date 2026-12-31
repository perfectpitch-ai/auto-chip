"""Trusted operations, role scopes and task factories. Ordering belongs to YAML."""
from .nodes import (assurance, paired, hierarchical, input_check, planning, collaboration,
                    verification, delivery)
from .recipes import require


# Each permission corresponds to a role or evidence contract. A derived file
# cannot omit a required gate.
GROUPS = {'reports', 'plans', 'plan_review', 'implement', 'authors', 'result_review'}
BRANCHES = {'debug': collaboration.DEBUG, 'audit': collaboration.AUDIT}
COMPONENTS = {
    'input': ('common', input_check, input_check.definitions),
    'delivery': ('common', delivery, delivery.definitions),
    'eda': ('common', verification, verification.eda_tasks),
    'align': ('planning', planning, planning.alignment_tasks),
    'plans': ('classic', planning, planning.author_tasks),
    'plan_review': ('classic', planning, planning.plan_reviews),
    'implement': ('classic', verification, verification.implementation_tasks),
    'result_review': ('classic', verification, verification.result_reviews),
    'modules': ('hierarchical', hierarchical, hierarchical.module_tasks),
    'reports': ('direct', collaboration, collaboration.report_tasks),
    'authors': ('collaboration', collaboration, collaboration.author_tasks),
    'sync': ('collaboration', collaboration, collaboration.sync_tasks),
    'gate': ('collaboration', collaboration, collaboration.gate_tasks),
    'resolve': ('collaboration', collaboration, collaboration.decision_tasks),
    'criteria': ('paired', collaboration, assurance.criteria_tasks),
    'mutants': ('paired', collaboration, assurance.plan_tasks),
    'mutation': ('paired', collaboration, assurance.run_tasks),
    'plan_pair': ('paired', collaboration, lambda: paired.tasks('plan')),
    'exit_pair': ('paired', collaboration, lambda: paired.tasks('exit')),
}
ASSURED = {name for name, (scope, _, _) in COMPONENTS.items() if scope == 'paired'}


def validate_contracts(program):
    scopes = {'common', program.profile, 'collaboration' if program.collaborative else 'planning'}
    if program.paired_reviews:
        scopes.add('paired')
    required = {name for name, (scope, _, _) in COMPONENTS.items() if scope in scopes}
    if program.direct:
        required.remove('plan_pair')
        required.add('reports')
    require(program.nodes.keys() == required, '操作缺失或越过权限范围 ' + str(sorted(required ^ program.nodes.keys())))
    if program.paired_reviews:
        for gate, consumer in (('criteria', 'authors'), ('sync' if program.direct else 'plan_pair', 'eda'),
                               ('mutation', 'reports' if program.direct else 'gate'), ('exit_pair', 'delivery')):
            guard = program.nodes[gate][-1]
            require(any(guard in program.tasks[key]['deps'] for key in program.nodes[consumer]),
                    gate + ' 未绑定 ' + consumer)


def build(name, program, upstream):
    """Resolve the authorized ports of a node against the preceding component."""
    require(name in COMPONENTS, '未知组件 ' + name)
    _, handler, factory = COMPONENTS[name]
    if name == 'eda':
        items = factory(upstream)
        if program.direct:
            for item in items:
                item['sources'].remove(planning.VP)
        return (collaboration if program.collaborative else handler), items
    if name == 'input' and program.paired_reviews:
        factory = input_check.precheck_tasks
    items = factory()
    if name in ('authors', 'delivery'):
        for item in items:
            item['deps'] = list(upstream)
    if program.paired_reviews:
        if name == 'authors':
            for item in items:
                item['sources'].append('?' + paired.FEEDBACK)
                if item['role_type'] == 'collab_verification':
                    item['sources'] += [assurance.CRITERIA, '?' + assurance.MAPPING, '?' + assurance.REPAIR]
                    item['outputs'].append(assurance.MAPPING)
        elif name == 'gate':
            audit = next(t for t in items if t['id'] == collaboration.AUDIT)
            audit['deps'].extend(upstream)
            audit['sources'] += assurance.PROOFS + [assurance.RAW]
    if program.direct:
        collaboration.direct_contracts(name, items)
    if program.subflow and handler is collaboration:
        hierarchical.integrate(items)
    return handler, items


def enabled(rule, paired_reviews):
    return paired_reviews or not (rule.get('to') in paired.DECISIONS | set(paired.PAIRED_SEATS)
                                   or rule.get('from') in assurance.TASKS or rule.get('to') in assurance.TASKS)
