"""Codex CLI 容器适配器；显式会话 ID，禁止 --last 跨角色恢复。"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from . import agent_auth
from .artifacts import prepare, task_workspace, task_basis, collect
from .artifacts import HarnessError, NeedsHuman, atomic_write, digest, now, read_json, write_json


def _endpoint(config):
    return agent_auth.base_url(config.get("api_base_url") or agent_auth.OPENAI_BASE_URL)


def codex_command(config, session=None):
    """除挂载边界外，关闭云应用、浏览器、插件和内部子 Agent 等旁路。"""
    command=[config.get('codex_binary','codex'),'exec','--strict-config',
             '--sandbox','workspace-write','--add-dir','/outbox',
             '--skip-git-repo-check','--ignore-user-config','--ignore-rules',
             '-c','web_search="disabled"','-c','mcp_servers={}']
    if config.get("auth_mode") in ("config", "api_key", "aicli"):
        settings = {
            "model_provider": "harness",
            "model_providers.harness.name": "Harness",
            "model_providers.harness.base_url": _endpoint(config),
            "model_providers.harness.env_key": "HARNESS_SESSION_KEY",
            "model_providers.harness.wire_api": "responses",
            "model_providers.harness.requires_openai_auth": False,
            "model_providers.harness.supports_websockets": False,
            "shell_environment_policy.exclude": ["HARNESS_SESSION_KEY"],
            "analytics.enabled": False,
        }
        for name, value in settings.items():
            command.extend(["-c", name + "=" + json.dumps(value, ensure_ascii=False)])
    for feature in ('apps','plugins','remote_plugin','browser_use','browser_use_external',
                    'browser_use_full_cdp_access','computer_use','skill_search','skill_mcp_dependency_install',
                    'multi_agent','multi_agent_v2','agent_message_board','agent_message_board_mcp',
                    'external_agent_memory_import','guardian_conversation_history_tools'):
        command += ['--disable',feature]
    command.append('--json')
    if config.get("model"):
        command += ['--model', config['model']]
    command += ['--output-schema','/input/schemas/submission.schema.json',
                '--output-last-message','/outbox/submission.json']
    if session:
        command += ['resume',session]
    command.append('读取 /input/AGENTS.md 和 /input/task.json，完成该任务。只使用 /input 的授权材料；工程写 /work，提交文件写 /outbox。最后输出符合 submission.schema.json 的 JSON。')
    return command


def cli_command(config, session=None):
    """固定启动入口。用户只选择 CLI，不参与拼接命令或指定执行路径。"""
    builders = {"codex": codex_command}
    builder = builders.get(config.get("cli", "codex"))
    if builder is None:
        raise NeedsHuman("未支持的 Agent CLI，目前仅支持 codex")
    return builder(config, session)


def run(block, framework, state, task):
    config = state["baseline"]["configs"]["agents"]
    errors, key = _preflight(config, agent=True, block=block)
    if errors:
        raise NeedsHuman("；".join(errors))
    record_path = Path(block)/"state/jobs/agent"/(state["run_id"]+"-"+task["id"]+"-"+str(task["attempt"])+".json")
    if record_path.exists():
        # 活跃容器可能仍绑定旧输入目录；恢复时不能删除重建这个目录。
        base=task_workspace(block,task)
        outbox=base/'outbox'
        contract=read_json(base/'input/task.json')
        if contract['basis_hash']!=task['basis_hash'] or contract['role']!=task['role']:
            raise NeedsHuman('恢复输入包与作业版本不匹配')
    else:
        base, outbox = prepare(block, framework, state, task)
    # 切换认证方式或网关时，不能把旧的 auth.json 和会话历史交给新网关。
    suffix = "" if key is None else "-" + digest([config["auth_mode"], _endpoint(config)])[:16]
    session_id = task["role"] + suffix
    session_home = Path(block)/"workspaces"/task["role"]/("session" + suffix)
    session_home.mkdir(parents=True,exist_ok=True)
    auth_target = session_home/"auth.json"
    if key is None:
        auth = Path(config["auth_file"]).expanduser()
        if not auth.is_file() or auth.is_symlink():
            raise NeedsHuman("专用认证文件不存在或不是普通文件")
        if not auth_target.exists():
            atomic_write(auth_target, auth.read_bytes())
    elif auth_target.exists() or auth_target.is_symlink():
        raise NeedsHuman("API 会话目录内存在 auth.json，请核对该角色的认证文件")
    session = state["sessions"].get(session_id)
    command=cli_command(config,session)
    record = execute(config, record_path,
                     [(base/"input", "/input", True),(base/"work", "/work", False),
                      (outbox, "/outbox", False),(session_home, "/codex", False)],
                     command, config["timeout_seconds"], {"CODEX_HOME":"/codex"}, api_key=key)
    if record["exit_code"]:
        raise NeedsHuman("Agent 执行失败，查看私有作业日志；未把退出成功当业务通过")
    events = record_path.with_suffix(".stdout").read_text(errors="replace").splitlines()
    for line in events:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "thread.started" and event.get("thread_id"):
            state["sessions"][session_id] = event["thread_id"]
    submission = outbox/"submission.json"
    if not submission.is_file():
        raise NeedsHuman("Agent 没有生成结构化提交")
    if submission.stat().st_size>state['baseline']['configs']['project']['max_submission_bytes']:
        raise NeedsHuman('结构化提交超过配置预算')
    return read_json(submission), outbox


# 以下为本 runner 私有的隔离后端；不经另一个 runner 或共享 isolation 模块。
JOB_KIND = 'agent'
"""容器边界与可恢复外部作业。

