"""Trusted node factories. A recipe cannot supply a role, Python path or mount."""
from .nodes import (assurance, paired, hierarchical, input_check, planning, collaboration,
                    dual, verification, delivery)
from .recipes import require

# The profiles are security boundaries. A workflow ID may be new without
# granting access to additional roles or removing a required review.
REQUIRED = {
    'classic': {'plans', 'align', 'plan_review', 'implement', 'eda', 'result_review'},
    'dual': {'drafts', 'align', 'finalize', 'eda', 'diagnosis'},
    'collab': {'authors', 'sync', 'eda', 'gate', 'resolve'},
    'hierarchical': {'modules', 'authors', 'sync', 'eda', 'gate', 'resolve'},
}
PAIRS = {'plan_pair', 'exit_pair'}
ASSURED = PAIRS | {'criteria', 'mutants', 'mutation'}
GROUPS = PAIRS | {'plans', 'drafts', 'plan_review', 'implement', 'finalize', 'authors', 'result_review'}
BRANCHES = {'debug': collaboration.DEBUG, 'audit': collaboration.AUDIT}
COMPONENTS = {
    'input': (input_check, input_check.definitions),
    'plans': (planning, planning.author_tasks),
    'drafts': (planning, lambda: dual.paired(planning.author_tasks())),
    'align': (planning, planning.alignment_tasks),
    'plan_review': (planning, planning.plan_reviews),
    'implement': (verification, verification.implementation_tasks),
    'finalize': (verification, lambda: dual.paired(verification.implementation_tasks())),
    'result_review': (verification, verification.result_reviews),
    'diagnosis': (verification, dual.diagnosis),
    'modules': (hierarchical, hierarchical.module_tasks),
    'criteria': (collaboration, assurance.criteria_tasks),
    'mutants': (collaboration, assurance.plan_tasks),
    'mutation': (collaboration, assurance.run_tasks),
    'authors': (collaboration, collaboration.author_tasks),
    'plan_pair': (collaboration, lambda: paired.tasks('plan')),
    'exit_pair': (collaboration, lambda: paired.tasks('exit')),
    'sync': (collaboration, collaboration.sync_tasks),
    'gate': (collaboration, collaboration.gate_tasks),
    'resolve': (collaboration, collaboration.decision_tasks),
    'delivery': (delivery, delivery.definitions),
}


def required(kind, paired_reviews):
    return REQUIRED[kind] | {'input', 'delivery'} | (ASSURED if paired_reviews else set())


def build(name, program, upstream):
    """Resolve the authorized ports of a node against the preceding component."""
    if name == 'eda':
        handler = collaboration if program.collaborative else verification
        return handler, verification.eda_tasks(upstream)
    require(name in COMPONENTS, '未知组件 ' + name)
    handler, factory = COMPONENTS[name]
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
    if name == 'align' and 'drafts' in program.nodes:
        dual.paired(items)
    if program.subflow and handler is collaboration:
        hierarchical.integrate(items)
    return handler, items


def enabled(rule, paired_reviews):
    return paired_reviews or not (rule.get('to') in paired.DECISIONS | set(paired.PAIRED_SEATS)
                                   or rule.get('from') in assurance.TASKS or rule.get('to') in assurance.TASKS)
