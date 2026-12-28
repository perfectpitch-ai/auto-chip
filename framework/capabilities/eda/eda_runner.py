"""组合固定工程并执行受信任的 EDA 适配器，收集可追溯证据。

真实工具未配置时返回人工阻塞，不使用假 PASS 或内置模型替代电路验证。
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from capabilities.artifacts import (HarnessError, NeedsHuman, Store, allowed_sources, atomic_write,
                        digest, now, read_json, safe_file, task_key, validate, write_json)
from capabilities.eda import execution_matrix as matrix
from plugins import catalog
from tools.tool_driver import INFRA_KINDS, error_kind


def source_fingerprint(state):
    # 评审、诊断与汇总报告绑定被审版本，本身不属于待运行工程。
    reports = {'contracts/debug-batch.json', 'contracts/spec-audit.json', 'contracts/paired-reviews.json',
               'contracts/mutants.json'}
    reports.update({'contracts/3.plan.gpt.json', 'contracts/3.exit.gpt.json'})
    return digest({key:value['sha256'] for key,value in state['artifacts'].items()
                   if not (state.get('flow') in ('collab', 'hierarchical') and key in reports)
                   if key.startswith(('engineering/','contracts/')) or key in ('docs/详细设计方案.md','docs/验证方案.md')})


def collect_tool(work, framework, max_bytes):
    result = read_json(safe_file(work, 'result.json'))
    validate(result, read_json(Path(framework)/'schemas/tool-result.schema.json')['anyOf'][0])
    paths = {'result.json', 'tool.stdout.log', 'tool.stderr.log'}
    if 'stimulus_sha256' in result and not {'config','seed','stimulus_log'}.issubset(result):
        raise HarnessError('激励摘要缺少配置、种子或原始日志')
    if result.get('stimulus_log'):
        paths.add(result['stimulus_log'])
    if (Path(work)/'partial-result.json').exists(): paths.add('partial-result.json')
    for key in ('checks','coverage','selftests'):
        seen=set()
        for row in result[key]:
            if row['id'] in seen:
                raise HarnessError('工具结果 ID 重复: '+row['id'])
            seen.add(row['id']); paths.update(row['evidence'])
    files={}; total=0
    for name in sorted(paths):
        path=safe_file(work,name)
        total += path.stat().st_size
        if total>max_bytes:
            raise NeedsHuman('执行证据超过预算，保留作业目录等待处理')
        files[name]=path.read_bytes()
    if result['status']=='PASS' and not any(result[k] for k in ('checks','coverage','selftests')):
        raise HarnessError('空结果不能作为 PASS')
    return result,files


def failure_result(block,state,task,reason,reports=None,evidence=None,kind=None):
    """所有失败都构成可交接记录；不在 runner 内请求人工或路由阶段。"""
    aggregate={'task_id':task['id'],'basis_hash':task['basis_hash'],
               'source_fingerprint':source_fingerprint(state),'reports':reports or [],
               'status':'INFRA_ERROR','reason':reason,'error_kind':kind or error_kind(reason)}
    return save_result(block,state,task,aggregate,dict(evidence or {}))


def save_result(block,state,task,aggregate,entries):
    store=Store(block)
    if task['id']=='3.3':
        from capabilities.verification.quality import attach_implementation
        attach_implementation(block,state,task,aggregate,entries)
    elif aggregate['status']=='PASS':
        # Recheck across both old and new jobs after merging a seed extension.
        stimuli={}
        for entry in aggregate['reports']:
            result=entry['result']
            if entry['tool']=='simulate' and 'stimulus_sha256' in result:
                problem=matrix.repeated_stimulus(stimuli,result['config'],result['seed'],result['stimulus_sha256'])
                if problem:
                    aggregate.update(status='INFRA_ERROR',error_kind='INSUFFICIENT_EVIDENCE',reason=problem)
                    break
    name='evidence/integration.json' if task['id']=='3.3' else 'evidence/regression.json'
    entries[name]={'name':name,'sha256':store.put(json.dumps(aggregate,ensure_ascii=False)),
                   'task_id':task['id'],'attempt':task['attempt']}
    from capabilities.artifacts import task_directory
    write_json(task_directory(block,state,task)/'tool-result.json',aggregate)
    return aggregate,entries


def uses_vcs(config):
    return config['tools'].get('coverage',{}).get('command',[])[:2] == ['python3','/adapters/vcs_adapter.py']


def workspace(block, state, task):
    return Path(block)/'workspaces/eda'/state['run_id']/task_key(task)


def job_manifest(state, acceptance, name, pair):
    item = state['baseline']['configs']['tools']['tools'].get(name)
    if not item or not item.get('enabled') or not item.get('command') or not item.get('timeout_seconds'):
        raise HarnessError('工具入口、启用状态或时限未配置: '+name)
    job = {'tool':name,'command':item['command'],'timeout_seconds':item['timeout_seconds'],
           'source_fingerprint':source_fingerprint(state),'acceptance':acceptance}
    if 'plugin' in item:
        job.update(plugin=item['plugin'], plugin_sha256=item['plugin_sha256'])
    if pair:
        job.update(config=pair[0],seed=pair[1])
        if pair[1] in state.get('additional_seeds',{}).get(pair[0],[]):
            job['additional_seed']=True
    return job


def execute_prepared(block, framework, state, task, name, pair, *, mutation_slot=None):
    """根据已固定的工具和组合构造作业，不从插件请求接收路径、命令或环境变量。"""
    config = state['baseline']['configs']['tools']
    label = mutation_slot or matrix.job_name(name, pair)
    base = workspace(block, state, task)
    source = base/label/'source' if mutation_slot else base/'source'
    catalog.stage(config['tools'][name], framework, base/label/'job', verify=True)
    record = Path(block)/'state/jobs/eda'/(state['run_id']+'-'+task_key(task)+'-'+label+'.json')
    mounts = [(source,'/source',True),(base/label/'job','/job',True),(base/label/'work','/work',False),
              (Path(framework)/'tools','/harness-tools',True),(Path(framework)/'adapters','/adapters',True)]
    if uses_vcs(config) and name == 'coverage':
        mounts.append((base/matrix.job_name('simulate',pair)/'work','/upstream/simulate',True))
    safe_file(block, record.relative_to(block), must_exist=False)
    for source, target, _ in mounts:
        root = framework if target in ('/harness-tools','/adapters') else block
        safe_file(root, source.relative_to(root), must_exist=False)
    return execute(config, record, mounts, ['python3','/harness-tools/tool_driver.py'],
                   config['tools'][name]['timeout_seconds']+30, config.get('environment',{}))


def run(block, framework, state, task, *, combinations=None):
    """宿主准备冻结工程和作业；容器内 tool_driver 调用已配置适配程序。"""
    if task['id']=='3.4' and state.get('seed_extension') and combinations is None:
        from capabilities.eda.seed_extension import run_extension
        return run_extension(block, framework, state, task, run)
    reports=[];evidence={};store=Store(block)
    config=state['baseline']['configs']['tools']
    failure_kind='BLOCKED'
    try:
        errors=preflight(config)
        if errors:
            raise HarnessError('；'.join(errors))
        failure_kind='INVALID_EVIDENCE'
        acceptance=json.loads(store.get(state['artifacts']['contracts/acceptance.json']['sha256']))
        plan=matrix.jobs(task['id'],acceptance,state,combinations)
        from capabilities.runtime import current
        runtime = current(block, state)
        use_vcs = uses_vcs(config)
        base=workspace(block, state, task)
        source=base/'source';source.mkdir(parents=True,exist_ok=True)
        inputs=allowed_sources(state,task)
        for name,sha in inputs.items():
            store.materialize(sha,safe_file(source,name,must_exist=False))
        # 接续旧工作区时，不能让 design/*.sv 把未登记的源文件带入本轮构建。
        if use_vcs:
            design = safe_file(source, 'engineering/design', must_exist=False)
            if design.is_dir() and any(str(p.relative_to(source)) not in inputs for p in design.glob('*.sv')):
                raise HarnessError('EDA 工作区含冻结清单之外的设计源文件')
        simulations={}
        for name,pair in plan:
            failure_kind='BLOCKED'
            job=job_manifest(state, acceptance, name, pair)
            label=matrix.job_name(name,pair)
            jobdir=base/label/'job';work=base/label/'work'
            jobdir.mkdir(parents=True,exist_ok=True);work.mkdir(parents=True,exist_ok=True)
            catalog.stage(config['tools'][name], framework, jobdir)
            write_json(jobdir/'job.json',job)
            if use_vcs and name == 'coverage':
                simulation = simulations.get(pair)
                if not simulation:
                    raise HarnessError('VCS 覆盖率需要同轮仿真结果')
                if simulation['status'] != 'PASS':
                    continue
            failure_kind='TOOL_ERROR'
            if runtime is None:
                record=execute_prepared(block, framework, state, task, name, pair)
            else:
                payload={'input_sha256':digest((jobdir/'job.json').read_bytes())}
                from plugins.bundle import files as bundle_files
                frozen = bundle_files(block, {'job': jobdir, 'source': source})
                record=runtime.execute(task, 'eda', label, payload, frozen)
            if record['exit_code']:
                raise HarnessError('EDA 容器异常退出: '+label+' exit='+str(record['exit_code']))
            failure_kind='INVALID_EVIDENCE'
            result,files=collect_tool(work,framework,state['baseline']['configs']['project']['max_evidence_bytes'])
            prefix='evidence/raw/'+task['id']+'-a'+str(task['attempt'])+'/'+label+'/'
            files['job.json']=(jobdir/'job.json').read_bytes()
            for relative,data in files.items():
                key=prefix+relative
                evidence[key]={'name':key,'sha256':store.put(data),'task_id':task['id'],'attempt':task['attempt']}
            reports.append({'tool':name,'result':result,'evidence_prefix':prefix})
            if name=='simulate':
                simulations[pair]=result
            if result['status']!='PASS':
                kind=matrix.result_kind(result)
                if result['status']=='INFRA_ERROR' or kind in INFRA_KINDS:
                    return failure_result(block,state,task,result['reason'],reports,evidence,kind)
            elif pair and (result.get('config'),result.get('seed'))!=pair:
                raise HarnessError('工具响应的配置或种子与作业不符: '+label)
            elif pair and name=='simulate' and 'stimulus_sha256' not in result:
                return failure_result(block,state,task,'缺少激励摘要: '+label,reports,evidence,'INSUFFICIENT_EVIDENCE')
            if task['id']=='3.3' and result['status']!='PASS':
                break
        aggregate={'task_id':task['id'],'basis_hash':task['basis_hash'],
                   'source_fingerprint':source_fingerprint(state),'reports':reports,
                   'status':'PASS' if all(r['result']['status']=='PASS' for r in reports) else 'FAIL'}
        for row in reports:
            if row['result']['status']!='PASS':
                aggregate.update(reason=row['result']['reason'],error_kind=matrix.result_kind(row['result']))
                break
    except (HarnessError,OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as exc:
        # Preserve any files produced before an exception, including malformed
        # result.json and time-out logs. They remain in the private evidence domain.
        if 'base' in locals() and base.exists():
            total=0
            for path in sorted(base.rglob('*')):
                if path.is_file() and not path.is_symlink() and 'source' not in path.relative_to(base).parts:
                    try:
                        raw=safe_file(base,str(path.relative_to(base))).read_bytes()
                        total+=len(raw)
                        if total>state['baseline']['configs']['project']['max_evidence_bytes']:
                            break
                        key='evidence/partial/'+task['id']+'-a'+str(task['attempt'])+'/'+str(path.relative_to(base))
                        evidence[key]={'name':key,'sha256':store.put(raw),'task_id':task['id'],'attempt':task['attempt']}
                    except (HarnessError,OSError):
                        continue
        return failure_result(block,state,task,str(exc),reports,evidence,error_kind(str(exc),failure_kind))
    return save_result(block,state,task,aggregate,evidence)


def acceptance_gate(block,state):
    """独立重算各项门槛。缺证及设施异常不能由评审票抹去。"""
    from capabilities.artifacts import artifact_path, check_contract
    from capabilities.verification.quality import extend_gate
    gate=dict(passed=False,failures=[],measures={},coverage_results=[],matrix_results=[],
              execution_errors=[],infra_error=False)
    store=Store(block)

    def load(name):
        entry=state['artifacts'].get(name)
        return json.loads(store.get(entry['sha256'])) if entry else None

    try:
        spec=load('contracts/acceptance.json')
        if not spec:
            gate['failures'].append('missing_execution_evidence')
            return gate
        check_contract('contracts/acceptance.json',spec,Path(__file__).resolve().parents[2],block,state)
        matrix.combinations(spec,state)
    except (HarnessError,OSError,ValueError,KeyError,TypeError) as exc:
        matrix.issue(gate,'3.4','runner','INVALID_EVIDENCE','invalid_acceptance_matrix: '+str(exc))
        return gate
    try:
        integration=load('evidence/integration.json')
        regression=load('evidence/regression.json')
        for name,entry in state['artifacts'].items():
            if name.startswith(('engineering/','contracts/')):
                path=artifact_path(Path(block)/'runs'/state['run_id'],name)
                if not path.is_file() or digest(path.read_bytes())!=entry['sha256']:
                    matrix.issue(gate,'3.4','runner','INVALID_EVIDENCE','modified:'+name)
        results=matrix.collect_reports(gate,spec,state,store,integration,regression,source_fingerprint(state))
        matrix.evaluate(gate,spec,state,results)
        extend_gate(block,state,spec,integration or {'reports':[]},regression or {'reports':[]},gate)
    except (HarnessError,OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        matrix.issue(gate,'3.4','runner','INVALID_EVIDENCE','invalid_execution_evidence: '+str(exc))
    gate['failures']=sorted(set(gate['failures']))
    gate['passed']=not gate['failures']
    return gate


# 本执行器独立管理固定镜像和授权挂载，禁止回退到宿主执行。
JOB_KIND = 'eda'


def preflight(config):
    errors = []
    runtime = config.get("runtime")
    if runtime == "singularity":
        from capabilities import fastone
        errors.extend(fastone.preflight(config, JOB_KIND))
    elif runtime not in ("docker", "podman") or not shutil.which(runtime):
        errors.append("未安装配置的 Docker/Podman 运行时")
    if not re.fullmatch(r"[^\s]+@sha256:[a-f0-9]{64}", config.get("image") or ""):
        errors.append("镜像必须使用已存在的 name@sha256:摘要")
    if not isinstance(config.get('pids_limit'),int) or config['pids_limit']<=0:
        errors.append('容器进程数上限必须为正整数')
    try:
        if float(config.get('cpus',0))<=0:
            errors.append('CPU 上限必须为正数')
    except (TypeError,ValueError):
        errors.append('CPU 上限格式无效')
    network = config.get("network", "none")
    if network in ("host", "bridge", "default") or str(network).startswith("container:"):
        errors.append("禁止 host/default/共享容器网络")
    if runtime != "singularity" and network != "none" and not config.get("network_reviewed"):
        errors.append("需确认专用网络的出口限制，不能直接开放宿主网络")
    return errors


def container_args(config, name, mounts, command, env=None):
    """白名单构造运行参数，不接受额外 --privileged、socket 或宿主根挂载。"""
    errors = preflight(config)
    if errors:
        raise NeedsHuman("；".join(errors))
    args = [config["runtime"], "create", "--name", name, "--pull", "never",
            "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--user", "%d:%d" % (os.getuid(), os.getgid()), "--network", config["network"],
            "--memory", str(config["memory"]), "--cpus", str(config["cpus"]),
            "--pids-limit", str(config["pids_limit"]), "--tmpfs", "/tmp:rw,nosuid,nodev,size=256m",
            "--workdir", "/work"]
    if os.getuid() == 0:
        raise NeedsHuman("请使用非 root 运行 Harness")
    for source, destination, readonly in mounts:
        source = Path(source)
        if source.is_symlink() or "," in str(source) or "," in destination:
            raise HarnessError("非法挂载路径")
        args += ["--mount", "type=bind,src=%s,dst=%s%s" % (source.resolve(), destination, ",readonly" if readonly else "")]
    for key, value in (env or {}).items():
        args += ["--env", key + "=" + value]
    return args + [config["image"]] + command


def inspect(runtime, name):
    result = subprocess.run([runtime, "inspect", name], capture_output=True, text=True)
    if result.returncode:
        return None
    return json.loads(result.stdout)[0]


def _save_logs(runtime, name, record_path):
    # 运行事件只存调度器私有目录，不作为跨角色输入。
    logs = subprocess.run([runtime, "logs", name], capture_output=True)
    atomic_write(record_path.with_suffix(".stdout"), logs.stdout)
    atomic_write(record_path.with_suffix(".stderr"), logs.stderr)


def execute(config, record_path, mounts, command, timeout, env=None):
    """容器名与任务记录稳定关联；调度器重启后查询旧作业，绝不盲目重跑。"""
    if config["runtime"] == "singularity":
        from capabilities import fastone
        return fastone.execute(JOB_KIND, config, record_path, mounts, command, timeout)
    record_path = Path(record_path)
    runtime = config["runtime"]
    identity = digest({"record": str(record_path.resolve())})[:24]
    name = "block-harness-" + JOB_KIND + "-" + identity
    existing = read_json(record_path) if record_path.exists() else None
    args = container_args(config, name, mounts, command, env)
    signature = digest(args)
    if existing and existing["signature"] != signature:
        raise NeedsHuman("未完成作业的容器配置已变化，需先核对旧作业")
    current = inspect(runtime, name)
    if current is None:
        if existing:
            raise NeedsHuman("检查点中的容器不存在，需记录原因并重试该任务")
        # 先写意图记录；create 之后宕机也可按稳定名称找到容器。
        write_json(record_path, {"name": name, "runtime":runtime, "signature": signature, "started_at": now(), "created_epoch": time.time(), "state": "CREATING"})
        result = subprocess.run(args, capture_output=True, text=True)
        if result.returncode:
            raise NeedsHuman("隔离作业创建失败: " + result.stderr[-1500:])
        current = inspect(runtime, name)
    record = read_json(record_path)
    status = current["State"]["Status"]
    if status == "created":
        start = subprocess.run([runtime, "start", name], capture_output=True, text=True)
        if start.returncode:
            raise NeedsHuman("容器启动失败: " + start.stderr[-1500:])
    remaining = timeout - (time.time() - record["created_epoch"])
    if status not in ("exited", "dead"):
        try:
            if remaining <= 0:
                raise subprocess.TimeoutExpired(runtime, timeout)
            waited = subprocess.run([runtime, "wait", name], capture_output=True, text=True, timeout=remaining)
            if waited.returncode:
                raise NeedsHuman("无法查询外部作业状态；保留容器与检查点")
        except subprocess.TimeoutExpired as exc:
            subprocess.run([runtime, "stop", "--time", "10", name], capture_output=True)
            _save_logs(runtime, name, record_path)
            stopped = inspect(runtime, name)
            record["state"] = "TIMEOUT" if stopped and stopped['State']['Status'] in ('exited','dead') else "STOP_UNCONFIRMED"
            write_json(record_path, record)
            raise NeedsHuman("作业超过已批准时限，已停止容器并保留现场") from exc
    current = inspect(runtime, name)
    if current is None:
        raise NeedsHuman("作业结束状态未知，禁止重复启动")
    _save_logs(runtime, name, record_path)
    record.update(state="EXITED", exit_code=current["State"]["ExitCode"], finished_at=now())
    write_json(record_path, record)
    return record


def require_quiet_jobs(block, run_id):
    """重新尝试/切换基线前确认没有旧容器仍执行，防止重复用资源和修改工作区。"""
    for path in (Path(block)/'state/jobs'/JOB_KIND).glob(run_id+'-*.json'):
        record=read_json(path)
        if record.get('state') in ('EXITED','TIMEOUT'):
            continue
        runtime=record.get('runtime','docker')
        if runtime == 'singularity':
            raise NeedsHuman('上次 Fastone 作业尚未确认终止，请核对作业 '+record['name'])
        if not shutil.which(runtime):
            raise NeedsHuman('无法查询旧外部作业；请先恢复容器运行时')
        current=inspect(runtime,record['name'])
        if current and current['State']['Status'] not in ('exited','dead'):
            raise NeedsHuman('旧作业仍存在或正在运行：'+record['name']+'；请先接续、等待或人工停止，再创建新尝试')


def probe(config, directory):
    """部署后运行真实边界探针：未挂载宿主诱饵必须不可读，输入必须不可写。"""
    directory = Path(directory)
    if config.get('runtime') == 'singularity':
        import uuid
        directory = directory / uuid.uuid4().hex
    inp, work = directory/"input", directory/"work"
    inp.mkdir(parents=True, exist_ok=True); work.mkdir(parents=True, exist_ok=True)
    bait = directory/"forbidden-host-secret"
    bait.write_text("boundary-test-only")
    (inp/"readonly").write_text("readable")
    program = "import os,pathlib; assert not pathlib.Path(%r).exists(); assert not pathlib.Path('/var/run/docker.sock').exists(); assert pathlib.Path('/input/readonly').read_text()=='readable';\ntry:\n pathlib.Path('/input/readonly').write_text('bad')\n raise AssertionError('input writable')\nexcept PermissionError: pass\nexcept OSError as e: assert e.errno in (13,30)\nprint('BOUNDARY_PROBE_PASS')" % str(bait.resolve())
    result = execute(config, directory/"probe.json", [(inp,"/input",True),(work,"/work",False)], ["python3","-c",program],60)
    if result.get("exit_code") or b"BOUNDARY_PROBE_PASS" not in (directory/"probe.stdout").read_bytes().splitlines():
        raise NeedsHuman("隔离探针失败，请检查 "+str(directory))
    return result
