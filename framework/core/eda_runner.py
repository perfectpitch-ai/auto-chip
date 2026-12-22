"""组合固定工程并执行受信任的 EDA 适配器，收集可追溯证据。

真实工具未配置时返回人工阻塞，不使用假 PASS 或内置模型替代电路验证。
"""
import json
from pathlib import Path
from .artifacts import Store
from .artifacts import allowed_sources
from .artifacts import HarnessError, NeedsHuman, digest, read_json, safe_file, write_json
from .artifacts import validate


def source_fingerprint(state):
    return digest({key:value['sha256'] for key,value in state['artifacts'].items()
                   if key.startswith(('engineering/','contracts/')) or key in ('docs/详细设计方案.md','docs/验证方案.md')})


def collect_tool(work, framework, max_bytes):
    result = read_json(safe_file(work, 'result.json'))
    validate(result, read_json(Path(framework)/'schemas/tool-result.schema.json')['anyOf'][0])
    paths = {'result.json', 'tool.stdout.log', 'tool.stderr.log'}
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


def failure_result(block,state,task,reason,reports=None,evidence=None):
    """所有失败都构成可交接记录；不在 runner 内请求人工或路由阶段。"""
    store=Store(block)
    aggregate={'task_id':task['id'],'basis_hash':task['basis_hash'],
               'source_fingerprint':source_fingerprint(state),'reports':reports or [],
               'status':'INFRA_ERROR','reason':reason}
    entries=dict(evidence or {})
    name='evidence/integration.json' if task['id']=='3.3' else 'evidence/regression.json'
    entries[name]={'name':name,'sha256':store.put(json.dumps(aggregate,ensure_ascii=False)),
                   'task_id':task['id'],'attempt':task['attempt']}
    from .artifacts import task_directory
    write_json(task_directory(block,state,task)/'tool-result.json',aggregate)
    return aggregate,entries


def run(block, framework, state, task):
    """宿主准备冻结工程和作业；容器内 tool_driver 调用已配置适配程序。"""
    reports=[];evidence={};store=Store(block)
    config=state['baseline']['configs']['tools']
    try:
        errors=preflight(config)
        if errors:
            raise HarnessError('；'.join(errors))
        acceptance=json.loads(store.get(state['artifacts']['contracts/acceptance.json']['sha256']))
        names=['build','verification_selftest'] if task['id']=='3.3' else acceptance['required_tools']
        use_vcs = (config['tools'].get('coverage',{}).get('command',[])[:2]
                   == ['python3','/adapters/vcs_adapter.py'])
        if use_vcs and 'coverage' in names and 'simulate' in names and names.index('coverage') < names.index('simulate'):
            names = list(names)
            names.remove('simulate')
            names.insert(names.index('coverage'), 'simulate')
        base=Path(block)/'workspaces/eda'/state['run_id']/(task['id']+'-a'+str(task['attempt']))
        source=base/'source';source.mkdir(parents=True,exist_ok=True)
        for name,sha in allowed_sources(state,task).items():
            store.materialize(sha,safe_file(source,name,must_exist=False))
        for name in names:
            item=config['tools'].get(name)
            if not item or not item.get('enabled') or not item.get('command') or not item.get('timeout_seconds'):
                raise HarnessError('工具入口、启用状态或时限未配置: '+name)
            jobdir=base/name/'job';work=base/name/'work'
            jobdir.mkdir(parents=True,exist_ok=True);work.mkdir(parents=True,exist_ok=True)
            job={'tool':name,'command':item['command'],'timeout_seconds':item['timeout_seconds'],
                 'source_fingerprint':source_fingerprint(state),'acceptance':acceptance}
            write_json(jobdir/'job.json',job)
            record_path=Path(block)/'state/jobs/eda'/(state['run_id']+'-'+task['id']+'-a'+str(task['attempt'])+'-'+name+'.json')
            mounts=[(source,'/source',True),(jobdir,'/job',True),(work,'/work',False),
                    (Path(framework)/'tools','/harness-tools',True),(Path(framework)/'adapters','/adapters',True)]
            if use_vcs and name == 'coverage':
                simulation = next((r for r in reports if r['tool']=='simulate'), None)
                if not simulation:
                    raise HarnessError('VCS 覆盖率需要同轮仿真结果')
                if simulation['result']['status'] != 'PASS':
                    continue
                mounts.append((base/'simulate'/'work','/upstream/simulate',True))
            record=execute(config,record_path,mounts,
                           ['python3','/harness-tools/tool_driver.py'],item['timeout_seconds']+30,
                           config.get('environment',{}))
            if record['exit_code']:
                raise HarnessError('EDA 容器异常退出: '+name)
            result,files=collect_tool(work,framework,state['baseline']['configs']['project']['max_evidence_bytes'])
            prefix='evidence/raw/'+task['id']+'-a'+str(task['attempt'])+'/'+name+'/'
            files['job.json']=(jobdir/'job.json').read_bytes()
            for relative,data in files.items():
                key=prefix+relative
                evidence[key]={'name':key,'sha256':store.put(data),'task_id':task['id'],'attempt':task['attempt']}
            reports.append({'tool':name,'result':result,'evidence_prefix':prefix})
            if result['status']=='INFRA_ERROR':
                return failure_result(block,state,task,result['reason'],reports,evidence)
            if task['id']=='3.3' and result['status']!='PASS':
                break
        aggregate={'task_id':task['id'],'basis_hash':task['basis_hash'],
                   'source_fingerprint':source_fingerprint(state),'reports':reports,
                   'status':'PASS' if all(r['result']['status']=='PASS' for r in reports) else 'FAIL'}
    except (HarnessError,OSError,ValueError,KeyError) as exc:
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
        return failure_result(block,state,task,str(exc),reports,evidence)
    name='evidence/integration.json' if task['id']=='3.3' else 'evidence/regression.json'
    evidence[name]={'name':name,'sha256':store.put(json.dumps(aggregate,ensure_ascii=False)),
                    'task_id':task['id'],'attempt':task['attempt']}
    from .artifacts import task_directory
    write_json(task_directory(block,state,task)/'tool-result.json',aggregate)
    return aggregate,evidence


