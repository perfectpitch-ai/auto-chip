"""Pure checks on external measurements. They never issue a Block PASS."""
import math
import re

from capabilities.artifacts import HarnessError


def require(ok, message):
    if not ok:
        raise HarnessError(message)


def numeric(value):
    return type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value)


TYPES = {
    'text': lambda v: isinstance(v, str) and bool(v.strip()),
    'bool': lambda v: type(v) is bool,
    'number': numeric,
    'positive': lambda v: numeric(v) and v > 0,
    'nonnegative': lambda v: numeric(v) and v >= 0,
    'nonpositive': lambda v: numeric(v) and v <= 0,
    'uint': lambda v: type(v) is int and 0 <= v < 2**63,
    'positive_int': lambda v: type(v) is int and 0 < v < 2**63,
    'percent': lambda v: numeric(v) and 0 <= v <= 100,
    'sha256': lambda v: isinstance(v, str) and bool(re.fullmatch('[a-f0-9]{64}', v)),
    'names': lambda v: isinstance(v, list) and v and all(isinstance(n, str) and n.strip() for n in v)
                       and len(v) == len(set(v)),
    'parts': lambda v: TYPES['names'](v) and len(v) <= 8 and all(len(item) <= 160 for item in v),
    'windows': lambda v: isinstance(v, dict) and v,
    'views': lambda v: isinstance(v, dict) and v,
}


def check(expect, facts, results):
    """Malformed receipts stop the importer. A valid negative result drives repair."""
    require(isinstance(facts, dict) and facts.keys() == expect.keys(),
            '回执字段必须完整且唯一 ' + ', '.join(expect))
    failures = []
    for key, rule in expect.items():
        value = facts[key]
        if isinstance(rule, str) and rule.startswith('='):
            source, field = rule[1:].split('.')
            require(source in results and field in results[source], '缺少比较依据 ' + rule)
            reference = results[source][field]
            require(type(reference) is type(value) and value == reference, '回执版本或工况不匹配 ' + key)
        elif isinstance(rule, list):
            require(value in rule, '未授权的取值或分派 ' + key)
        elif isinstance(rule, str):
            require(TYPES[rule](value), '无效指标 ' + key + '，要求 ' + rule)
        else:
            require(type(rule) is type(value) or type(rule) is int and numeric(value), '指标类型不匹配 ' + key)
            if value != rule:
                failures.append(key)
    return failures


def pareto(targets, inputs):
    base = inputs['baseline']
    timing = targets['objective'] == 'timing'
    axis = 'wns_ns' if timing else 'area'
    eligible, rejected = {}, {}
    for name in ('timing', 'area'):
        row = inputs[name]
        missed = [key for key in ('equivalent', 'regression', 'interface_unchanged') if not row[key]]
        missed += [k for k in ('unconstrained', 'drc', 'violating_paths', 'tns_ns') if row[k]]
        if row['wns_ns'] < targets['min_wns_ns']:
            missed.append('wns_ns')
        if row['area'] > targets['max_area']:
            missed.append('area')
        if (row[axis] - base[axis]) * (1 if timing else -1) <= 0:
            missed.append('no_improvement')
        if missed:
            rejected[name] = missed
        else:
            eligible[name] = row
    report = dict(rejected=rejected, selected='baseline', frontier=[])
    if not eligible:
        return report, ['no_feasible_improvement']
    for name, row in eligible.items():
        if not any(r['wns_ns'] >= row['wns_ns'] and r['area'] <= row['area']
                   and (r['wns_ns'] > row['wns_ns'] or r['area'] < row['area']) for r in eligible.values()):
            report['frontier'].append(name)
    def order(name):
        row = eligible[name]
        return (-row['wns_ns'], row['area']) if timing else (row['area'], -row['wns_ns'])
    best = min(report['frontier'], key=order)
    winner = eligible[best]
    delta = {key: winner[key] - base[key] for key in ('wns_ns', 'tns_ns', 'area')}
    return dict(report, selected=best, delta=delta, baseline={k: base[k] for k in delta}, **winner), []


