"""在已通过的首个 VCS 组合上分别编译单处 RTL 变异，重用原 TB、命令和隔离边界。"""
import json
import re
import subprocess
from dataclasses import dataclass
from typing import Optional

from adapters import vcs_adapter as vcs
from plugins import bundle
from capabilities import artifacts as a
from capabilities.eda import eda_runner as eda, execution_matrix as matrix
from capabilities.verification import mutant_plan

_ERRORS = (a.HarnessError, vcs.Failure, OSError, ValueError, KeyError, TypeError,
           AttributeError, IndexError, subprocess.TimeoutExpired)
_PLAN = 'contracts/mutants.json'
_LOG = 'vcs/simulate.log'
_COMMANDS = 'vcs/commands.json'
_CRASH = re.compile(r'\b(?:segmentation fault|core dumped|SIG(?:SEGV|ABRT|BUS|KILL)|'
                    r'internal (?:system |simulator )?error|stack trace|timed?\s*out|'
                    r'timing violation|assertion violation)\b', re.I)


@dataclass
class _Baseline:
    job: dict
    pair: Optional[tuple]
    effective: tuple
    prefix: str
    commands: list
    samples: list
    inputs: dict
    manifest: dict
    files: list
    verification: set


def _samples(lines):
    return [line.split()[1].lower().lstrip('0') or '0' for line in lines
            if line.strip().startswith('HARNESS_STIMULUS ')]


def _baseline(block, state, task):
    store = a.Store(block)
    inputs = a.allowed_sources(state, task)

    def read(name):
        return store.get(state['artifacts'][name]['sha256'])

    spec = json.loads(read('contracts/acceptance.json'))
    regression = json.loads(read('evidence/regression.json'))
    pairs = matrix.combinations(spec, state)
    fingerprint = eda.source_fingerprint(state)
    if (regression['task_id'] != '3.4' or regression['status'] != 'PASS'
            or regression['source_fingerprint'] != fingerprint):
        raise a.HarnessError('变异测试需要当前工程已通过的真实组合回归')
    pair = pairs[0] if pairs else None
    job = eda.job_manifest(state, spec, 'simulate', pair)
    if job['command'][:2] != ['python3', '/adapters/vcs_adapter.py']:
        raise a.HarnessError('变异测试目前只支持内置 VCS 仿真适配器')
    matches = [row for row in regression['reports'] if row['tool'] == 'simulate'
               and (row['result'].get('config'), row['result'].get('seed')) == (pair or (None, None))]
    if len(matches) != 1 or matches[0]['result']['status'] != 'PASS':
        raise a.HarnessError('首个组合缺少唯一通过的仿真基线')
    entry = matches[0]
    matrix.check_binding('3.4', entry, pair, spec, fingerprint, state, store)
    prefix = entry['evidence_prefix']
    if (json.loads(read(prefix + 'job.json')) != job or (pair and entry['result']['stimulus_log'] != _LOG)
            or {r['id']: r['status'] for r in entry['result']['checks']} != dict.fromkeys(spec['required_checks'], 'PASS')):
        raise a.HarnessError('仿真基线的命令、检查项或激励证据不一致')
    inputs = {k: v for k, v in inputs.items() if k.startswith('engineering/')}
    manifest = json.loads(store.get(inputs['engineering/verification/vcs.json']))
    files = vcs.expand_design(manifest, inputs)['sources']
    receipt = json.loads(read(prefix + 'vcs/completed.json'))
    project = vcs.digest([manifest, {name: inputs['engineering/' + name] for name in files}])
    commands = json.loads(read(prefix + _COMMANDS))
    log = read(prefix + _LOG)
    effective = pair or (manifest.get('config', 'default'), manifest.get('seed', 1))
    if (receipt['project'] != project or receipt['source_fingerprint'] != fingerprint
            or receipt['commands'] != vcs.digest(commands) or receipt['result'] != vcs.digest(entry['result'])
            or receipt['files']['simulate.log'] != a.digest(log)
            or [c['log'] for c in commands] != ['build.log', 'simulate.log']
            or '+ntb_random_seed=' + str(effective[1]) not in commands[1]['argv']
            or any(c['exit_code'] != 0 for c in commands)):
        raise a.HarnessError('基线与待复用的编译源或命令不一致')
    verification = {f'src_{i:04d}.' + name.rsplit('.', 1)[-1] for i, name in enumerate(files)
                    if name.startswith('verification/')}
    samples = _samples(log.decode(errors='replace').splitlines()) if pair else []
    return _Baseline(job, pair, effective, prefix, commands, samples, inputs, manifest, files, verification)


