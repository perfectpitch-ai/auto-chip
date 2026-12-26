"""Review navigation and a deliberately narrow, additive TB repair classifier."""
from collections import defaultdict
import re

from contracts import loads
from capabilities.review.collab_audit import _simulation_files
from capabilities.verification.scenario_mapping import CRITERIA, MAPPING

MATRIX = 'contracts/acceptance.json'


def index(store, sources):
    """Only pointers into the authorized current snapshot. No raw text or model verdicts."""
    def read(name):
        return loads(store.get(sources[name])) if name in sources else {}

    def authorized(ref):
        return ref.rpartition('#L')[0] in sources

    mapping = {r['id']: r for r in read(MAPPING).get('scenarios', [])}
    scenarios = {}
    for row in read(CRITERIA).get('scenarios', []):
        point = mapping.get(row['id'])
        if not point:
            continue
        refs = [row['source_ref'], point['stimulus_ref'], point['checker_ref']]
        if all(map(authorized, refs)):
            scenarios[row['id']] = [row['requirement_id'], point['check_id'], *refs]
    result = dict(scenarios=scenarios)
    if 'evidence/regression.json' not in sources:
        return result

    # Preserve the path per run so that identical check IDs in different seeds
    # cannot be mistaken for the same observation. Only successful simulations.
    logs = _simulation_files(read('evidence/regression.json'), sources)
    runs = {path: dict(witnesses=[], scenarios=[]) for path in logs}
    for run in read('feedback/gate.json').get('witnesses', []):
        for obs in run['observations']:
            if obs['check'] in logs.get(obs['path'], ()):
                runs[obs['path']]['witnesses'].append([obs['requirement'], obs['check'], obs['line']])
    for obs in read('evidence/scenarios.json').get('observations', []):
        if obs['id'] in scenarios and obs['check_id'] in logs.get(obs['path'], ()):
            runs[obs['path']]['scenarios'].append([obs['id'], obs['line']])
    audit = defaultdict(list)
    for i, point in enumerate(read('contracts/spec-audit.json').get('points', [])):
        audit[point['requirement_id']].append(i)
    mutants = {m['id']: m for m in read('contracts/mutants.json').get('mutants', [])}
    mutations = {}
    for row in read('evidence/mutation.json').get('results', []):
        m = mutants.get(row['id'])
        if m and m['path'] in sources:
            traces = [p for p in row['evidence_refs'] if p in sources and p.endswith('/vcs/simulate.log')]
            mutations[row['id']] = [m['scenario_id'], m['path'] + '#L' + str(m['line']), *traces]
    result.update(runs=runs, mutations=mutations, audit=dict(audit))
    return result


# No behavioral expressions, helper calls, stimulus changes, writes, macros,
# time controls, weakened comparisons or removals. Only a new, immediate
# comparison with a constant whose failure terminates the simulation.
_SIGNAL = r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\[\d+(?::\d+)?\])?'
_VALUE = r"(?:\d+'[bB][01_]+|\d+'[dD][0-9_]+|\d+'[hH][0-9a-fA-F_]+|'[01]|\d+)"
_FATAL = r'\$fatal\s*\(\s*1\s*(?:,\s*"[^"\\%]*"\s*)?\)\s*;'
_ASSERT = re.compile(rf'\s*(?:if\s*\(\s*{_SIGNAL}\s*!==\s*{_VALUE}\s*\)|'
                     rf'assert\s*\(\s*{_SIGNAL}\s*===\s*{_VALUE}\s*\)\s*else)\s*{_FATAL}\s*')


