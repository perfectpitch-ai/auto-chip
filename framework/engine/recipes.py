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
    base = doc if name == doc['profile'] else _read(doc['profile'], framework)
    require('phases' in base and 'repair_from' in base, '内置工作流缺少 phases 或 repair_from')
    if base is doc:
        return doc
    # A derived workflow may specialize routing or add checks, never erase
    # inherited contracts. The compiler independently checks the task graph.
    return {
        **base, **doc,
        'handoffs': base.get('handoffs', []) + doc.get('handoffs', []),
        'on_failure': {**base.get('on_failure', {}), **doc.get('on_failure', {})},
    }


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



def project(steps, repair_from):
    """Expose the legacy checkpoint shape from the actual YAML operations."""
    names = list(map(component, steps))
    require(names and names[0] == 'input' and names[-1] == 'delivery',
            '必须从 input 开始并由 delivery 结束')
    require(repair_from in names and repair_from in ('implement', 'authors'),
            'repair_from 必须指向两侧工程作者')
    start = names.index(repair_from)
    return [*steps[:start], {'loop': steps[start:-1]}, steps[-1]]


def legacy_options(sequence, doc, optional=()):
    """Read old scheduling preferences without accepting a second task graph."""
    require(isinstance(sequence, list) and len(sequence) >= 3 and sequence[0] == 'input'
            and sequence[-1] == 'delivery', '旧 sequence 缺少输入或交付')
    loop = sequence[-2]
    require(isinstance(loop, dict) and set(loop) == {'loop'} and isinstance(loop['loop'], list)
            and loop['loop'], '旧 sequence 缺少返修范围')
    steps = [*sequence[:-2], *loop['loop'], sequence[-1]]
    names = list(map(component, steps))
    # Only complete historical Blocks from before double review can omit all
    # five assurance operations. A partially removed gate is never backfilled.
    expected = [component(step) for phase in doc['phases'].values() for step in phase]
    if optional and not optional.intersection(names):
        expected = [name for name in expected if name not in optional]
    require(names == expected and component(loop['loop'][0]) == doc['repair_from'],
            '旧 sequence 与工作流拓扑不一致，请移除 sequence 并改用 workflows/*.yaml 的 phases')
    return dict(zip(names, steps))


def operations(doc, sequence, optional, paired):
    """Yield each business phase once. The release defines the graph and repair entry."""
    options = legacy_options(doc['sequence'], doc) if 'sequence' in doc else {}
    if sequence is not None:
        options.update(legacy_options(sequence, doc, optional))
    for title, phase in doc['phases'].items():
        for step in phase:
            name = component(step)
            if doc['profile'] == 'collab' and name in optional and not paired:
                continue
            # Old recipes used parallel syntax for two seats. A review now
            # has one reviewer followed by its deterministic decision.
            if name in ('plan_pair', 'exit_pair') and step == {'parallel': name}:
                step = name
            option = options.get(name, step)
            if name in ('plan_pair', 'exit_pair') and option == {'parallel': name}:
                option = name
            if option != step:
                if name == 'modules' and isinstance(option, dict):
                    require(option.get('foreach') == step['foreach'], '旧 sequence 不得切换默认子流程')
                    require('handoffs' not in step or option.get('handoffs') == step['handoffs'],
                            '旧 sequence 不得移除子线交接要求')
                else:
                    require(isinstance(step, dict) and 'parallel' in step,
                            '旧 sequence 只允许调整并发或子线设置')
                    if isinstance(option, dict) and 'limit' in step:
                        require(type(option.get('limit')) is int and option['limit'] <= step['limit'],
                                '旧 sequence 不得放宽发布配置的并发上限')
                step = option
            yield title, step
