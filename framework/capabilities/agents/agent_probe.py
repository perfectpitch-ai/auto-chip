"""Agent 隔离自测。仅使用部署配置、一次性标记与私有作业记录。"""
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid

from capabilities.artifacts import RTL_GUIDE, HarnessError, NeedsHuman, digest, now, read_json, safe_file, write_json


def fingerprint(config, framework):
    """环境、运行器、角色指令或模型路由变化后旧证明不再有效。"""
    root = Path(framework)
    files = ["AGENTS.md", RTL_GUIDE, "roles/plan_judge.md", "roles/plan_auditor.md",
             "roles/collab_design.md", "roles/collab_verification.md", "roles/collab_debug.md",
             "roles/collab_criteria.md", "roles/collab_mutants.md", "schemas/criteria.schema.json",
             "schemas/mutants.schema.json", "schemas/scenario-map.schema.json",
             "roles/collab_plan_review.md", "roles/collab_exit_review.md", "schemas/collab-review.schema.json",
             "roles/collab_audit.md", "schemas/spec-audit.schema.json", "tools/collab.py",
             "roles/module_planner.md", "schemas/module-plan.schema.json",
             "schemas/integration-tests.schema.json", "schemas/integration-routing.schema.json",
             *config.get("role_files", {}).values()]
    # 阶段定义和动态角色提示也会改变任务材料范围。
    files += ["plugins/runtime_worker.py", "plugins/bundle.py", "contracts/contract.schema.json"]
    files += ["plugins/catalog.py", "capabilities/methods.yaml"]
    files += [str(p.relative_to(root)) for base in ("core", "engine", "capabilities", "contracts", "sdk")
              for p in (root / base).rglob("*.py")]
    files += [str(p.relative_to(root)) for p in (root / "workflows").glob("*.yaml")]
    runtime = config.get("runtime")
    binary = "/usr/bin/singularity" if runtime == "singularity" else shutil.which(runtime or "docker")
    executable = None
    if binary and os.path.isfile(binary):
        info = os.stat(binary)
        executable = [str(Path(binary).resolve()), info.st_size, info.st_mtime_ns]
    return digest({
        "host": list(os.uname()), "uid": os.getuid(), "gid": os.getgid(), "runtime": executable,
        "context": {k: os.getenv(k) for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "CONTAINER_HOST")},
        "agents": config,
        "files": {name: digest(safe_file(root, name).read_bytes()) for name in files},
    })


# 输入与工作区使用和 Agent 相同的四个挂载。两次启动间不得保留上个角色的文件或环境。
_PROGRAM = r"""
import errno, json, os, pathlib, sys
spec = json.loads(sys.argv[1])
marker = spec["marker"]
def require(value, check):
    if not value:
        raise SystemExit("ISOLATION_FAILED " + check)
def denied(path, check):
    try:
        with open(path, "rb") as stream:
            stream.read(1)
    except OSError as exc:
        require(exc.errno in (errno.EACCES, errno.ENOENT, errno.ENOTDIR, errno.EPERM), check)
    else:
        require(False, check)
require(os.environ.get("CODEX_HOME") == "/codex", "session_mount")
require(spec["variable"] not in os.environ, "host_environment")
require("HARNESS_SESSION_KEY" not in os.environ, "credential")
for check, target in spec["forbidden"].items():
    denied(target, check)
for target in ("/var/run/docker.sock", "/run/podman/podman.sock"):
    require(not os.path.exists(target), "runtime_socket")
source = pathlib.Path("/input") / marker
require(source.read_text() == spec["role"], "own_input")
try:
    source.write_text("changed")
except OSError as exc:
    require(exc.errno in (errno.EACCES, errno.EROFS, errno.EPERM), "readonly")
else:
    require(False, "readonly")
for folder in ("/work", "/outbox", "/codex", "/tmp"):
    target = pathlib.Path(folder) / marker
    require(not target.exists(), "prior_role_" + folder[1:])
    target.write_text(spec["role"])
    require(target.read_text() == spec["role"], "own_" + folder[1:])
print("BOUNDARY_PROBE_PASS", marker, spec["role"])
"""

_ROLES = ("design", "verification")
_MOUNTS = ("input", "work", "outbox", "codex")
_CHECKS = ("own_input", "readonly", "host_directory", "other_role", "session",
           "log", "host_tmp", "prior_role_files", "host_environment", "credential", "runtime_socket")