def _mutants(block, state):
    plan = json.loads(a.Store(block).get(state['artifacts'][_PLAN]['sha256']))
    mutants = plan['mutants']
    slots = {'mutation-' + a.identifier(m['id']): m for m in mutants}
    if not slots or len(slots) != len(mutants):
        raise a.HarnessError('变异清单为空或 ID 重复')
    return slots


def _project(store, baseline, mutant):
    path = mutant_plan.design_path(mutant['path'])
    if path.removeprefix('engineering/') not in baseline.files:
        raise a.HarnessError('变异目标未参与基线编译')
    raw = mutant_plan.changed_source(store.get(baseline.inputs[path]), mutant)
    inputs = dict(baseline.inputs)
    inputs[path] = a.digest(raw)
    fingerprint = a.digest(dict(baseline=baseline.job['source_fingerprint'], path=path, sha256=inputs[path]))
    return dict(baseline.job, source_fingerprint=fingerprint, mutation_id=mutant['id']), inputs, raw


def _check_workspace(block, root, inputs, job):
    actual = {(area, name): a.digest(raw) for area, name, raw in
              bundle.files(block, {'source': root / 'source', 'job': root / 'job'})}
    expected = {('source', k): sha for k, sha in inputs.items()}
    expected['job', 'job.json'] = a.digest((json.dumps(job, ensure_ascii=False, indent=2) + '\n').encode())
    if actual != expected:
        raise a.NeedsHuman('变异作业包与冻结的单处 RTL 替换不一致')


def verify_prepared(block, state, task, slot, job):
    """Worker 从检查点重建期望变异和整棵源树，拒绝仅靠客户端清单授权。"""
    mutant = _mutants(block, state).get(slot)
    if not mutant:
        raise a.NeedsHuman('未批准的变异作业')
    baseline = _baseline(block, state, task)
    expected, inputs, _ = _project(a.Store(block), baseline, mutant)
    if job != expected:
        raise a.NeedsHuman('变异仿真命令或配置偏离已批准的基线')
    _check_workspace(block, eda.workspace(block, state, task) / slot, inputs, expected)
    return baseline.pair


def _failed_checks(lines, baseline):
    """支持完整汇总和 TB 首个比较失败后立即 $fatal 两种退出。"""
    events = [s.strip() for s in lines if s.strip().startswith('HARNESS_')]
    if not events:
        raise a.HarnessError('变异仿真缺少检查记录')
    complete = events[-1] == 'HARNESS_DONE simulate'
    profile = None
    if baseline.pair:
        if events[0] != 'HARNESS_RUN %s %d' % baseline.pair:
            raise a.HarnessError('变异仿真缺少首行配置与种子标记')
        profile = dict(config=baseline.pair[0], seed=baseline.pair[1])
    checks = vcs.check_events(events[:-1] if complete else events, baseline.job['acceptance']['required_checks'],
                              profile, partial=not complete)
    failed = [name for name, status in checks.items() if status == 'FAIL']
    diagnostics = [(i, s.strip()) for i, s in enumerate(lines) if vcs.DIAGNOSTIC.match(s)]
    if complete:
        if diagnostics:
            raise a.HarnessError('变异仿真完成记录有错误或遗漏检查')
    else:
        # VCS $fatal 的文件名来自适配器按工程顺序重命名的 *验证* 源文件。
        if len(diagnostics) != 1 or not failed or events[-1] != 'HARNESS_CHECK ' + failed[-1] + ' FAIL':
            raise a.HarnessError('变异仿真非正常结束，缺少明确的检查器失败')
        index, fatal = diagnostics[0]
        match = re.match(r'^Fatal: "(?:[^"]*/)?(src_\d+\.s?v)", \d+:', fatal)
        if (not match or match[1] not in baseline.verification
                or any(s.strip().startswith('HARNESS_') for s in lines[index:])
                or 'comparison failed' not in ' '.join(lines[index:index + 2]).lower()):
            raise a.HarnessError('变异仿真未由 TB 的实际比较失败终止')
    return failed, profile


