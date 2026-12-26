"""协作前固定可判定的场景，在当前回归的每份仿真日志中核实执行。"""
from io import BytesIO
from pathlib import Path
import re

from contracts import loads
from capabilities import artifacts as a, scope


TASK = '2.criteria'
REPORT = 'contracts/criteria.json'
SCHEMA = Path(__file__).resolve().parents[2] / 'schemas/criteria.schema.json'
REGRESSION = 'evidence/regression.json'
LOG = 'vcs/simulate.log'


def validate(block, state, task, value):
    a.validate(value, a.read_json(SCHEMA))
    if (value['task_id'] != task['id'] or value['attempt'] != task['attempt']
            or value['basis_hash'] != task['basis_hash'] or value['basis_hash'] != a.task_basis(state, task)):
        raise a.HarnessError('必测场景任务、尝试或原始输入版本不匹配')
    store = a.Store(block)
    available = a.allowed_sources(state, task)
    review = value['input_review']
    if (not review['conclusion'].strip() or sorted(review['sources']) != sorted(
            name for name in available if name.startswith('sources/'))):
        raise a.HarnessError('输入核对必须说明结论并覆盖实际文档和附图')
    sources = {'sources/' + name: key for key, name in a.INPUTS.items() if 'sources/' + name in available}
    lines = {path: store.get(available[path]).decode().splitlines() for path in sources}
    anchors = None
    if 'scope_sha' in state['baseline']:
        if available.get('scope/approved.json') != state['baseline']['scope_sha']:
            raise a.HarnessError('场景任务缺少本轮批准范围')
        approved = loads(store.get(available['scope/approved.json']))
        anchors = {row['id']: row for row in approved['requirements'] if row['kind'] == 'required'}

    scenarios, behaviors, owners = {}, set(), {}
    for row in value['scenarios']:
        key, req, ref = row['id'], row['requirement_id'], row['source_ref']
        stimulus, expected = (' '.join(row[field].split()) for field in ('stimulus', 'expected'))
        if not stimulus or not expected or '\x00' in stimulus + expected:
            raise a.HarnessError('场景需要有效激励和判据 ' + key)
        if key != key.strip() or key in scenarios or (stimulus, expected) in behaviors:
            raise a.HarnessError('场景编号或激励与判据组合重复 ' + key)
        scenarios[key] = row
        behaviors.add((stimulus, expected))
        path, token = ref.rsplit('#L', 1)
        number = int(token)
        if path not in sources or number > len(lines[path]) or ref != ref.strip():
            raise a.HarnessError('场景引用不属于本轮原文或行号越界 ' + ref)
        text = lines[path][number - 1].strip()
        source = sources[path]
        if not text or '\x00' in text or owners.setdefault(req, source) != source:
            raise a.HarnessError('场景引用为空或同一条款对应多个原始来源 ' + ref)
        if anchors is not None:
            if req not in anchors or source != anchors[req]['source'] or number not in anchors[req]['lines']:
                raise a.HarnessError('场景未引用已批准必验条款的原文行 ' + req + ' ' + ref)
        elif req not in scope.IDENT.findall(text):
            raise a.HarnessError('场景原文行没有对应的条款编号 ' + req + ' ' + ref)

    workflow = state['baseline'].get('configs', {}).get('workflow', {})
    for fixed in workflow.get('required_scenarios', []):
        if scenarios.get(fixed['id']) != fixed:
            raise a.HarnessError('场景未原样保留项目指定的必测项 ' + fixed['id'])
    if anchors is not None:
        missing = anchors.keys() - owners.keys()
        if missing:
            raise a.HarnessError('遗漏必验条款的场景 ' + str(sorted(missing)))
    else:
        if set(owners.values()) != set(sources.values()):
            raise a.HarnessError('场景须覆盖实际提供的输入来源')
        # 与后续验收矩阵共用同一显式声明规则，避免把文内示例和引用升格为必验。
        declared, _ = scope.declared_spec('\n'.join(lines['sources/BlockSPEC.md']))
        missing = declared - {req for req, source in owners.items() if source == 'spec'}
        if missing:
            raise a.HarnessError('遗漏显式 SPEC 条款的场景 ' + str(sorted(missing)))
    if not 1 <= sum(row['mutation'] for row in value['scenarios']) <= 5:
        raise a.HarnessError('请选择 1 到 5 个可执行的高风险场景用于突变测试')