def _insertions(before, after):
    """Map unchanged lines and the original checker next to each addition.

    Accept only simple initial blocks. Add a statement after a complete
    statement, never as the new body of a guard or in a shared task.
    """
    if not 0 < len(after) - len(before) <= 12:
        return None
    shifted, additions = {}, defaultdict(list)
    position, depth, initial = 0, 0, False
    for line, raw in enumerate(after, 1):
        if position == len(before) or before[position] != raw:
            if (not initial or depth != 1 or not position or len(raw) > 400
                    or not before[position - 1].rstrip().endswith(';')
                    or not _ASSERT.fullmatch(raw) or 'HARNESS_' in raw):
                return None
            additions[position].append(line)
            continue
        position += 1
        shifted[position] = line
        code = re.sub(r'"(?:[^"\\]|\\.)*"', '""', raw).split('//', 1)[0].strip()
        if (raw.rstrip().endswith('\\') or '"' in code.replace('""', '') or '/*' in code or '*/' in code
                or '`' in code and not code.startswith(('`timescale ', '`default_nettype '))):
            return None
        if re.fullmatch(r'initial\s+begin(?:\s*:\s*\w+)?', code):
            initial = True
            depth = 1
        elif initial:
            if re.search(r'\b(fork|task|function|case|always|generate|do|forever)\b', code):
                initial = False
            depth += len(re.findall(r'\bbegin\b', code)) - len(re.findall(r'\bend\b', code))
            if depth <= 0:
                initial = False
    if position != len(before) or not additions:
        return None
    return shifted, additions


def local_repair(store, previous, current, changes, findings, scenarios):
    """Prove a narrow scope for both seats without forwarding either seat's issues."""
    changed = {c['path'] for c in changes}
    edits = changed - {MAPPING}
    if (len(edits) != 1 or not {MAPPING, CRITERIA, MATRIX} <= previous.keys()
            or previous.keys() != current.keys() or not 0 < len(findings) <= 24):
        return None
    path, = edits
    if not re.fullmatch(r'engineering/verification/[^#]+\.sv', path):
        return None
    try:
        old, new = [store.get(src[path]).decode().splitlines(keepends=True) for src in (previous, current)]
    except UnicodeDecodeError:
        return None
    delta = _insertions(old, new)
    if not delta:
        return None
    shifted, added = delta
    before, after = [loads(store.get(src[MAPPING]))['scenarios'] for src in (previous, current)]
    if (len(before) != len(after) or len(before) != len(scenarios)
            or {r['id'] for r in before} != set(scenarios)):
        return None
    touched, required, accounted = set(), set(), set()
    for prev, now in zip(before, after):
        sid = prev['id']
        if (prev['id'], prev['check_id']) != (now['id'], now['check_id']):
            return None
        for field in ('stimulus_ref', 'checker_ref'):
            old_path, _, n = prev[field].rpartition('#L')
            if old_path != path:
                if prev[field] != now[field]:
                    return None
                continue
            line = int(n)
            if line not in shifted:
                return None
            rebased = f'{path}#L{shifted[line]}'
            if field == 'checker_ref' and line in added:
                touched.add(sid)
                accounted.add(line)
                required.add(rebased)
                if now[field] in {f'{path}#L{k}' for k in added[line]}:
                    continue
            if now[field] != rebased:
                return None
    if accounted != set(added):
        return None
    # Reject outstanding design, unscoped or unrelated blockers. Successful
    # comparison insertion never establishes closure by itself.
    for issue in findings:
        sid = issue.get('scenario_id')
        if (issue['severity'] != 'P1' or issue['category'] != 'missing_check'
                or issue['suggested_side'] != 'verification' or sid not in touched
                or scenarios[sid][0] != issue['requirement_id']
                or scenarios[sid][1] not in issue.get('check_ids', ())):
            return None
    # Recheck all transitively shared requirements, checks and TB anchors.
    impacted = set(touched)
    while len(impacted) <= 24:
        keys = {(i, scenarios[s][i]) for s in impacted for i in (0, 1, 3, 4)}
        related = {s for s, row in scenarios.items() if any((i, row[i]) in keys for i in (0, 1, 3, 4))}
        if related == impacted:
            break
        impacted = related
    else:
        return None
    for sid in impacted:
        required.update(scenarios[sid][2:])
    required.update(f'{path}#L{n}' for rows in added.values() for n in rows)
    return dict(scenarios=sorted(impacted), required_refs=sorted(required))
