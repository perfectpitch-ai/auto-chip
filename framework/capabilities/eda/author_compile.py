"""单侧 VCS 分析。与正式构建分开，不能提供仿真、覆盖或验收证据。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from pathlib import Path
import re
import threading

from adapters import vcs_adapter as vcs
from capabilities import artifacts as a, runtime
from capabilities.eda import eda_runner as eda
from plugins import bundle
from tools import collab


SLOTS = ('vlogan-1', 'vlogan-2')
SIDES = {'3.1': 'design', '3.2': 'verification', '2.1': 'design', '2.2': 'verification'}


def side_for(state, task):
    side = SIDES.get(task['id'])
    if not side or task.get('kind') != 'agent' or f'engineering/{side}/*' not in task['outputs']:
        return None
    tools = state['baseline']['configs'].get('tools', {}).get('tools', {})
    if all(tools.get(k, {}).get('enabled') and
           tools[k].get('command', [])[:2] == ['python3', '/adapters/vcs_adapter.py'] for k in vcs.TOOLS):
        return side


def _sources(side, files):
    if not isinstance(files, dict) or not files or not all(isinstance(v, str) for v in files.values()):
        raise ValueError('缺少本侧完整源码')
    if side == 'design':
        names = sorted(files)
        if any(not re.fullmatch(vcs.MODULE + r'\.sv', n) for n in names):
            raise ValueError('设计侧仅允许平铺的 <模块名>.sv')
    else:
        manifest = json.loads(files['vcs.json'], object_pairs_hook=vcs.unique_fields)
        vcs.validate_manifest(manifest)
        sources = manifest['sources']
        design = [n for n in sources if n.startswith('design/')]
        if not design or (vcs.DESIGN_SET in design and (len(design) != 1 or not manifest.get('dut_modules'))):
            raise ValueError('核对 vcs.json 的设计文件引用及 dut_modules')
        names = [n[len('verification/'):] for n in sources if n.startswith('verification/')]
        if not names or set(files) != set(names) | {'vcs.json'}:
            raise ValueError('vcs.json 必须准确列出所有验证源码')
    staged = {}
    for i, name in enumerate(names):
        raw = files[name].encode()
        vcs.validate_hdl(name, raw)
        staged[f'src_{i:04d}{Path(name).suffix}'] = (name, raw)
    return staged


def _root(block, state, task, slot):
    root = eda.workspace(block, state, task) / slot
    return a.safe_file(block, root.relative_to(block), must_exist=False)


def execute_prepared(block, state, task, slot, files):
    """直接和 Base worker 均从固定角色、输入和白名单重建命令。"""
    side = side_for(state, task)
    if not side or slot not in SLOTS:
        raise a.HarnessError('未授权的单侧编译')
    config = state['baseline']['configs']['tools']
    timeout = config['tools']['build'].get('timeout_seconds')
    if not timeout or eda.preflight(config):
        raise a.NeedsHuman('VCS 编译环境或时限未配置')
    root = _root(block, state, task, slot)
    source = a.safe_file(root, 'source', must_exist=False)
    work = a.safe_file(root, 'work', must_exist=False)
    work.mkdir(exist_ok=True)
    staged = _sources(side, files)
    if {p.name for p in source.iterdir()} != set(staged) or any(
            a.safe_file(source, n).read_bytes() != raw for n, (_, raw) in staged.items()):
        raise a.HarnessError('编译源与冻结输入不一致')
    path = Path('state/jobs/eda') / (state['run_id'] + '-' + a.task_key(task) + '-' + slot + '.json')
    record = a.safe_file(block, path, must_exist=False)
    command = ['vlogan', '-full64', '-sverilog'] + ['/job/' + n for n in staged]
    result = eda.execute(config, record, [(source, '/job', True), (work, '/work', False)],
                         command, timeout, config.get('environment', {}))
    # 原始日志可能含部署路径和许可信息，只返回错误码及本侧位置。
    limit = state['baseline']['configs']['project']['max_evidence_bytes']
    logs = [a.safe_file(block, path.with_suffix(ext)) for ext in ('.stdout', '.stderr')]
    if sum(p.stat().st_size for p in logs) > limit:
        raise a.NeedsHuman('单侧编译日志超出预算')
    log = '\n'.join(p.read_text(errors='replace') for p in logs)
    if vcs.LICENSE_ERROR.search(log):
        return dict(passed=False, reason='VCS 许可证异常')
    if (not log.strip() or result['exit_code'] or vcs.HDL_ERROR.search(log)
            or any(vcs.DIAGNOSTIC.match(line) for line in log.splitlines())):
        codes = re.findall(r'(?:Error|Fatal)-\[([A-Za-z0-9_-]{1,48})\]', log)
        locations = re.findall(r'(src_\d+\.(?:sv|v))"?[:, ]+([0-9]{1,9})', log)
        details = codes[:8] + [staged[n][0] + ':' + line for n, line in locations[:12] if n in staged]
        return dict(passed=False, reason='VCS 编译失败 ' + ' '.join(details))
    return dict(passed=True, reason='本侧 VCS 编译通过')


def _check(block, state, task, files):
    side = side_for(state, task)
    try:
        staged = _sources(side, files)
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise a.HarnessError('本侧源码或 vcs.json 无效 ' + str(exc)[:300]) from exc
    if sum(len(v.encode()) for v in files.values()) > state['baseline']['configs']['project']['max_submission_bytes']:
        raise a.HarnessError('编译输入超过提交预算')
    fingerprint = a.digest([task['basis_hash'], side, files])
    for slot in SLOTS:
        root = _root(block, state, task, slot)
        receipt = a.safe_file(root, 'receipt.json', must_exist=False)
        if receipt.exists():
            previous = a.read_json(receipt)
            if previous['fingerprint'] == fingerprint:
                return previous['result']
            continue
        job = a.safe_file(root, 'job/job.json', must_exist=False)
        if job.exists() and a.read_json(job) != files:
            raise a.NeedsHuman('未完成的单侧编译输入发生变化')
        a.write_json(job, files)
        for n, (_, raw) in staged.items():
            a.atomic_write(a.safe_file(root, 'source/' + n, must_exist=False), raw)
        session = runtime.current(block, state)
        if session is None:
            result = execute_prepared(block, state, task, slot, files)
        else:
            inputs = bundle.files(block, {'job': job.parent, 'source': root/'source'})
            result = session.execute(task, 'eda', slot, {'input_sha256': a.digest(job.read_bytes())}, inputs)
        a.write_json(receipt, dict(fingerprint=fingerprint, result=result))
        return result
    raise a.HarnessError('两次单侧编译额度已用完，当前源码无匹配的通过记录')


@contextmanager
def relay(block, state, task):
    """作者在同一会话内接收错误并修复。/work 回执仅供提示，不能作为放行依据。"""
    if not side_for(state, task):
        yield
        return
    stop = threading.Event()
    work = a.task_workspace(block, task) / 'work'
    limit = state['baseline']['configs']['project']['max_submission_bytes']

    def serve():
        for index in range(1, len(SLOTS) + 1):
            request = work / f'.vcs-{index}.json'
            while not stop.wait(0.2):
                try:
                    files = collab.read(request, 6 * limit + 4096)
                except FileNotFoundError:
                    continue
                except (ValueError, OSError, RecursionError):
                    result = dict(passed=False, reason='无效的单侧编译请求')
                else:
                    try:
                        result = _check(block, state, task, files)
                    except runtime.Interrupted:
                        a.write_json(work / f'.vcs-{index}.reply', dict(passed=False, reason='编译状态待核对，请暂停'))
                        raise
                    except (a.HarnessError, OSError, ValueError):
                        result = dict(passed=False, reason='核对本侧源码、vcs.json 和编译环境')
                a.write_json(work / f'.vcs-{index}.reply', result)
                break
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(serve)
        try:
            yield
        finally:
            stop.set()
            job.result()


def require(block, state, task, entries):
    """从收件对象重新取字节。漏检、换文件或改清单时必须实际编译，超限停止。"""
    side = side_for(state, task)
    if not side:
        return
    store = a.Store(block)
    if task['role_type'] in ('collab_design', 'collab_verification'):
        sync = entries[f'contracts/{side}-sync.json']
        if not json.loads(store.get(sync['sha256']))['ready']:
            return
    prefix = 'engineering/' + side + '/'
    files = {n[len(prefix):]: store.get(row['sha256']).decode('utf-8') for n, row in entries.items()
             if n.startswith(prefix) and (n.endswith(('.sv', '.v')) or n == 'engineering/verification/vcs.json')}
    result = _check(block, state, task, files)
    if result['passed'] is not True:
        raise a.HarnessError('未通过发布前检查：' + result['reason'])