def acceptance_gate(block,state):
    """机器门槛独立于投票：检查版本、需求检查、自检与每项覆盖率。"""
    store=Store(block)
    failures=[]; measures={}; coverage_results=[]
    def load(name):
        entry=state['artifacts'].get(name)
        return json.loads(store.get(entry['sha256'])) if entry else None
    spec=load('contracts/acceptance.json')
    if spec:
        from .artifacts import check_contract
        try:
            check_contract('contracts/acceptance.json', spec, Path(__file__).resolve().parents[1], block, state)
        except (HarnessError, OSError, ValueError) as exc:
            return {'passed':False,'failures':['invalid_acceptance_matrix: '+str(exc)],'measures':{}}
    integration=load('evidence/integration.json'); regression=load('evidence/regression.json')
    if not spec or not integration or not regression:
        return {'passed':False,'failures':['missing_execution_evidence'],'measures':{}}
    expected=source_fingerprint(state)
    # A published snapshot is also checked against its materialized current view.
    from .artifacts import artifact_path
    for name,entry in state['artifacts'].items():
        if name.startswith(('engineering/','contracts/')):
            path=artifact_path(Path(block)/'runs'/state['run_id'],name)
            if not path.is_file() or digest(path.read_bytes())!=entry['sha256']:
                failures.append('modified:'+name)
    for report in (integration,regression):
        if report['source_fingerprint']!=expected:
            failures.append('stale_'+report['task_id'])
        if report['status']!='PASS':
            failures.append('execution_'+report['task_id'])
    results=[x['result'] for r in (integration,regression) for x in r['reports']]
    for report in (integration,regression):
        for entry in report['reports']:
            prefix=entry.get('evidence_prefix','')
            for field in ('checks','coverage','selftests'):
                for row in entry['result'][field]:
                    for proof in row['evidence']:
                        artifact=state['artifacts'].get(prefix+proof)
                        if not artifact:
                            failures.append('missing_proof:'+row['id'])
                        else:
                            try: store.get(artifact['sha256'])
                            except (HarnessError,OSError): failures.append('corrupt_proof:'+row['id'])
    checks={}; coverage={}; selftests={}
    for result in results:
        for check in result['checks']:
            # 同 ID 多次执行，只要一次失败就不允许后一次 PASS 覆盖。
            checks[check['id']]=checks.get(check['id'],True) and check['status']=='PASS'
        for point in result['coverage']:
            key=(point['id'],point['config'],point['kind'])
            if key in coverage:
                failures.append('duplicate_coverage_'+point['id'])
            coverage[key]=point['value']
        for test in result['selftests']:
            if test['id'] in selftests:
                failures.append('duplicate_selftest_'+test['id'])
            selftests[test['id']]=test
    for check in spec['required_checks']:
        measures[check]=100 if checks.get(check,False) else 0
        if not checks.get(check,False): failures.append(check)
    for target in spec['coverage_targets']:
        value=coverage.get((target['id'],target['config'],target['kind']))
        coverage_results.append(dict(target,actual=value,passed=value is not None and value>=target['threshold']))
        measures[target['id']]=value if value is not None else -1
        if value is None or value<target['threshold']: failures.append(target['id'])
    for required in spec['required_selftests']:
        test=selftests.get(required['id'])
        valid=bool(test and test['status']=='PASS' and test['mode']==required['mode'] and test['expected_checker']==required['expected_checker'])
        if valid and required['mode'] in ('negative','end_to_end'):
            valid=test['injected'] and test['detected'] and test['observed_checker']==required['expected_checker']
        if valid and required['mode']=='positive':
            valid=not test['injected'] and not test['detected']
        measures[required['id']]=100 if valid else 0
        if not valid: failures.append(required['id'])
    # 必需工具也不能被少数结果文件代替。
    actual={x['tool'] for x in regression['reports']}
    if not set(spec['required_tools']).issubset(actual): failures.append('missing_required_tools')
    if not {'build','verification_selftest'}.issubset({x['tool'] for x in integration['reports']}):
        failures.append('missing_integration_tools')
    return {'passed':not failures,'failures':sorted(set(failures)),'measures':measures,
            'coverage_results':coverage_results}