def _classify(row, result, files, baseline, job, inputs):
    kind = result.get('error_kind')
    if kind == 'COMPILE_ERROR':
        row.update(status='INVALID', reason=result['reason'])
        return
    if result['status'] != 'PASS' and (result['status'] != 'FAIL' or kind != 'BEHAVIOR_FAILURE'):
        row.update(status='ERROR', reason=f"{kind}: {result['reason']}")
        return
    commands = json.loads(files[_COMMANDS])
    if (len(commands) != 2 or commands[0] != baseline.commands[0] or not files['vcs/build.log'].strip()
            or commands[1]['exit_code'] not in (0, 1) or dict(commands[1], exit_code=0) != baseline.commands[1]
            or (result.get('config'), result.get('seed')) != (baseline.pair or (None, None))):
        raise a.HarnessError('变异编译或仿真未按原配置和种子执行，或模拟器异常退出')
    name = 'vcs/mutation.json' if result['status'] == 'FAIL' else 'vcs/completed.json'
    receipt = json.loads(files[name])
    project = vcs.digest([baseline.manifest, {name: inputs['engineering/' + name] for name in baseline.files}])
    if (receipt['source_fingerprint'] != job['source_fingerprint'] or receipt['project'] != project
            or receipt['acceptance'] != vcs.digest(job['acceptance']) or receipt['commands'] != vcs.digest(commands)
            or receipt['result'] != vcs.digest(result) or receipt['files']['simulate.log'] != a.digest(files[_LOG])
            or receipt['files']['build.log'] != a.digest(files['vcs/build.log'])
            or any(a.digest(files['vcs/' + k]) != v for k, v in receipt['files'].items())
            or (receipt.get('config'), receipt.get('seed')) != (baseline.pair or (None, None))):
        raise a.HarnessError('变异 VCS 回执与当前工程、命令或日志不一致')
    lines = files[_LOG].decode(errors='replace').splitlines()
    if any(_CRASH.search(s) or vcs.LICENSE_ERROR.search(s) for s in lines if not s.strip().startswith('HARNESS_')):
        raise a.HarnessError('仿真日志包含许可、超时、违规或工具崩溃诊断')
    if commands[1]['exit_code'] and any(s.strip() == 'HARNESS_DONE simulate' for s in lines):
        raise a.HarnessError('完成标记与仿真异常退出冲突')
    failed, profile = _failed_checks(lines, baseline)
    samples = _samples(lines) if baseline.pair else []
    if samples != baseline.samples[:len(samples)]:
        raise a.HarnessError('变异仿真的实际输入偏离基线')
    if failed and result['status'] == 'FAIL':
        row.update(status='KILLED', detected_by=failed, reason='检查器检出变异: ' + ', '.join(failed))
    elif (not failed and result['status'] == 'PASS' and not commands[1]['exit_code']
          and len(samples) == len(baseline.samples)
          and (not profile or profile['stimulus_sha256'] == result['stimulus_sha256'])):
        row.update(status='SURVIVED', reason='同配置同种子下全部检查通过，未检出此变异')
    else:
        raise a.HarnessError('仿真状态与原始检查或激励证据不一致')


def _execute(block, framework, state, task, slot, mutant, baseline, row, files):
    from capabilities.runtime import current
    store = a.Store(block)
    job, inputs, raw = _project(store, baseline, mutant)
    row['mutant_sha256'] = inputs[mutant['path']]
    root = eda.workspace(block, state, task) / slot
    source, jobdir, work = root / 'source', root / 'job', root / 'work'
    a.safe_file(block, root.relative_to(block), must_exist=False)
    for name, sha in inputs.items():
        path = a.safe_file(block, (source / name).relative_to(block), must_exist=False)
        a.atomic_write(path, raw if name == mutant['path'] else store.get(sha))
    path = a.safe_file(block, (jobdir / 'job.json').relative_to(block), must_exist=False)
    a.write_json(path, job)
    files['job.json'] = path.read_bytes()
    _check_workspace(block, root, inputs, job)
    a.safe_file(block, work.relative_to(block), must_exist=False).mkdir(parents=True, exist_ok=True)
    runtime = current(block, state)
    if runtime is None:
        record = eda.execute_prepared(block, framework, state, task, 'simulate', baseline.pair, mutation_slot=slot)
    else:
        payload = {'input_sha256': a.digest(files['job.json'])}
        record = runtime.execute(task, 'eda', slot, payload, bundle.files(block, {'source': source, 'job': jobdir}))
    if record['exit_code']:
        raise a.HarnessError('变异测试容器异常退出: ' + str(record['exit_code']))
    limit = state['baseline']['configs']['project']['max_evidence_bytes']
    result, evidence = eda.collect_tool(work, framework, limit)
    files.update(evidence)
    _classify(row, result, evidence, baseline, job, inputs)


