"""Read named, declarative workflows from the release. No dynamic Python imports."""
from pathlib import Path

from capabilities import artifacts as a
from capabilities.workflow_config import (ROOT, RECIPES, DEFAULT_FLOW, FLOWS, NAME, ids, profile,
                                          _read, require)


def select_flow(requested=None, *, assured=False, framework=ROOT):
    name = requested if requested is not None else ('classic' if assured else DEFAULT_FLOW)
    if profile(name, framework) != 'classic' and assured:
        raise a.HarnessError('三模型独立评审要求 classic 流程，请使用 --flow classic')
    return name


def recipe(name, framework=ROOT):
    doc = _read(name, framework)
    if name == doc['profile']:
        return doc
    base = _read(doc['profile'], framework)
    # A derived workflow may specialize routing or add checks, never erase
    # inherited contracts. The compiler independently checks the task graph.
    return {
        **base, **doc,
        'handoffs': base.get('handoffs', []) + doc.get('handoffs', []),
        'on_failure': {**base.get('on_failure', {}), **doc.get('on_failure', {})},
    }


def sequences(framework=ROOT):
    return {name: recipe(name, framework)['sequence'] for name in FLOWS}


def contracts(framework, kind):
    path = Path(framework) / 'workflows/_handoffs.yaml'
    require(not path.is_symlink(), '不接受外部交接规则')
    rules = a.read_config(path)
    require(isinstance(rules, dict) and set(rules) == {'handoffs'} and isinstance(rules['handoffs'], list),
            'handoffs 需要数组')
    for rule in rules['handoffs']:
        require(isinstance(rule, dict) and isinstance(rule.get('flows'), list) and rule['flows']
                and all(name in FLOWS for name in rule['flows']), '交接规则需要指定适用的流程')
        if kind in rule['flows']:
            yield {k: v for k, v in rule.items() if k != 'flows'}


def layout(sequence):
    """A loop represents a repairable region, not an unconditional back edge."""
    require(isinstance(sequence, list) and len(sequence) >= 3 and sequence[0] == 'input'
            and sequence[-1] == 'delivery', '必须从 input 开始并由 delivery 结束')
    loop = sequence[-2]
    require(isinstance(loop, dict) and set(loop) == {'loop'} and isinstance(loop['loop'], list)
            and loop['loop'], '交付前需要一个非空的 loop')
    return sequence[:-2], loop['loop']


def component(step):
    if isinstance(step, str):
        return step
    if isinstance(step, dict):
        if isinstance(step.get('parallel'), str):
            return step['parallel']
        if 'switch' in step:
            return 'gate'
        if 'foreach' in step:
            return 'modules'
    raise a.HarnessError('无效的工作流节点 ' + str(step))


def legacy_sequence(sequence, template, paired, optional):
    """Translate old Block overrides only. New workflow files must be complete.

    Old overrides could predate the entire assurance chain. Project the original
    serial/parallel choices onto today's release template without inferring or
    repairing a partly deleted chain.
    """
    def adapt(steps, defaults):
        if not paired:
            return [step for step in steps if component(step) not in optional]
        if any(component(step) in optional for step in steps):
            return steps
        old = [component(step) for step in defaults if component(step) not in optional]
        require([component(step) for step in steps] == old, '旧版节点与内置流程不兼容')
        iterator = iter(steps)
        return [step if component(step) in optional else next(iterator) for step in defaults]
    prefix, body = layout(sequence)
    if paired and any(component(s) in optional for s in prefix + body):
        return sequence
    default_prefix, default_body = layout(template)
    return [*adapt(prefix, default_prefix), {'loop': adapt(body, default_body)}, 'delivery']
