"""Codex CLI 容器适配器；显式会话 ID，禁止 --last 跨角色恢复。"""
import copy
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from datetime import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from capabilities.agents.identity import PAIRED_SEATS, independent
from capabilities.agents import agent_auth, agent_probe
from capabilities.review import plan_history
from capabilities.agents.agent_probe import require_probe
from capabilities.artifacts import prepare, task_workspace, task_basis, task_key, collect, safe_file
from capabilities.artifacts import HarnessError, NeedsHuman, atomic_write, digest, now, read_json, write_json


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
    if config.get("cli", "codex") != "codex":
        raise NeedsHuman("未支持的 Agent CLI，目前仅支持 codex")
    return codex_command(config, session)


def _isolated(state):
    cfg = state["baseline"]["configs"]
    policy = cfg["project"].get("assurance", {})
    check_review_models(cfg, state.get("flow", "classic"))
    return "reviewer_models" in cfg["agents"] or policy.get("isolation", False)


def _require_three(config):
    names = config.get("reviewer_models")
    if not isinstance(names, list) or len(names) != 3:
        raise NeedsHuman("classic 独立多模型评审需要在 config/cli.yaml 配置三个不同的 reviewer_models")


def check_review_models(cfg, flow, *, paired_reviews=False):
    """按实际选中的流程检查席位数，命令行可覆盖 workflow.yaml 中的 flow。"""
    config = cfg["agents"]
    if cfg["project"].get("assurance", {}).get("multi_model") or (flow == "classic" and "reviewer_models" in config):
        _require_three(config)
    if paired_reviews:
        paired_models(config)


def paired_models(config):
    """协作双审按模型系列选席，不依赖三席模板中的 Gemini 序号。"""
    try:
        pair = agent_auth.reviewer_pair(config.get("reviewer_models"))
    except ValueError as exc:
        raise HarnessError("双审需要在 config/cli.yaml 配置 reviewer_models，" + str(exc)) from exc
    if not pair:
        raise HarnessError("双审需要 reviewer_models 中至少一个 GPT 和唯一一个 Gemini，禁止用默认模型代替")
    return pair


def strict_reviewer(config, task):
    """直接执行及宿主 worker 使用同一条凭据和身份核对规则。"""
    return (task["id"] in PAIRED_SEATS or
            (task.get("kind") == "review" and independent(task) and "reviewer_models" in config))


def task_config(config, task):
    """先在完整基线上核对凭据，再仅为本次评审选择模型，绝不改动基线。"""
    family = PAIRED_SEATS.get(task["id"])
    if family:
        if task.get("kind") != "agent":
            raise NeedsHuman("双审任务类型不匹配")
        model = paired_models(config)[family]
    else:
        if "reviewer_models" not in config or task["id"] == "3.5.check":
            return config
        match = re.fullmatch(r"(2\.4|2\.5|3\.5)\.r([123])", task["id"])
        if not match and task.get("kind") != "review":
            return config
        if not match or task.get("kind") != "review" or task.get("review_group") != match[1]:
            raise NeedsHuman("未能确定独立评审位，拒绝改用默认模型")
        _require_three(config)
        model = config["reviewer_models"][int(match[2])-1]
    selected = dict(config, model=model)
    # 仅在已核对的评审路由上转换协议，不改变其他角色或重试时自动切换。
    if (config.get("api_base_url"), selected["model"]) == ("https://ppaibb.space/v1", "gemini-4-neon"):
        selected["reviewer_wire_api"] = "chat_completions"
    return selected


def _confirmed(config, audit):
    return (config.get("runtime") == "singularity"
            and audit.get("source") == "gateway_https_" + config.get("reviewer_wire_api", "responses")
            and not audit.get("error")
            and audit.get("requested_model") == config["model"]
            and audit.get("actual_model") == agent_auth.expected_model(config)
            and type(audit.get("requests")) is int and audit["requests"] > 0
            and type(audit.get("completed")) is int and audit["requests"] == audit["completed"])


