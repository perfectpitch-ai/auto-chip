"""Expand short collaboration recipes to the same typed DAG and one held-out evaluation."""

from capabilities import artifacts as a
from capabilities.closure import require


def library(framework):
    path = a.safe_file(framework, 'workflows/_strategies.yaml')
    return a.read_config(path)


def expand(doc):
    require(isinstance(doc, dict) and doc.keys() == {'question', 'patterns', 'steps'}
            and isinstance(doc['steps'], dict) and 'submit' in doc['steps']
            and 'evaluate' not in doc['steps'], '策略需声明 submit 和有效的任务图')
    nodes = {}
    for key, original in doc['steps'].items():
        require(isinstance(original, dict) and {'role', 'read', 'action'} <= original.keys()
                <= {'role', 'read', 'action', 'kind', 'retry', 'when', 'each'} and isinstance(original['read'], list)
                and original['read'] and isinstance(original['role'], str), '无效的策略节点 ' + key)
        step = nodes[key] = original.copy()
        kind = step.pop('kind', 'work')
        role = step['role']
        if kind == 'best':
            step.update(compute=kind, method='closure')
        elif kind == 'work':
            method = {'verification': 'verification', 'optimizer': 'optimization'}.get(role, 'design')
            step.update(expect=dict(artifact='sha256'), method=method)
        elif kind == 'check':
            step.update(expect=dict(artifact='sha256', accepted=True), method='closure')
        elif kind == 'score':
            step.update(expect=dict(candidate='=' + step['read'][-1] + '.artifact',
                                    public_suite='sha256', eligible='bool', score='percent'), method='verification')
        else:
            raise a.HarnessError('未知策略操作 ' + str(kind))
    leaves = set(nodes) - {item for step in nodes.values() for item in step['read']}
    # Prior checks are barriers, never additional hints for the held-out evaluator.
    nodes['evaluate'] = dict(role='independent_evaluator', method='closure',
                             read=['brief', 'holdout', 'submit'], after=sorted(leaves - {'submit'}),
                             action='用保留集独立核验提交版本。逐项记实测通过数和新引入问题，不向候选作者返回答案。',
                             expect=dict(candidate='=submit.artifact', passed='uint', regressions=0,
                                         independent=True), gate='holdout')
    return dict(doc, steps=nodes, inputs=['brief', 'holdout'], targets={'required': 'positive_int'},
                max_rounds=2 if any('retry' in step for step in nodes.values()) else 1)


def best(targets, inputs):
    scores = [row for row in inputs.values() if 'candidate' in row]
    require(len({r['public_suite'] for r in scores}) == 1, '候选未使用同一公开基准')
    eligible = [row for row in scores if row['eligible']]
    if not eligible:
        return {}, ['no_eligible_candidate']
    winner = max(eligible, key=lambda r: r['score'])
    who = next(k for k, row in inputs.items() if row.get('artifact') == winner['candidate'])
    return dict(selected=who, artifact=winner['candidate'], score=winner['score']), []


def holdout(targets, inputs, facts):
    count = targets['required']
    require(facts['passed'] <= count, '通过项数超过保留集检查数')
    return dict(passed=facts['passed'], required=count, regressions=facts['regressions']), (
        [] if facts['passed'] == count else ['holdout_misses'])


def compare(reports):
    require(len(reports) >= 2 and len({r['cohort'] for r in reports}) == 1,
            '至少提供两组同输入、同保留集、同判据、同插件版本的记录')
    rows = []
    for report in reports:
        calls = [r for r in report['trace'] if 'receipt' in r]
        measured = [r['usage'] for r in calls if r['usage']]
        costs = {k: sum(item[k] for item in measured) if measured and len(measured) == len(calls)
                 else None for k in ('tokens', 'seconds')}
        result = next((r['metrics'] for r in calls if r['step'] == 'evaluate'), {})
        rows.append(dict(flow=report['workflow_id'], status=report['status'], **result,
                         calls=len(calls), retries=sum(r['attempt'] > 1 for r in calls),
                         measured_calls=len(measured), **costs))
    complete = [i for i, row in enumerate(rows)
                if row['status'] == 'REVIEWED' and row['tokens'] is not None]
    # Compare only fully measured passes. A lone observation is not comparative evidence.
    def dominates(a, b):
        costs = ('tokens', 'seconds')
        return (all(a[k] <= b[k] for k in costs) and any(a[k] < b[k] for k in costs))
    frontier = [dict(trial=i+1, flow=rows[i]['flow']) for i in complete
                if not any(dominates(rows[j], rows[i]) for j in complete)] if len(complete) >= 2 else []
    return dict(cohort=reports[0]['cohort'], trials=rows, cost_frontier=frontier, signoff=False)
