"""Fastone 的无外网 Singularity 作业。EDA 经 Slurm，Agent 仅访问私有模型代理。"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import pwd
import signal
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from capabilities.artifacts import NeedsHuman, atomic_write, digest, now, read_json, write_json
from capabilities.fastone_bridge import relay

SINGULARITY = "/usr/bin/singularity"
PYTHON = "/usr/local/python3.12.3/bin/python3"
CODEX = "/usr/local/bin/codex"
VCS = "/fastone/softwares/synopsys/vcs/S-2021.09-SP2"
VERDI = "/fastone/softwares/synopsys/verdi/T-2022.06"
EDA_BINDS = ["/usr/bin", "/usr/lib64", "/usr/lib", "/usr/libexec", "/usr/include",
             "/usr/share", "/usr/local/python3.12.3", "/usr/local/openssl11",
             "/etc/ld.so.cache", "/etc/alternatives", "/etc/redhat-release", VCS, VERDI]
BRIDGE = Path(__file__).resolve().with_name("fastone_bridge.py")
PATCH = "/usr/local/bin/apply_patch"
PORT = 16881
TERMINAL = ("EXITED", "TIMEOUT")


def _verify(path, sha):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for buf in iter(lambda: stream.read(2**20), b""):
            h.update(buf)
    if h.hexdigest() != sha:
        raise NeedsHuman("Fastone 二进制或镜像摘要变化，拒绝启动 " + str(path))


def preflight(cfg, kind):
    errors = []
    if not os.getuid():
        errors.append("Fastone 作业要求普通用户")
    for exe in [SINGULARITY, PYTHON] + ([CODEX] if kind == "agent" else ["/usr/bin/srun", "/usr/bin/tcsh"]):
        if not os.access(exe, os.X_OK):
            errors.append("未安装 Fastone 所需程序 " + exe)
    image = cfg.get("image") or ""
    if not re.fullmatch(r"/[a-zA-Z0-9_./-]+\.sif@sha256:[0-9a-f]{64}", image) or not Path(image.split("@")[0]).is_file():
        errors.append("Fastone 需要可读 SIF 绝对路径及 SHA-256 摘要")
    if not re.fullmatch(r"[1-9][0-9]*[gG]", cfg.get("memory", "")) or not re.fullmatch(r"[1-9][0-9]*", cfg.get("cpus", "")):
        errors.append("Fastone 要求整数 CPU 和整数 GiB 内存")
    if not isinstance(cfg.get("pids_limit"), int) or cfg["pids_limit"] < 1:
        errors.append("进程数上限必须为正整数")
    expected = "fastone-model" if kind == "agent" else "fastone-license"
    if cfg.get("network") != expected:
        errors.append("Fastone 要求仅使用指定的本地代理 " + expected)
    if kind == "agent":
        if not re.fullmatch(r"[0-9a-f]{64}", cfg.get("codex_sha256", "")):
            errors.append("请指定已核验的 Codex CLI 摘要")
        if cfg.get("auth_mode") != "config":
            errors.append("Fastone 需要私有 cli.yaml 中的网关、密钥和模型")
    else:
        if cfg.get("environment"):
            errors.append("Fastone 只允许受控的 EDA 环境，许可证从站点加载")
        if not 1024 <= cfg.get("license_vendor_port", 0) <= 65535:
            errors.append("需要 Fastone 许可服务的 vendor 端口")
    return errors


def _base_env():
    return dict(HOME=str(Path.home()), USER=pwd.getpwuid(os.getuid()).pw_name,
                GODEBUG="asyncpreemptoff=1", LANG="C", PATH="/usr/local/bin:/usr/bin:/bin")


def _license():
    import ipaddress
    command = "source /fastone/softwares/cshinit >& /dev/null\nprintenv SNPSLMD_LICENSE_FILE"
    r = subprocess.run(["/usr/bin/tcsh", "-f", "-c", command], capture_output=True,
                       env=_base_env(), cwd="/", timeout=12, text=True, check=True)
    port, host = r.stdout.strip().split("@")
    if not port.isdigit() or not 1024 <= int(port) <= 65535:
        raise NeedsHuman("站点许可证服务设置无效")
    return str(ipaddress.IPv4Address(host)), int(port)


def _bind(src, dst, ro):
    src = Path(src)
    if src.is_symlink() or not src.exists() or any(x in str(src.resolve()) + dst for x in (":", ",", "\n")):
        raise NeedsHuman("挂载源无效")
    return ["--bind", str(src.resolve()) + ":" + dst + (":ro" if ro else ":rw")]


def _agent_command(cfg, command, socket_dir, key, stack, timeout, *, audit=None):
    from capabilities.agents import model_proxy
    if not key or not cfg.get("model"):
        raise NeedsHuman("Fastone 需要已配置的模型网关")
    args = list(command)
    indices = [i for i, v in enumerate(args) if v.startswith("model_providers.harness.base_url=")]
    if len(indices) != 1 or args[:2] != ["codex", "exec"]:
        raise NeedsHuman("拒绝不受支持的 CLI 入口")
    if args.count("--model") != 1 or args[args.index("--model")+1:args.index("--model")+2] != [cfg["model"]]:
        raise NeedsHuman("Codex 请求模型与代理允许的模型不一致")
    stack.enter_context(model_proxy.serve(socket_dir / f"{PORT}.sock", cfg["api_base_url"],
                                         key, cfg["model"], timeout, audit=audit))
    args[indices[0]] = f'model_providers.harness.base_url="http://127.0.0.1:{PORT}/v1"'
    # 站点 0.154 版本早于以下功能，未知功能名会使 CLI 直接退出。
    absent = {"agent_message_board", "agent_message_board_mcp", "guardian_conversation_history_tools"}
    for name in absent:
        if name in args and args[args.index(name)-1] == "--disable":
            pos = args.index(name)
            del args[pos-1:pos+1]
    return args


def _run(request, key, tmpdir, stack, *, audit=None):
    cfg, kind = request["config"], request["kind"]
    timeout = request["timeout"]
    image, sha = cfg["image"].rsplit("@sha256:", 1)
    _verify(image, sha)
    sockets = tmpdir / "sockets"
    sockets.mkdir(mode=0o700)
    scratch = tmpdir / "scratch"
    scratch.mkdir(mode=0o700)
    args = [SINGULARITY, "exec", "--containall", "--no-init", "--no-home", "--cleanenv", "--no-privs",
            "--net", "--network", "none", "--pwd", "/work", "--workdir", str(scratch)]
    mounts = request["mounts"]
    spec = dict(ports=[], env={}, cpus=int(cfg["cpus"]), memory=int(cfg["memory"][:-1])*1024**3,
                pids=cfg["pids_limit"], readonly=[dst for src,dst,ro in mounts if ro])
    for src, dst, ro in mounts:
        args += _bind(src, dst, ro)
    args += _bind(BRIDGE, "/harness-bridge.py", True)
    args += _bind(sockets, "/run/harness", True)
    command = request["command"]
    if kind == "eda":
        if not os.environ.get("SLURM_JOB_ID"):
            raise NeedsHuman("拒绝在 Slurm 作业外运行 EDA")
        for path in EDA_BINDS:
            args += _bind(Path(path).resolve(), path, True)
        for path in ["/bin", "/lib64", "/lib"]:
            args += _bind("/usr" + path, path, True)
        python = PYTHON
        spec["env"].update(PATH=f"/usr/local/python3.12.3/bin:{VCS}/bin:{VERDI}/bin:/usr/bin:/bin",
                           VCS_HOME=VCS, VERDI_HOME=VERDI, NOVAS_HOME=VERDI, LANG="C", LC_ALL="C")
        if not request["probe"]:
            host, manager = _license()
            spec["ports"] = sorted({manager, cfg["license_vendor_port"]})
            for port in spec["ports"]:
                stack.enter_context(relay(str(sockets / f"{port}.sock"), (host, port)))
            spec["env"]["SNPSLMD_LICENSE_FILE"] = f"{manager}@127.0.0.1"
    else:
        _verify(CODEX, cfg["codex_sha256"])
        python = "/usr/local/bin/python3"
        args += _bind(CODEX, CODEX, True)
        # Codex 按 argv[0] 提供 apply_patch。登录 Shell 不保留临时 PATH。
        args += _bind(CODEX, PATCH, True)
        spec["readonly"].append(PATCH)
        if not request["probe"]:
            command = _agent_command(cfg, command, sockets, key, stack, timeout, audit=audit)
            spec["ports"] = [PORT]
            spec["external_sandbox"] = cfg.get("agent_isolation") == "singularity"
            if spec["external_sandbox"]:
                required = {"/input":True, "/work":False, "/outbox":False, "/codex":False}
                if len(mounts) != len(required) or {dst: ro for _, dst, ro in mounts} != required:
                    raise NeedsHuman("Agent 挂载范围错误")
                spec["readonly"].extend(["/harness-bridge.py", "/run/harness", CODEX])
            spec["env"].update(CODEX_HOME="/codex", HARNESS_SESSION_KEY="local-only",
                               LANG="C.UTF-8", RAYON_NUM_THREADS=str(spec["cpus"]))
        elif any(dst == "/codex" for _, dst, _ in mounts):
            spec["env"]["CODEX_HOME"] = "/codex"
    args += [image, python, "-I", "-B", "/harness-bridge.py", json.dumps(spec)] + command
    with subprocess.Popen(args, cwd="/", stdin=subprocess.DEVNULL, env=_base_env(), start_new_session=True) as proc:
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(timeout=10)
            raise


def _worker(path):
    record = read_json(path)
    request = record["request"]
    if record.get("state") != "CREATING" or digest(request) != record["signature"]:
        raise NeedsHuman("Fastone 作业内容已变化")
    record.update(state="RUNNING", pid=os.getpid(), started_at=now(), slurm_id=os.getenv("SLURM_JOB_ID"))
    write_json(path, record)
    key = None
    if request["kind"] == "agent" and not request["probe"]:
        from capabilities.agents import agent_auth, model_proxy
        key = sys.stdin.buffer.readline(8194).strip().decode("ascii")
        cfg = request["config"]
        record["model_audit"] = model_proxy.new_audit(
            cfg["model"], prefix=agent_auth.response_prefix(cfg),
            wire_api=cfg.get("reviewer_wire_api", "responses"))
    try:
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="hfast-") as t, contextlib.ExitStack() as stack:
            rc = _run(request, key, Path(t), stack, audit=record.get("model_audit"))
        record.update(state="EXITED", exit_code=rc)
    except subprocess.TimeoutExpired:
        record.update(state="TIMEOUT", exit_code=124)
    except Exception as exc:
        print("Fastone worker error:", type(exc).__name__, file=sys.stderr)
        if isinstance(exc, NeedsHuman):
            print(str(exc), file=sys.stderr)
        record.update(state="EXITED", exit_code=125)
    record.update(finished_at=now())
    write_json(path, record)
    return record["exit_code"]


def execute(kind, cfg, path, mounts, command, timeout, key=None, *, isolation_probe=False):
    """将调度记录与唯一外部作业绑定。进程重启后复用已结束的结果，未知状态不重发。"""
    if "api_key" in cfg or (kind != "agent" and key is not None):
        raise NeedsHuman("拒绝在调度配置或 EDA 中传递密钥")
    errors = preflight(cfg, kind)
    if errors:
        raise NeedsHuman("；".join(errors))
    path = Path(path).resolve()
    probe = isolation_probe or not any(dst in ("/job", "/codex") for _,dst,_ in mounts)
    if isolation_probe and (key is not None or kind != "agent" or command[:3] != ["python3", "-I", "-c"]):
        raise NeedsHuman("隔离探针禁止使用凭据或调用 Codex")
    request = dict(kind=kind, config=cfg, command=command, timeout=timeout, probe=probe,
                   mounts=[[str(Path(src).absolute()), dst, ro] for src,dst,ro in mounts])
    signature = digest(request)
    if not path.exists():
        name = "chip-" + kind + "-" + digest(str(path))[:12]
        record = dict(name=name, runtime="singularity", signature=signature, request=request,
                      created_at=now(), state="CREATING")
        write_json(path, record)
        launch = [PYTHON, "-I", "-B", str(Path(__file__).resolve()), str(path)]
        if kind == "eda":
            launch = ["/usr/bin/srun", "-p", "compute", "-J", name, "-N1", "-n1", "-c", cfg["cpus"],
                      "--mem="+cfg["memory"].upper(), "--time="+str((timeout+119)//60),
                      "--immediate=300", "--kill-on-bad-exit=1", "--export=NONE", "--input=none"] + launch
        env = _base_env()
        env["SSL_CERT_FILE"] = "/etc/pki/tls/certs/ca-bundle.crt"
        for suffix in (".stdout", ".stderr"):
            atomic_write(path.with_suffix(suffix), b"")
        with path.with_suffix(".stdout").open("wb") as stdout, path.with_suffix(".stderr").open("wb") as stderr:
            result = subprocess.run(launch, input=key.encode("ascii")+b"\n" if key else b"",
                                    env=env, cwd="/", stdout=stdout, stderr=stderr)
        if result.returncode and read_json(path)["state"] == "CREATING":
            raise NeedsHuman("Fastone 启动作业失败，请核对私有日志及 Slurm 队列")
    record = read_json(path)
    if record.get("signature") != signature:
        raise NeedsHuman("外部作业配置已变化，拒绝重复执行")
    if record.get("state") not in TERMINAL:
        raise NeedsHuman("作业状态未确认，请稍后接续或检查 "+record["name"])
    if record["state"] == "TIMEOUT":
        raise NeedsHuman("Fastone 作业超过时限，已停止")
    return {k: v for k, v in record.items() if k != "request"}


if __name__ == "__main__":
    sys.exit(_worker(Path(sys.argv[1])))