def check_paired_identity(state, task):
    """汇总和交付时从锁定的收据复核身份，不能仅信任报告自述。"""
    baseline = state["baseline"]["configs"]["agents"]
    if task["id"] not in PAIRED_SEATS:
        raise HarnessError("不是已授权的协作双审任务")
    config = task_config(baseline, task)
    audit = (task.get("record") or {}).get("model_audit") or {}
    if (not isinstance(audit, dict) or audit.get("strict") is not True
            or audit.get("status") != "confirmed" or not isinstance(audit.get("probe"), str)
            or not re.fullmatch("[0-9a-f]{64}", audit["probe"])
            or not _confirmed(config, audit)):
        raise HarnessError("双审缺少已确认的模型身份或隔离记录 " + task["id"])


def _audit_job(state, task, config, record):
    """只信任宿主代理记录，不读取模型提交或容器标准输出内自报的身份。"""
    audit = task["model_audit"]
    reported = record.get("model_audit") or {}
    if config["runtime"] == "singularity":
        for k in ("actual_model", "model_version", "requests", "completed", "error",
                  "input_tokens", "output_tokens", "cost", "source"):
            if k in reported:
                audit[k] = reported[k]
    if record.get("started_at") and record.get("finished_at"):
        start, end = (datetime.fromisoformat(record[k]) for k in ("started_at", "finished_at"))
        audit["seconds"] = (end - start).total_seconds()
    if record["exit_code"]:
        audit["error"] = audit.get("error") or "agent_exit_" + str(record["exit_code"])
        raise NeedsHuman("Agent 执行失败，请核对私有作业日志及模型调用记录")
    confirmed = reported.get("requested_model") == config["model"] and _confirmed(config, audit)
    if audit["strict"] and not confirmed:
        audit["error"] = audit.get("error") or "missing_gateway_identity"
        raise NeedsHuman("评审模型身份缺失或不一致，暂停评审，不使用替代模型")
    if audit["strict"] and task["kind"] == "review":
        for other in state["tasks"].values():
            if (other["id"] != task["id"] and other.get("kind") == "review"
                    and other.get("review_group") == task["review_group"] and other.get("status") == "DONE"):
                peer = other.get("record", {}).get("model_audit", {})
                if (not peer.get("strict") or peer.get("status") != "confirmed"
                        or peer.get("actual_model") != agent_auth.expected_model(task_config(config, other))
                        or peer["actual_model"].casefold() == audit["actual_model"].casefold()):
                    audit["error"] = "review_model_conflict"
                    raise NeedsHuman("同组评审模型重复或缺少身份实证")
    audit["status"] = "confirmed" if confirmed else "unverified"


def _check_session(sessions, name, value):
    if (not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", value)
            or any(k != name and v == value for k, v in sessions.items())):
        raise NeedsHuman("会话标识非法或被其他角色复用")


def record_file(block, state, task):
    return Path(block)/"state/jobs/agent"/(state["run_id"]+"-"+task["id"]+"-"+str(task["attempt"])+".json")


def session_scope(block, state, task, config, key):
    isolated, standalone = _isolated(state), independent(task)
    # 评审逐次冷启动。严格隔离的修复由本侧方案、快照、修复记录和受控反馈恢复上下文。
    paired = state.get("flow") in ("collab","hierarchical","dual") and task.get("role_base") in ("design", "verification", "debug")
    fresh = standalone or (isolated and not paired and task.get("mode") == "repair")
    scope = [state["run_id"], task["role"], config.get("auth_mode"), _endpoint(config), config.get("model")]
    if fresh:
        scope.extend([task["id"], task["attempt"]])
    author = paired or task['id'] in plan_history.AUTHORS
    suffix = "" if key is None and not (isolated or fresh or author) else "-" + digest(scope)[:24]
    session_id = task["role"] + suffix
    session_home = Path(block)/"workspaces"/task["role"]/("session" + suffix)
    return fresh, author, session_id, session_home