# 以下为本 runner 私有的隔离后端；不经另一个 runner 或共享 isolation 模块。
JOB_KIND = 'eda'
"""容器边界与可恢复外部作业。

禁止静默退回宿主执行。镜像必须按摘要固定；只挂载本任务输入和输出。
网络是否仅允许模型端点/许可证服务由部署者落实并明确确认。
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from .artifacts import HarnessError, NeedsHuman, digest, now, read_json, write_json


def preflight(config, agent=False):
    errors = []
    runtime = config.get("runtime")
    if runtime == "singularity":
        from . import fastone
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
    if agent:
        if network == "none":
            errors.append("Codex 需要已审查的模型服务网络")
        if not config.get("model"):
            errors.append("尚未配置模型")
        if not config.get("timeout_seconds") or config["timeout_seconds"] <= 0:
            errors.append("尚未配置 Agent 运行时限")
        if not config.get("allow_secret_mount") or not config.get("auth_file"):
            errors.append("尚未配置专用 Codex 认证文件及使用许可")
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


def execute(config, record_path, mounts, command, timeout, env=None):
    """容器名与任务记录稳定关联；调度器重启后查询旧作业，绝不盲目重跑。"""
    if config["runtime"] == "singularity":
        from . import fastone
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
            logs = subprocess.run([runtime, "logs", name], capture_output=True)
            from .artifacts import atomic_write
            atomic_write(record_path.with_suffix(".stdout"), logs.stdout)
            atomic_write(record_path.with_suffix(".stderr"), logs.stderr)
            stopped = inspect(runtime, name)
            record["state"] = "TIMEOUT" if stopped and stopped['State']['Status'] in ('exited','dead') else "STOP_UNCONFIRMED"
            write_json(record_path, record)
            raise NeedsHuman("作业超过已批准时限，已停止容器并保留现场") from exc
    current = inspect(runtime, name)
    if current is None:
        raise NeedsHuman("作业结束状态未知，禁止重复启动")
    logs = subprocess.run([runtime, "logs", name], capture_output=True)
    # 运行事件只存调度器私有目录，不作为跨角色输入。
    from .artifacts import atomic_write
    atomic_write(record_path.with_suffix(".stdout"), logs.stdout)
    atomic_write(record_path.with_suffix(".stderr"), logs.stderr)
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