def _diagnostics(block, state, task, slot, files):
    """工具中断时只归档已知的普通日志文件，避免递归读取构建目录和大型覆盖库。"""
    work = eda.workspace(block, state, task) / slot / 'work'
    remaining = state['baseline']['configs']['project']['max_evidence_bytes'] - sum(map(len, files.values()))
    for name in ('result.json', 'partial-result.json', 'tool.stderr.log', 'tool.stdout.log',
                 _COMMANDS, 'vcs/build.log', _LOG):
        if name in files:
            continue
        try:
            path = a.safe_file(block, (work / name).relative_to(block))
            if path.stat().st_size <= remaining:
                files[name] = path.read_bytes()
                remaining -= len(files[name])
        except (a.HarnessError, OSError):
            continue


def run(block, framework, state, task):
    slots = _mutants(block, state)
    rows = [dict(id=m['id'], status='ERROR', detected_by=[], evidence_refs=[]) for m in slots.values()]
    report = dict(results=rows, source_fingerprint=eda.source_fingerprint(state),
                  mutants_sha256=state['artifacts'][_PLAN]['sha256'])
    entries = {}
    try:
        baseline = _baseline(block, state, task)
        report.update(config=baseline.effective[0], seed=baseline.effective[1], baseline_evidence_prefix=baseline.prefix,
                      stimulus_binding='sampled_prefix' if baseline.pair else 'command_seed_only')
        errors = eda.preflight(state['baseline']['configs']['tools'])
        if errors:
            raise a.HarnessError('；'.join(errors))
    except _ERRORS as exc:
        for row in rows:
            row['reason'] = str(exc)
        return report, entries

    store = a.Store(block)
    for (slot, mutant), row in zip(slots.items(), rows):
        files = {}
        prefix = row['evidence_prefix'] = 'evidence/raw/' + a.task_key(task) + '/' + slot + '/'
        try:
            _execute(block, framework, state, task, slot, mutant, baseline, row, files)
        except _ERRORS as exc:
            row['reason'] = str(exc)
        if row['status'] == 'ERROR' and 'job.json' in files:
            _diagnostics(block, state, task, slot, files)
        for name, data in files.items():
            key = prefix + name
            entries[key] = dict(name=key, sha256=store.put(data), task_id=task['id'], attempt=task['attempt'])
            row['evidence_refs'].append(key)
    return report, entries


def verify_kills(block, state, task, report):
    """从不可变对象重算所有检出结论，不读取可变工作区，不派发新作业。"""
    try:
        store = a.Store(block)
        slots = _mutants(block, state)
        baseline = _baseline(block, state, task)
        rows = report['results']
        if (task['id'] != '3.mutation' or task['kind'] != 'eda'
                or report['source_fingerprint'] != baseline.job['source_fingerprint']
                or report['mutants_sha256'] != state['artifacts'][_PLAN]['sha256']
                or report['baseline_evidence_prefix'] != baseline.prefix
                or (report['config'], report['seed']) != baseline.effective
                or [r['id'] for r in rows] != [m['id'] for m in slots.values()]):
            raise a.HarnessError('变异报告未绑定本轮任务、清单与真实仿真基线')
        for (slot, mutant), row in zip(slots.items(), rows):
            if row['status'] != 'KILLED':
                continue
            job, inputs, _ = _project(store, baseline, mutant)
            prefix = 'evidence/raw/' + a.task_key(task) + '/' + slot + '/'
            if row['mutant_sha256'] != inputs[mutant['path']] or row['evidence_prefix'] != prefix:
                raise a.HarnessError('变异源码或原始证据位置不匹配 ' + slot)
            files = {}
            for key in row['evidence_refs']:
                entry = state['artifacts'][key]
                if (not key.startswith(prefix) or entry['name'] != key
                        or entry['task_id'] != task['id'] or entry['attempt'] != task['attempt']):
                    raise a.HarnessError('变异证据来自其他任务、尝试或变异 ' + slot)
                files[key[len(prefix):]] = store.get(entry['sha256'])
            result = json.loads(files['result.json'])
            expected = {'job.json', 'result.json', 'tool.stdout.log', 'tool.stderr.log'}
            for check in result['checks']:
                expected.update(check['evidence'])
            if (json.loads(files['job.json']) != job or set(files) != expected
                    or len(files) != len(row['evidence_refs'])):
                raise a.HarnessError('变异原始证据清单不完整或仿真作业已变化 ' + slot)
            actual = {}
            _classify(actual, result, files, baseline, job, inputs)
            if actual['status'] != 'KILLED' or any(row[k] != v for k, v in actual.items()):
                raise a.HarnessError('变异检出结论与原始证据不一致 ' + slot)
    except _ERRORS as exc:
        raise a.HarnessError('重算变异失败: ' + str(exc)) from exc