def replicate(targets, inputs, facts):
    selected = inputs['select']
    primary = 'wns_ns' if targets['objective'] == 'timing' else 'area'
    baseline = selected['baseline'][primary]
    improved = facts[primary] > baseline if primary == 'wns_ns' else facts[primary] < baseline
    return {}, [key for key, ok in (('min_wns_ns', facts['wns_ns'] >= targets['min_wns_ns']),
                                   ('max_area', facts['area'] <= targets['max_area']),
                                   ('confirmed_improvement', improved)) if not ok]


WINDOW = dict(avg_mw='nonnegative', peak_mw='nonnegative', duration_ns='positive',
              operations='positive_int', annotation_pct='percent')


def windows(targets, rows, idle):
    require(all(name.strip().lower() != 'idle' for name in targets['windows']), 'Idle 必须与活动窗口分开')
    require(set(rows) == set(targets['windows']), '活动窗口与目标不一致')
    measured = {}
    for name, row in rows.items():
        check(WINDOW, row, {})
        require(row['peak_mw'] >= row['avg_mw'] and row['annotation_pct'] >= targets['min_annotation_pct'],
                '峰值或活动标注率无效 ' + name)
        duration = row['duration_ns']
        total = row['avg_mw'] * duration
        require(math.isfinite(total) and math.isfinite(idle * duration), '能量超出数值范围')
        measured[name] = dict(row, energy_pj=total, pj_per_op=total / row['operations'],
                              incremental_mw=row['avg_mw'] - idle)
    return measured


def energy(targets, inputs):
    idle, active = inputs['idle'], inputs['active']
    require(idle['annotation_pct'] >= targets['min_annotation_pct'], 'Idle 标注率不足')
    rows = windows(targets, active['windows'], idle['avg_mw'])
    return dict(context=active['context'], idle_mw=idle['avg_mw'], idle_duration_ns=idle['duration_ns'],
                hotspot=active['hotspot'], windows=rows), []


def savings(targets, inputs, facts):
    base = inputs['analyze']
    require(facts['idle_duration_ns'] == base['idle_duration_ns']
            and facts['idle_annotation_pct'] >= targets['min_annotation_pct'], 'Idle 不可比')
    rows = windows(targets, facts['windows'], facts['idle_mw'])
    failures = ['idle_mw'] if facts['idle_mw'] > base['idle_mw'] else []
    changes = {}
    for name, row in rows.items():
        old = base['windows'][name]
        require(all(row[k] == old[k] for k in ('duration_ns', 'operations')), '窗口工作量不一致 ' + name)
        changes[name] = row['pj_per_op'] - old['pj_per_op']
        if changes[name] > 0 or row['peak_mw'] > old['peak_mw']:
            failures.append(name)
    if min(changes.values()) >= 0:
        failures.append('no_active_savings')
    return dict(delta_pj_per_op=changes), failures


def sensitivity(targets, inputs, facts):
    valid = inputs['challenge']['valid']
    required = inputs['map']['required']
    require(facts['killed'] <= valid and facts['compared'] <= facts['covered'] <= required,
            '覆盖、比较或变异数量超过分母')
    rate = 100 * facts['killed'] / valid
    failures = [key for key in ('covered', 'compared') if facts[key] != required]
    if rate < targets['min_kill_pct']:
        failures.append('kill_pct')
    return dict(kill_pct=rate, surviving=valid - facts['killed']), failures


def mcmm(targets, inputs, facts):
    views = facts['views']
    require(set(views) == set(targets['views']), '模式角集合与约定不一致')
    failures = []
    for name, row in views.items():
        limits = dict(setup_ns='number', hold_ns='number', setup_tns_ns='nonpositive',
                      hold_tns_ns='nonpositive', violating_endpoints='uint', unconstrained='uint')
        check(limits, row, {})
        if (row['setup_ns'] < targets['min_setup_ns'] or row['hold_ns'] < targets['min_hold_ns']
                or any(row[k] for k in ('setup_tns_ns', 'hold_tns_ns', 'violating_endpoints', 'unconstrained'))):
            failures.append(name)
    return dict(checked_views=len(views)), failures


COMPUTE = {'pareto': pareto, 'energy': energy}
GATES = {'sensitivity': sensitivity, 'savings': savings, 'mcmm': mcmm, 'replicate': replicate}