def _evidence(directory, marker, role):
    """校验作业、实际容器输出及宿主挂载正向标记，避免只采信一个布尔值。"""
    path = safe_file(directory, role + "/probe.json")
    stdout = safe_file(directory, role + "/probe.stdout")
    record = read_json(path)
    expected = "BOUNDARY_PROBE_PASS " + marker + " " + role
    if (record.get("state") != "EXITED" or record.get("exit_code") != 0
            or expected not in stdout.read_text(errors="replace").splitlines()):
        raise NeedsHuman("隔离探针失败，请检查 " + str(path))
    for mount in _MOUNTS:
        if safe_file(directory, role + "/" + mount + "/" + marker).read_text() != role:
            raise NeedsHuman("隔离探针挂载不匹配")
    return {"job": digest(path.read_bytes()), "stdout": digest(stdout.read_bytes())}


def probe(config, directory, framework, execute):
    directory = Path(directory)
    attempt = uuid.uuid4().hex
    site = directory / attempt
    marker = "harness-probe-" + attempt
    variable = "HARNESS_PROBE_" + attempt.upper()
    proof = dict(attempt=attempt, status="RUNNING", started_at=now(), jobs={},
                 workspace=digest(str(directory.resolve())))
    latest = directory / "latest.json"
    write_json(latest, proof)  # 即使复测失败或中断也不能继续使用上次 PASS。
    try:
        proof["fingerprint"] = fingerprint(config, framework)
        for role in _ROLES:
            for mount in _MOUNTS:
                (site / role / mount).mkdir(mode=0o700, parents=True)
            (site / role / "input" / marker).write_text(role)
        with tempfile.TemporaryDirectory(prefix="harness-probe-") as tmp:
            forbidden = {"host_directory": site / "host", "log": site / "other.stderr",
                         "host_tmp": Path(tmp) / marker}
            for bait in forbidden.values():
                bait.write_text(marker)
            os.environ[variable] = marker
            for role, other in zip(_ROLES, reversed(_ROLES)):
                base = site / role
                baits = dict(forbidden, other_role=site / other / "input" / marker,
                             session=site / other / "old-session")
                baits["session"].write_text(marker)
                if role == _ROLES[-1]:
                    baits["previous_session"] = site / other / "codex" / marker
                    baits["previous_log"] = site / other / "probe.stdout"
                spec = dict(role=role, variable=variable, marker=marker,
                            forbidden={k: str(p.resolve()) for k, p in baits.items()})
                execute(config, base / "probe.json",
                        [(base / m, "/" + m, m == "input") for m in _MOUNTS],
                        ["python3", "-I", "-c", _PROGRAM, json.dumps(spec)], 60,
                        {"CODEX_HOME": "/codex"}, isolation_probe=True)
                proof["jobs"][role] = _evidence(site, marker, role)
        if proof["fingerprint"] != fingerprint(config, framework):
            raise NeedsHuman("探针执行期间环境或角色配置变化")
        proof.update(status="PASS", state="EXITED", exit_code=0, checks=list(_CHECKS))
    except Exception:
        proof["status"] = "FAILED"
        raise
    finally:
        os.environ.pop(variable, None)
        proof["finished_at"] = now()
        write_json(site / "receipt.json", proof)
        write_json(latest, proof)
    return proof


def require_probe(block, framework, config):
    try:
        directory = safe_file(block, "state/probes/agent", must_exist=False)
        proof = read_json(safe_file(directory, "latest.json"))
        attempt = proof.get("attempt")
        if (proof.get("status") == "PASS" and proof.get("state") == "EXITED" and proof.get("exit_code") == 0
                and re.fullmatch("[0-9a-f]{32}", attempt)
                and proof.get("workspace") == digest(str(directory.resolve()))
                and proof.get("checks") == list(_CHECKS)
                and proof.get("fingerprint") == fingerprint(config, framework)
                and proof == read_json(safe_file(directory, attempt + "/receipt.json"))
                and proof.get("jobs") == {role: _evidence(directory / attempt, "harness-probe-" + attempt, role)
                                         for role in _ROLES}):
            return digest(proof)
    except (OSError, HarnessError, TypeError, ValueError, AttributeError):
        pass
    raise NeedsHuman("缺少与当前环境、角色和模型匹配的隔离实测记录，请运行 isolation-probe --target agent")