def _scan(data, path, expected, checks, failures, observations):
    """逐行读取，禁止从结束标记之后、其他检查或其他配置借用证据。"""
    found, passed = set(), set()
    done = False
    for line, raw in enumerate(BytesIO(data), 1):
        marker = raw.strip()
        if not marker.startswith(b'HARNESS_'):
            continue
        ref = f'{path}#L{line}'
        if done:
            failures.append('marker_after_done:' + ref)
            break
        if marker == b'HARNESS_DONE simulate':
            done = True
        elif marker.startswith(b'HARNESS_DONE'):
            failures.append('invalid_completion:' + ref)
            break
        elif marker.startswith(b'HARNESS_CHECK'):
            match = re.fullmatch(rb'HARNESS_CHECK (\S+) PASS', marker)
            if not match or match[1].decode() in passed:
                failures.append('invalid_scenario_check:' + ref)
                continue
            passed.add(match[1].decode())
        elif marker.startswith(b'HARNESS_SCENARIO'):
            match = re.fullmatch(rb'HARNESS_SCENARIO (\S+) (\S+) ([1-9][0-9]{0,18})', marker)
            if not match:
                failures.append('invalid_scenario_marker:' + ref)
                continue
            key, check = match[1].decode(), match[2].decode()
            if key in found or expected.get(key) != check or check not in checks:
                failures.append(f'invalid_scenario_binding:{key}:{check}:{ref}')
                continue
            found.add(key)
            observations.append(dict(id=key, check_id=check, count=int(match[3]), path=path, line=line))
    if not done:
        failures.append('missing_simulation_completion:' + path)
    for key in sorted(expected.keys() - found):
        failures.append(f'missing_scenario:{key}:{expected[key]}:{path}')
    for check in sorted(set(expected.values()) - passed):
        failures.append('missing_scenario_check:' + check + ':' + path)


def check_execution(block, state, criteria, mapping):
    """仅接受本轮回归引用的执行日志。作业指纹、种子和回执由通用执行门槛另行核实。"""
    store = a.Store(block)
    failures, observations, logs = [], [], set()
    try:
        ids = [row['id'] for row in criteria['scenarios']]
        expected = {row['id']: row['check_id'] for row in mapping['scenarios']}
        if not ids or len(expected) != len(mapping['scenarios']) or sorted(ids) != sorted(expected):
            raise a.HarnessError('场景清单与检查映射不一致或有重复')
        entry = a.require_artifact(state, REGRESSION)
        regression = loads(store.get(entry['sha256']))
        task = state.get('tasks', {}).get('3.4', {})
        if (entry.get('task_id', '3.4') != '3.4' or regression.get('task_id', '3.4') != '3.4'
                or ('attempt' in task and task['attempt'] != entry.get('attempt'))
                or (task.get('basis_hash') and task['basis_hash'] != regression.get('basis_hash'))):
            raise a.HarnessError('仿真报告与本轮回归不匹配')
        if regression['status'] != 'PASS':
            failures.append('scenario_regression_not_passed')
        for run in regression['reports']:
            if run['tool'] != 'simulate':
                continue
            path = run['evidence_prefix'] + LOG
            if path in logs or run['result']['status'] != 'PASS':
                failures.append('invalid_scenario_simulation:' + path)
                continue
            checks = {row['id'] for row in run['result']['checks']
                      if row['status'] == 'PASS' and LOG in row['evidence']}
            item = state['artifacts'].get(path)
            if not checks or not item or item.get('task_id', '3.4') != '3.4':
                failures.append('missing_scenario_log:' + path)
                continue
            logs.add(path)
            _scan(store.get(item['sha256']), path, expected, checks, failures, observations)
    except (a.HarnessError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        failures.append('invalid_scenario_evidence:' + str(exc))
    if not logs:
        failures.append('no_scenario_simulation_logs')
    return dict(passed=not failures, failures=failures, observations=observations)
