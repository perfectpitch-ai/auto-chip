"""Compile follow-up DAGs and reduce versioned receipts without reopening a Block."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
import re

from capabilities import artifacts as a, methods, closure
from capabilities.closure import check, require
from capabilities.workflow_config import NAME, ROOT, ids as native
from contracts import dumps, loads
from plugins import catalog
from . import strategies

COMPUTE = dict(closure.COMPUTE, best=strategies.best)
GATES = dict(closure.GATES, holdout=strategies.holdout)


def _catalog(framework):
    folder = Path(framework)/'workflows/cases'
    files = {p.stem: None for p in folder.glob('*.yaml') if NAME.fullmatch(p.stem)
             and p.is_file() and not p.is_symlink()}
    for plugin in catalog.names(framework):
        for flow in catalog.flows(plugin, framework):
            require(flow not in files, '插件工作流重名 ' + flow)
            files[flow] = plugin
    patterns = strategies.library(framework)
    require(isinstance(patterns, dict) and _names(list(patterns)) and files.keys().isdisjoint(patterns)
            and set(native(framework)).isdisjoint(files.keys() | patterns.keys()),
            '专项流程与策略名称冲突')
    return files, patterns


def ids(framework=ROOT):
    files, patterns = _catalog(framework)
    return sorted(files.keys() | patterns.keys())


def _names(items):
    return isinstance(items, list) and all(isinstance(s, str) and NAME.fullmatch(s) for s in items) \
        and len(items) == len(set(items))


def _rules(rules, read):
    require(isinstance(rules, dict), '指标须是映射')
    for key, rule in rules.items():
        require(NAME.fullmatch(key) and (
            type(rule) is bool or type(rule) is int and rule == 0
            or isinstance(rule, list) and rule and _names(rule)
            or isinstance(rule, str) and (rule in closure.TYPES or
                re.fullmatch(r'=[a-z][a-z0-9_-]*\.[a-z][a-z0-9_-]*', rule) and rule[1:].split('.')[0] in read)),
                '未知指标约定 ' + key)


def _policy(name, rules, *args):
    try:
        return rules[name](*args)
    except (KeyError, TypeError, IndexError, StopIteration, ArithmeticError) as exc:
        raise a.HarnessError('指标与内置计算规则不匹配 ' + name) from exc


def recipe(name, framework=ROOT):
    files, patterns = _catalog(framework)
    require(name in files or name in patterns, '未知专项流程或缺少插件 ' + str(name))
    owner = files.get(name)
    if name in patterns:
        doc = strategies.expand(patterns[name])
    elif owner:
        doc = catalog.load(owner, framework).workflows[name]
    else:
        doc = a.read_config(a.safe_file(framework, 'workflows/cases/' + name + '.yaml'))
    fields = {'inputs', 'targets', 'steps', 'patterns', 'max_rounds', 'question'}
    require(isinstance(doc, dict) and fields <= doc.keys() <= fields | {'plugins'}
            and isinstance(doc['question'], str) and doc['question'].strip()
            and _names(doc['inputs']) and doc['inputs'] and _names(doc['patterns'])
            and _names(doc.get('plugins', [])) and type(doc['max_rounds']) is int
            and 1 <= doc['max_rounds'] <= 5 and isinstance(doc['steps'], dict)
            and 1 <= len(doc['steps']) <= 64, '专项流程声明无效 ' + name)
    if owner and owner not in doc.get('plugins', []):
        doc['plugins'] = [owner, *doc.get('plugins', [])]
    _rules(doc['targets'], [])
    known = set(doc['inputs'])
    cards = methods.cards(framework)
    nodes = doc['steps']
    required = {'read', 'role', 'method', 'action'}
    for key, step in nodes.items():
        require(NAME.fullmatch(key) and key not in known and isinstance(step, dict)
                and required <= step.keys() <= required | {'expect', 'compute', 'gate', 'when', 'retry', 'grant', 'each', 'after'}
                and _names(step['read']) and step['read'] and set(step['read']) <= known
                and _names(step.get('after', [])) and set(step.get('after', [])) <= (known & nodes.keys()) - set(step['read'])
                and isinstance(step['method'], str) and step['method'] in cards
                and isinstance(step['action'], str) and step['action'].strip(),
                '节点字段、依赖或顺序无效 ' + key)
        parents = set(step['read']) & nodes.keys()
        if name in patterns:
            require('holdout' not in step['read'] or key == 'evaluate', '保留集只提供给独立评估者')
        role = step['role']
        require(isinstance(role, str) and (NAME.fullmatch(role) or role.startswith('@')
                and role[1:].endswith('.owner') and role[1:-6] in parents
                and not {'when', 'each'}.intersection(nodes[role[1:-6]])
                and isinstance(nodes[role[1:-6]].get('expect', {}).get('owner'), list)), '未授权角色 ' + key)
        grant = step.get('grant', {})
        require(isinstance(grant, dict) and all(NAME.fullmatch(r) and _names(v)
                and set(v) <= set(doc['inputs']) for r, v in grant.items()), '无效的角色材料范围')
        when = step.get('when', {})
        require(isinstance(when, dict), '选择条件应为映射')
        for k, v in when.items():
            rule = doc['targets'].get(k)
            if '.' in k:
                src, field = k.split('.', 1)
                require(src in parents and 'when' not in nodes[src] and 'each' not in nodes[src],
                        '选择依据必须为必经前序回执')
                rule = nodes[src].get('expect', {}).get(field)
            require(isinstance(rule, list) and v in rule, '未授权的选择条件 ' + key)
        if 'each' in step:
            src = step['each']
            require(isinstance(src, str) and src in parents and not {'when', 'each'}.intersection(nodes[src])
                    and nodes[src].get('expect', {}).get('parts') == 'parts'
                    and not {'compute', 'when', 'gate', 'retry'}.intersection(step),
                    '分发节点需要固定的分片清单')
        if 'compute' in step:
            require(role == 'scheduler' and not {'expect', 'gate'}.intersection(step)
                    and isinstance(step['compute'], str) and step['compute'] in COMPUTE, '计算节点无效')
        else:
            require(role != 'scheduler' and step.get('expect') and ('gate' not in step or
                    isinstance(step['gate'], str) and step['gate'] in GATES), '回执或检查规则缺失 ' + key)
            _rules(step['expect'], parents)
            for rule in step['expect'].values():
                if isinstance(rule, str) and rule.startswith('='):
                    src, field = rule[1:].split('.')
                    require('each' not in nodes[src] and ('compute' in nodes[src] or field in nodes[src]['expect'])
                            and ('when' not in nodes[src] or nodes[src]['when'] == when),
                            '比较项没有可靠来源 ' + rule)
        known.add(key)
        if 'retry' in step:
            require(isinstance(step['retry'], str) and step['retry'] in known & nodes.keys()
                    and not {'compute', 'each'}.intersection(nodes[step['retry']]), '返修必须回到已声明的工作节点')
    needed = {next(reversed(nodes))}
    for key, step in reversed(nodes.items()):
        require(key in needed, '节点没有接入出口 ' + key)
        needed.update(step['read'])
        needed.update(step.get('after', []))
        for extra in step.get('grant', {}).values():
            needed.update(extra)
    require(known == needed and not {'when', 'each'}.intersection(nodes[next(reversed(nodes))]),
            '输入未使用或出口可被跳过')
    return doc


def _expand_parts(nodes):
    """At most eight fixed task IDs per map. Receipt text never becomes a path or role."""
    expanded, groups = {}, {}
    for key, step in nodes.items():
        read = [p for parent in step['read'] for p in groups.get(parent, [parent])]
        after = [p for parent in step.get('after', []) for p in groups.get(parent, [parent])]
        step = dict(step, read=read, after=after)
        if 'each' not in step:
            expanded[key] = step
            continue
        groups[key] = [f'{key}_{i+1}' for i in range(8)]
        for i, part in enumerate(groups[key]):
            require(part not in nodes and part not in expanded and NAME.fullmatch(part), '分片名冲突 ' + part)
            expanded[part] = dict(step, index=i)
    require(len(expanded) <= 64, '展开分片后超出节点上限')
    return expanded


def _hash_file(path):
    require(path.stat().st_size > 0, '空文件 ' + path.name)
    return a.digest_file(path)


def _sources(directory, config, block):
    refs, sources = {}, dict(config)
    origin = None
    if any(isinstance(path, str) and path.startswith('block:') for path in config.values()):
        require(block, '需要指定 --block')
        state = a.read_json(a.safe_file(block, 'state/state.json'))
        store = a.Store(block)
        require(isinstance(state, dict) and state.get('events'), 'Block 没有已发布的版本')
        seq = len(state['events'])
        checkpoint = a.read_json(a.safe_file(block, f'state/checkpoints/{seq:08d}.json'))
        require(isinstance(checkpoint, dict) and checkpoint.get('state_hash') == a.digest(state)
                and store.get(checkpoint['state_hash']) == a.canonical(state).encode()
                and checkpoint.get('run_id') == state.get('run_id'), 'Block 检查点与状态不一致')
        base = state['baseline']
        origin = dict(run_id=state['run_id'], epoch=state['epoch'], baseline=base['hash'])
        allowed = {'spec': base['inputs']['spec']}
        for key, prefix in [('rtl', 'engineering/design/'), ('tb', 'engineering/verification/')]:
            files = {n: e['sha256'] for n, e in state['artifacts'].items() if n.startswith(prefix)}
            if files:
                allowed[key] = files
        for key in ('integration', 'regression'):
            entry = state['artifacts'].get('evidence/' + key + '.json')
            if entry:
                allowed[key] = entry['sha256']
    for label, path in config.items():
        require(isinstance(path, str), '输入必须指定文件或显式 Block 引用')
        if path.startswith('block:'):
            require(block and path[6:] in allowed, '缺少已授权的 Block 输入 ' + path)
            src = allowed[path[6:]]
            files = src if isinstance(src, dict) else {path[6:]: src}
            for sha in files.values():
                store.verify(sha)
            refs[label] = a.digest(src) if isinstance(src, dict) else src
            sources[label] = dict(block=origin, ref=path, files=files)
        else:
            refs[label] = _hash_file(a.safe_file(directory, path))
    return refs, origin, sources


def _receipt(directory, filename, basis, expect, raw=None):
    path = a.safe_file(directory, filename, must_exist=False)
    if raw is None:
        if not path.exists():
            return None
        require(path.is_file() and path.stat().st_size <= 1024 * 1024, '回执不是普通小文件')
        raw = path.read_bytes()
    require(len(raw) <= 1024 * 1024, '回执过大')
    row = loads(raw)
    fields = {'basis_hash', 'facts', 'evidence'}
    require(isinstance(row, dict) and fields <= row.keys() <= fields | {'usage'}
            and row['basis_hash'] == basis and isinstance(row['evidence'], dict)
            and row['evidence'], '回执缺少证据、已过期或不属于本任务 ' + filename)
    for name, sha in row['evidence'].items():
        require(name.startswith('evidence/') and _hash_file(a.safe_file(directory, name)) == sha,
                '证据路径或摘要错误 ' + name)
    if 'usage' in row:
        check(dict(tokens='uint', seconds='nonnegative'), row['usage'], {})
    require(isinstance(row['facts'], dict), '回执缺少指标映射')
    for key, rule in expect.items():
        if rule == 'sha256' and key in ('artifact', 'revision', 'tb_revision', 'matrix', 'plan', 'parasitics'):
            require(row['facts'].get(key) in row['evidence'].values(),
                    '产物摘要未绑定实际文件 ' + filename + ' ' + key)
    return row


def drive(name, directory, executor, *, workers=3, block=None, framework=ROOT):
    """Trusted application callback: task -> receipt. Human decisions stay file-only.

    Use basis_hash as the executor's idempotency key. An interruption can occur
    between an external side effect and local persistence of its receipt.
    """
    require(callable(executor) and type(workers) is int and 1 <= workers <= 6, '需要执行器和 1–6 个并发槽')
    directory = Path(directory).resolve()
    a.safe_file(directory, 'case.yaml')
    a.safe_file(directory, 'state/lock', must_exist=False)
    with a.lock(directory), ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            report = advance(name, directory, block=block, framework=framework)
            batch = [t for t in report['ready'] if t['role'] != 'human']
            if not batch:
                return report
            futures = [pool.submit(executor, deepcopy(task)) for task in batch]
            for task, future in zip(batch, futures):
                raw = dumps(future.result()).encode()
                filename = task['receipt']
                row = _receipt(directory, filename, task['basis_hash'], task['expect'], raw)
                sources = {}
                for key, value in task['bindings'].items():
                    src, field = task['expect'][key][1:].split('.')
                    sources.setdefault(src, {})[field] = value
                check(task['expect'], row['facts'], sources)
                path = a.safe_file(directory, filename, must_exist=False)
                require(not path.exists(), '不能覆盖已提交的回执 ' + filename)
                a.atomic_write(path, raw)


def advance(name, directory, *, block=None, framework=ROOT):
    """Rebuild the current frontier. No control-flow or permissions come from receipts."""
    doc = recipe(name, framework)
    config = a.read_config(a.safe_file(directory, 'case.yaml'))
    require(isinstance(config, dict) and {'inputs', 'targets'} <= config.keys() <= {'inputs', 'targets', 'plugins'}
            and _names(config.get('plugins', []))
            and isinstance(config['inputs'], dict) and config['inputs'].keys() == set(doc['inputs']),
            'case.yaml 需要流程声明的 inputs 和 targets，可选 plugins 为不重复的插件名列表')
    # A case can add domain guidance, never remove a recipe dependency or grant tool execution.
    selected = sorted(set(doc.get('plugins', [])) | set(config.get('plugins', [])))
    pins = {p: catalog.load(p, framework).digest for p in selected}
    targets = config['targets']
    require(not check(doc['targets'], targets, {}), '目标不合法')
    refs, origin, sources = _sources(directory, config['inputs'], block)
    cohort = a.digest(dict(inputs=refs, targets=targets, block=origin, plugins=pins))
    version = a.digest(dict(cohort=cohort, recipe=doc, methods=methods.cards(framework),
                            order=list(doc['steps']), policy=[a.digest(Path(p).read_bytes())
                            for p in (__file__, closure.__file__, strategies.__file__, methods.__file__, catalog.__file__)]))
    trace, results, pending, receipts, products = [], {}, [], {}, {}
    report = dict(workflow_id=name, cohort=cohort, version=version, plugins=pins, block=origin,
                  status='WAITING', signoff=False, trace=trace, ready=pending)
    expanded = _expand_parts(doc['steps'])
    require(refs.keys().isdisjoint(expanded), '分片名与输入冲突')
    nodes = list(expanded)
    start, feedback = 0, None
    for attempt in range(1, doc['max_rounds'] + 1):
        pending.clear()
        for key in nodes[start:]:
            step = expanded[key]
            if not all(k in refs for k in step['read'] + step['after']):
                continue
            conditions = step.get('when', {})
            parts = results[step['each']]['parts'] if 'each' in step else []
            if ('each' in step and step['index'] >= len(parts)) or any(
                    (results[k.split('.')[0]][k.split('.')[1]] if '.' in k else targets[k]) != v
                    for k, v in conditions.items()):
                refs[key] = None
                continue
            role = step['role']
            if role.startswith('@'):
                role = results[role[1:-6]]['owner']
            read = step['read'] + step.get('grant', {}).get(role, [])
            scope = {k: refs[k] for k in read if refs[k] is not None}
            upstream = {k: results[k] for k in scope if k in results}
            basis = a.digest(dict(version=version, key=key, attempt=attempt, inputs=scope,
                                  after={k:refs[k] for k in step['after']}, feedback=feedback))
            record = dict(step=key, role=role, attempt=attempt, basis_hash=basis)
            if parts:
                record.update(part=parts[step['index']])
            if 'compute' in step:
                facts, failures = _policy(step['compute'], COMPUTE, targets, upstream)
                record.update(result=facts)
                if not failures and 'artifact' in facts:
                    require(facts.get('selected') in products, '所选候选缺少实际产物')
                    products[key] = products[facts['selected']]
            else:
                path = f'receipts/r{attempt}/{key}.json'
                row = _receipt(directory, path, basis, step['expect'])
                if row is None:
                    handoffs = {k: receipts.get(k, sources.get(k)) for k in scope}
                    method = step['method']
                    held_out = step.get('gate') == 'holdout'
                    if held_out:
                        require('submit' in products, '未找到待评估候选产物')
                        handoffs['submit'] = products['submit']
                    bindings = {}
                    for k, v in step['expect'].items():
                        if isinstance(v, str) and v.startswith('='):
                            src, field = v[1:].split('.')
                            require(field in upstream.get(src, {}), '缺少比较依据 ' + v)
                            bindings[k] = upstream[src][field]
                    pending.append(dict(record, action=step['action'], inputs=scope, handoffs=handoffs,
                                        expect=step['expect'], bindings=bindings, targets=targets,
                                        receipt=path, feedback=None if held_out else feedback, method=method,
                                        guidance=methods.guidance(framework, method, pins)))
                    continue
                facts = row['facts']
                failures = check(step['expect'], facts, upstream)
                if step['expect'].get('artifact') == 'sha256':
                    products[key] = next(p for p, sha in row['evidence'].items() if sha == facts['artifact'])
                if 'gate' in step:
                    metrics, missed = _policy(step['gate'], GATES, targets, upstream, facts)
                    failures.extend(missed)
                    record.update(metrics=metrics)
                record.update(receipt=path, sha256=a.digest(row), usage=row.get('usage'))
            record['failures'] = failures
            trace.append(record)
            if failures:
                if not step.get('retry') or attempt == doc['max_rounds']:
                    pending.clear()
                    report.update(status='NEEDS_HUMAN', blocked=key, reasons=failures)
                    return report
                start = nodes.index(step['retry'])
                pending[:] = [task for task in pending if task['step'] in nodes[:start]]
                if pending:
                    return report
                feedback = dict(failed=key, reasons=failures, ref=a.digest(record),
                                receipt=record.get('receipt'), result=record.get('result'))
                for invalid in nodes[start:]:
                    results.pop(invalid, None)
                    refs.pop(invalid, None)
                    receipts.pop(invalid, None)
                    products.pop(invalid, None)
                break
            refs[key] = a.digest(record)
            results[key] = facts
            receipts[key] = record.get('receipt', {'computed': facts, 'source': receipts.get(facts.get('selected'))})
        else:
            if not pending:
                require(nodes[-1] in results, '流程无可调度节点')
                report.update(status='REVIEWED', result=results[nodes[-1]])
            return report