禁止静默退回宿主执行。镜像必须按摘要固定；只挂载本任务输入和输出。
网络是否仅允许模型端点/许可证服务由部署者落实并明确确认。
"""
def preflight(config, agent=False, *, block=None):
    return _preflight(config, agent, block=block)[0]


def _preflight(config, agent, *, block=None):
    errors = []
    key = None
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
        if not config.get("model") and config.get("auth_mode") != "config":
            errors.append("尚未配置模型")
        if not config.get("timeout_seconds") or config["timeout_seconds"] <= 0:
            errors.append("尚未配置 Agent 运行时限")
        try:
            key = agent_auth.credential(config, block=block)
        except ValueError as exc:
            errors.append(str(exc))
    return errors, key


def container_args(config, name, mounts, command, env=None, *, interactive=False):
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
    if interactive:
        args.extend(["--interactive", "--entrypoint", "python3"])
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


# 仅 API 模式使用。由容器内 Python 从启动管道接收密钥，交给 Codex 后关闭输入。
# 不通过容器配置、挂载文件、命令行或提示词传送密钥。
_KEY_BOOTSTRAP = """import os, sys
line = sys.stdin.buffer.readline(8194)
if not line.endswith(b'\\n') or len(line) <= 1:
    sys.exit('missing Agent credential')
os.environ['HARNESS_SESSION_KEY'] = line[:-1].decode('ascii')
with open(os.devnull, 'rb') as empty:
    os.dup2(empty.fileno(), 0)