def execute_prepared(state, config, key, record_path, base, outbox, scope):
    """直接调用和受信任 worker 共用同一份会话恢复与容器启动逻辑。"""
    fresh, author, session_id, session_home = scope
    if session_home.is_symlink() or (fresh and not record_path.exists()
                                     and session_home.exists() and any(session_home.iterdir())):
        raise NeedsHuman("会话目录不可信或已有独立评审历史")
    # 角色会话目录丢失时，依赖已固定的完整底稿和本轮反馈冷启动。接续旧作业时不改变命令。
    lost_session = author and not record_path.exists() and not session_home.exists()
    session_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    auth_target = safe_file(session_home, "auth.json", must_exist=False)
    if key is None:
        auth = Path(config["auth_file"]).expanduser()
        if not auth.is_file() or auth.is_symlink():
            raise NeedsHuman("专用认证文件不存在或不是普通文件")
        if not auth_target.exists():
            atomic_write(auth_target, auth.read_bytes())
    elif auth_target.exists() or auth_target.is_symlink():
        raise NeedsHuman("API 会话目录内存在 auth.json，请核对该角色的认证文件")
    session = None if fresh or lost_session else state["sessions"].get(session_id)
    if session:
        _check_session(state["sessions"], session_id, session)
    command=cli_command(config,session)
    return execute(config, record_path,
                   [(base/"input", "/input", True),(base/"work", "/work", False),
                    (outbox, "/outbox", False),(session_home, "/codex", False)],
                   command, config["timeout_seconds"], {"CODEX_HOME":"/codex"}, api_key=key)


def run(block, framework, state, task, *, authorize, owner=None):
    """The caller must verify the dispatch against its trusted workflow before preparing any mounts."""
    authorize(block, state, task, framework=framework)
    baseline = state["baseline"]["configs"]["agents"]
    config = task_config(baseline, task)
    strict = strict_reviewer(config, task)
    task["model_audit"] = dict(requested_model=config.get("model"), actual_model=None,
                               expected_model=agent_auth.expected_model(config) if config.get("model") else None,
                               strict=strict, status="unavailable")
    isolated = _isolated(state)
    if isolated:
        task["model_audit"]["probe"] = require_probe(owner or block, framework, baseline)
    reviewer_model = config["model"] if strict else None
    errors, key = _preflight(baseline, agent=True, block=owner or block, reviewer_model=reviewer_model)
    if errors:
        task["model_audit"]["error"] = "preflight_failed"
        raise NeedsHuman("；".join(errors))
    record_path = record_file(block, state, task)
    if record_path.exists():
        # 活跃容器可能仍绑定旧输入目录；恢复时不能删除重建这个目录。
        base=task_workspace(block,task)
        outbox=base/'outbox'
        contract=read_json(base/'input/task.json')
        if contract['basis_hash']!=task['basis_hash'] or contract['role']!=task['role']:
            raise NeedsHuman('恢复输入包与作业版本不匹配')
    else:
        if isolated:
            workspace = task_workspace(block, task)
            if any(p.exists() and any(p.iterdir()) for p in (workspace/"work", workspace/"outbox")):
                raise NeedsHuman("未启动的任务已有工作文件或提交，拒绝混用")
        base, outbox = prepare(block, framework, state, task)
    scope = session_scope(block, state, task, config, key)
    fresh, _, session_id, _ = scope
    try:
        from capabilities.runtime import current
        runtime = current(block, state)
        if runtime is None:
            record = execute_prepared(state, config, key, record_path, base, outbox, scope)
        else:
            # RPC 中没有凭据、宿主路径或可执行的命令。worker 在宿主重新核对基线后取密钥。
            payload = {"input_sha256": digest((base/"input/task.json").read_bytes())}
            from plugins.bundle import files
            record = runtime.execute(task, "agent", "agent", payload, files(block, {"input": base/"input"}))
    except (HarnessError, OSError, ValueError):
        task["model_audit"]["error"] = "job_not_completed"
        raise
    _audit_job(state, task, config, record)
    events = record_path.with_suffix(".stdout").read_text(errors="replace").splitlines()
    for line in events:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if (not fresh and isinstance(event, dict) and event.get("type") == "thread.started"
                and event.get("thread_id")):
            state["sessions"][session_id] = event["thread_id"]
    submission = safe_file(outbox, "submission.json")
    if submission.stat().st_size>state['baseline']['configs']['project']['max_submission_bytes']:
        raise NeedsHuman('结构化提交超过配置预算')
    return read_json(submission), outbox


# 本执行器独立管理固定镜像和授权挂载，禁止回退到宿主执行。
JOB_KIND = 'agent'