os.execvp(sys.argv[1], sys.argv[1:])
"""


def _save_logs(runtime, target, record_path, key):
    logs = subprocess.run([runtime, "logs", target], capture_output=True)
    for suffix, data in ((".stdout", logs.stdout), (".stderr", logs.stderr)):
        if key is not None:
            data = data.replace(key.encode("ascii"), b"[REDACTED]")
        atomic_write(record_path.with_suffix(suffix), data)


def execute(config, record_path, mounts, command, timeout, env=None, *, api_key=None):
    """容器名与任务记录稳定关联；调度器重启后查询旧作业，绝不盲目重跑。"""
    if config["runtime"] == "singularity":
        from . import fastone
        return fastone.execute(JOB_KIND, config, record_path, mounts, command, timeout, api_key)
    record_path = Path(record_path)
    runtime = config["runtime"]
    identity = digest({"record": str(record_path.resolve())})[:24]
    name = "block-harness-" + JOB_KIND + "-" + identity
    existing = read_json(record_path) if record_path.exists() else None
    if api_key is not None:
        command = ["-I", "-c", _KEY_BOOTSTRAP] + command
    args = container_args(config, name, mounts, command, env, interactive=api_key is not None)
    signature = digest(args)
    if existing and existing["signature"] != signature:
        raise NeedsHuman("未完成作业的容器配置已变化，需先核对旧作业")
    current = inspect(runtime, name)
    if current and not existing:
        raise NeedsHuman("存在无作业记录的同名容器，拒绝启动")
    if current is None:
        if existing:
            raise NeedsHuman("检查点中的容器不存在，需记录原因并重试该任务")
        # 先写意图记录；create 之后宕机也可按稳定名称找到容器。
        record = {"name": name, "runtime":runtime, "signature": signature, "started_at": now(), "created_epoch": time.time(), "state": "CREATING"}
        write_json(record_path, record)
        result = subprocess.run(args, capture_output=True, text=True)
        if result.returncode:
            raise NeedsHuman("隔离作业创建失败: " + result.stderr[-1500:])
        if api_key is not None:
            record["container_id"] = result.stdout.strip()
            write_json(record_path, record)
        current = inspect(runtime, name)
    if not current:
        raise NeedsHuman("无法确认创建后的容器状态，拒绝启动")
    record = read_json(record_path)
    if api_key is not None:
        # 只把密钥发给本次 create 返回的容器 ID。恢复时拒绝同名替换。
        target = record.get("container_id")
        if not target or target != current.get("Id"):
            raise NeedsHuman("容器 ID 与创建记录不匹配，拒绝传递凭据")
    else:
        target = name
    status = current["State"]["Status"]
    remaining = timeout - (time.time() - record["created_epoch"])
    if status not in ("exited", "dead"):
        try:
            if remaining <= 0:
                raise subprocess.TimeoutExpired(runtime, timeout)
            if status in ("created", "configured") and api_key is not None:
                # start -ai 等到进程退出。返回码也可能来自 Codex，统一由 inspect 判定。
                subprocess.run([runtime, "start", "--attach", "--interactive", target],
                               input=api_key.encode("ascii") + b"\n", timeout=remaining,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                if status in ("created", "configured"):
                    start = subprocess.run([runtime, "start", target], capture_output=True, text=True)
                    if start.returncode:
                        raise NeedsHuman("容器启动失败: " + start.stderr[-1500:])
                waited = subprocess.run([runtime, "wait", target], capture_output=True, text=True, timeout=remaining)
                if waited.returncode:
                    raise NeedsHuman("无法查询外部作业状态；保留容器与检查点")
        except subprocess.TimeoutExpired as exc:
            subprocess.run([runtime, "stop", "--time", "10", target], capture_output=True)
            _save_logs(runtime, target, record_path, api_key)
            stopped = inspect(runtime, target)
            record["state"] = "TIMEOUT" if stopped and stopped['State']['Status'] in ('exited','dead') else "STOP_UNCONFIRMED"
            write_json(record_path, record)
            raise NeedsHuman("作业超过已批准时限，已停止容器并保留现场") from exc
    current = inspect(runtime, target)
    if current is None or current["State"]["Status"] not in ("exited", "dead"):
        raise NeedsHuman("无法确认容器已退出，请检查容器状态，禁止重复启动")
    _save_logs(runtime, target, record_path, api_key)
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
        current=inspect(runtime,record.get('container_id', record['name']))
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


def execute_task(ctx, task):
    """执行、格式校验与提交收集；不决定阶段去向，不自动重试失败评审。"""
    if task.get('resource_blocker'):
        raise HarnessError(task['resource_blocker'])
    budget=ctx.state['baseline']['configs']['project']['max_agent_calls']
    charged=task.get('charged_attempt')==task['attempt']
    if not charged:
        if budget is None or ctx.state['counters']['agent_calls']>=budget:
            raise HarnessError('Agent 调用预算未配置或已用完')
        ctx.state['counters']['agent_calls']+=1
        task['charged_attempt']=task['attempt']
        ctx.save('agent_budget_reserved:'+task['id'])
    if task['kind']=='review':
        from .artifacts import allowed_sources, artifact_path, digest
        group=task['review_group']+'-a'+str(task['attempt'])
        sources=allowed_sources(ctx.state,task)
        previous=ctx.state['review_snapshots'].get(group)
        if previous is not None and previous!=sources:
            raise HarnessError('独立评审期间材料发生变化；不得混合不同版本投票')
        ctx.state['review_snapshots'][group]=sources
        for name,sha in sources.items():
            if name in ctx.state['artifacts']:
                path=artifact_path(ctx.run_dir,name)
                if not path.is_file() or digest(path.read_bytes())!=sha:
                    raise HarnessError('评审材料被修改或丢失: '+name)
        ctx.save('review_snapshot_fixed:'+group)
    packet,outbox=(ctx.agent_backend or run)(ctx.block,ctx.framework,ctx.state,task)
    if task_basis(ctx.state,task)!=task['basis_hash']:
        raise HarnessError('任务执行期间依赖改变，拒绝接收过期提交')
    record=collect(ctx.block,ctx.framework,ctx.state,task,packet,outbox)
    task['record']=record
    task['outcome']=packet['status']
    ctx.publish(task,record['artifacts'])
    return record