def preflight(config, agent=False, *, block=None, check_reviewers=True):
    errors, _ = _preflight(config, agent, block=block)
    # doctor 一次检查所有独立凭据，实际派发仅读取所选评审位的凭据。
    if agent and check_reviewers:
        for model in config.get("reviewer_api_key_env", {}):
            try:
                agent_auth.credential(config, block=block, reviewer_model=model)
            except ValueError as exc:
                if str(exc) not in errors:
                    errors.append(str(exc))
    return errors


def _preflight(config, agent, *, block=None, reviewer_model=None):
    errors = []
    key = None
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
    if agent:
        if "reviewer_models" in config and runtime != "singularity":
            errors.append("多模型评审需要可核验响应身份的 Fastone 宿主代理，直连模式不可用")
        if network == "none":
            errors.append("Codex 需要已审查的模型服务网络")
        if not config.get("model") and config.get("auth_mode") != "config":
            errors.append("尚未配置模型")
        if not config.get("timeout_seconds") or config["timeout_seconds"] <= 0:
            errors.append("尚未配置 Agent 运行时限")
        try:
            key = agent_auth.credential(config, block=block, reviewer_model=reviewer_model)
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


def execute(config, record_path, mounts, command, timeout, env=None, *, api_key=None, isolation_probe=False):
    """容器名与任务记录稳定关联；调度器重启后查询旧作业，绝不盲目重跑。"""
    if config["runtime"] == "singularity":
        from capabilities import fastone
        return fastone.execute(JOB_KIND, config, record_path, mounts, command, timeout, api_key,
                               isolation_probe=isolation_probe)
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


def probe(config, directory, *, framework=None):
    """运行不带凭据的双角色边界自测，保留每次探针的原始作业与日志。"""
    root = framework or Path(__file__).resolve().parents[2]
    return agent_probe.probe(config, directory, root, execute)


def _reserve(ctx, task, *, checked_groups=None):
    """只在主线程固定授权材料和预留额度。重启接续同一尝试时不得重复计次。"""
    if task.get('resource_blocker'):
        raise HarnessError(task['resource_blocker'])
    task.pop("model_audit", None)
    if _isolated(ctx.state):
        if ctx.agent_backend is not None:
            raise NeedsHuman("启用隔离验收时不接受注入后端的模型或隔离声明")
        require_probe(getattr(ctx, "owner", None) or ctx.block, ctx.framework, ctx.state["baseline"]["configs"]["agents"])
    budget=ctx.state['baseline']['configs']['project']['max_agent_calls']
    charged=task.get('charged_attempt')==task['attempt']
    if not charged and (budget is None or ctx.state['counters']['agent_calls']>=budget):
        raise HarnessError('Agent 调用预算未配置或已用完')
    if task['kind']=='review':
        from capabilities.artifacts import allowed_sources, artifact_path
        from capabilities.review.classic import prepare_review
        prepare_review(ctx.state, task)
        group=task_key(ctx.state['tasks'][task['review_group']])
        sources=allowed_sources(ctx.state,task)
        previous=ctx.state['review_snapshots'].get(group)
        if previous is not None and previous!=sources:
            raise HarnessError('独立评审期间材料发生变化；不得混合不同版本投票')
        # 同一批在启动前只校验一次相同材料，分步执行、重试和恢复时重新校验。
        if checked_groups is None or group not in checked_groups:
            for name, sha in sources.items():
                if name in ctx.state['artifacts']:
                    path = artifact_path(ctx.run_dir, name)
                    if not path.is_file() or digest(path.read_bytes()) != sha:
                        raise HarnessError('评审材料被修改或丢失: '+name)
            ctx.state['review_snapshots'][group] = sources
            ctx.save('review_snapshot_fixed:'+group)
            if checked_groups is not None:
                checked_groups.add(group)
    if not charged:
        ctx.state['counters']['agent_calls']+=1
        task['charged_attempt']=task['attempt']
        # 同批只占用一次 Agent 调用，每个问题分别累计修复和复验次数。
        issue_ids = task.get('issue_ids') or ([task['issue_id']] if task.get('issue_id') else [])
        for key in issue_ids:
            issue = ctx.state['issues'][key]
            token = task.get('repair_origin', task_key(task))
            if token not in issue.setdefault('dispatches', []):
                issue['dispatches'].append(token)
                issue['repairs'] += 1
                issue['awaiting_evaluation'] = True
        ctx.save('agent_budget_reserved:'+task['id'])


def _collect(ctx, task, packet, outbox):
    from capabilities import agent_report
    if task_basis(ctx.state,task)!=task['basis_hash']:
        raise HarnessError('任务执行期间依赖改变，拒绝接收过期提交')
    record=collect(ctx.block,ctx.framework,ctx.state,task,packet,outbox)
    task['record']=record
    task['outcome']=agent_report(ctx.state, task, record)['code']
    ctx.publish(task,record['artifacts'])
    plan_history.received(ctx, task, record)
    return record


def _backend(ctx):
    if ctx.agent_backend:
        return ctx.agent_backend
    # 子线只在宿主读取父 Block 的凭据与探针，不把密钥复制到子工程。
    from functools import partial
    return partial(run, authorize=ctx.authorize_workspace, owner=getattr(ctx, 'owner', None))


def execute_task(ctx, task):
    """单步和串行路径与并行路径使用相同的预留与收件规则。"""
    _reserve(ctx, task)
    packet, outbox = _backend(ctx)(ctx.block, ctx.framework, ctx.state, task)
    return _collect(ctx, task, packet, outbox)


def _merge_session(current, original, worker, task):
    changes = {k: v for k, v in worker.items() if original.get(k) != v}
    if not changes:
        return
    if independent(task) or len(changes) != 1:
        raise NeedsHuman('本次任务不能更新其他角色的会话')
    name, value = next(iter(changes.items()))
    if name != task['role'] and not name.startswith(task['role']+'-'):
        raise NeedsHuman('本次任务不能更新其他角色的会话')
    _check_session(current, name, value)
    current[name] = value


def execute_parallel(ctx, tasks, refill=None):
    """工作线程只执行后端。两组并评按完成顺序收件，调度线程可利用空位派发返修。"""
    checked_groups = set()
    jobs = {}
    def reserve(batch):
        failures = []
        reserved = []
        if len(batch) == 2 and all(t['id'] in PAIRED_SEATS for t in batch):
            # Do not spend the last call on half a pair. Recovery of an already
            # charged job remains possible without a second reservation.
            budget = ctx.state['baseline']['configs']['project']['max_agent_calls']
            need = sum(t.get('charged_attempt') != t['attempt'] for t in batch)
            if need and (budget is None or ctx.state['counters']['agent_calls'] + need > budget):
                return [], [(t, None, 'Agent 调用预算不足以同时运行两位评审') for t in batch]
        for task in batch:
            try:
                _reserve(ctx, task, checked_groups=checked_groups)
                reserved.append(task)
            except (HarnessError, OSError, ValueError) as exc:
                failures.append((task,None,str(exc)))
        return reserved, failures

    def launch(pool, reserved):
        for task in reserved:
            state = copy.deepcopy(ctx.state)
            future = pool.submit(_backend(ctx), ctx.block, ctx.framework,
                                 state, state['tasks'][task['id']])
            jobs[future] = task, state, ctx.state['sessions'].copy()
    reserved, failures = reserve(tasks)
    with ThreadPoolExecutor(max_workers=len(tasks), thread_name_prefix='agent') as pool:
        launch(pool,reserved)
        yield from failures
        while jobs:
            future = next(as_completed(jobs)) if refill else next(iter(jobs))
            task,state,sessions = jobs.pop(future)
            worker = state['tasks'][task['id']]
            try:
                try:
                    packet, outbox = future.result()
                finally:
                    if 'model_audit' in worker:
                        task['model_audit'] = worker['model_audit']
                if worker['basis_hash'] != task.get('basis_hash'):
                    raise HarnessError('执行期间任务已失效')
                _merge_session(ctx.state['sessions'], sessions, state['sessions'], task)
                record = _collect(ctx, task, packet, outbox)
            except (HarnessError, OSError, ValueError) as exc:
                yield task, None, str(exc)
            else:
                yield task, record, None
            if refill and jobs:
                extra = refill({t['id'] for t,_,_ in jobs.values()})
                if extra:
                    reserved, failures = reserve(extra)
                    launch(pool,reserved)
                    yield from failures
