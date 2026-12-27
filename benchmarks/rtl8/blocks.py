"""Bridge to Block Harness. Preparation, execution and offline grading are separate."""
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from judge import BASE, sha

HARNESS = BASE.parents[1] / "framework" / "harness.py"


def read(path):
    if path.suffix == ".yaml":
        import yaml
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def invoke(action, block=None, *extra, harness=HARNESS):
    if not harness.is_file():
        raise ValueError("请用 --harness 指向目标工作树的 framework/harness.py")
    target = ["--block", str(block)] if block is not None else []
    return subprocess.run([sys.executable, "-B", str(harness), action, *target, *extra],
                          cwd=harness.parent.parent, text=True, capture_output=True)


def response(result, action):
    try:
        value = json.loads(result.stdout)
        if isinstance(value, dict):
            return value
    except ValueError:
        pass
    raise ValueError(f"Harness {action} 没有返回 JSON 对象，退出码 {result.returncode}")


def run_flows(harness):
    """Discover the selected worktree. Trial receipts can never deliver a Block."""
    result = invoke("workflows", harness=harness)
    if not result.returncode:
        flows = response(result, "workflows").get("run")
        if isinstance(flows, list) and flows and all(isinstance(f, str) and f for f in flows):
            return flows
    elif result.returncode == 2 and "workflows" in result.stderr:
        # Pre-catalog versions exposed the choices only via argparse help.
        help_text = invoke("init", None, "--help", harness=harness)
        choices = re.search(r"--flow \{([^}]+)\}", help_text.stdout)
        if not help_text.returncode and choices:
            return [f for f in choices[1].split(",") if f in ("collab", "classic")]
    raise ValueError("无法读取目标 Harness 的 workflows.run，已停止")


def require_flow(flow, flows):
    if flow not in flows:
        raise ValueError(f"{flow} 不是目标 Harness 的正式流程。可用 {', '.join(flows)}。专项策略请用 harness.py case")


def prepare(root, cases, flow, template=None, *, harness=HARNESS):
    require_flow(flow, run_flows(harness))
    if any((root / c.name).exists() for c in cases):
        raise ValueError("目标题目目录已存在，请换用新目录")
    # Deliberate opt-in only. Never import old inputs, tasks, workflow or approvals.
    if template:
        config = template / "config"
        sys.path.insert(0, str(harness.parent))
        try:
            from capabilities import artifacts, config_yaml
        finally:
            sys.path.pop(0)
        if Path(artifacts.__file__).resolve().parents[1] != harness.parent.resolve():
            raise ValueError("配置模块与所选 Harness 不一致，请在独立进程中准备不同版本")
        budget = artifacts.read_config(artifacts.safe_file(config, "project.yaml"))
        cli = config_yaml.config_path(config, "cli")
        sources = {"agents.yaml": config / "agents.yaml", "tools.yaml": config / "tools.yaml", "cli.yaml": cli}
        for path in sources.values():
            if not path.is_file():
                raise ValueError("缺模板配置 " + path.name)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    for case in cases:
        block = root / case.name
        init = invoke("init", block, "--name", case.TOP, "--flow", flow, harness=harness)
        if init.returncode or response(init, "init").get("workflow_id") != flow:
            raise ValueError(f"{case.name} 初始化失败或返回的流程不一致")
        shutil.copyfile(case.spec, block / "inputs/BlockSPEC.md")
        if template:
            target = block / "config"
            for name, path in sources.items():
                source = artifacts.safe_file(config, path.name)
                artifacts.write_config(target / name, artifacts.read_config(source))
            project = read(target / "project.yaml")
            for key in ("max_submission_bytes", "max_evidence_bytes", "max_storage_bytes", "max_agent_calls"):
                if key in budget:
                    project[key] = budget[key]
            artifacts.write_config(target / "project.yaml", project)
        print("已准备", block)


def completed(info, workflow):
    acceptance = info.get("acceptance") or {}
    return (info.get("workflow_id", info.get("flow")) == workflow and info.get("status") == "COMPLETE"
            and acceptance.get("workflow_status") == "COMPLETE" and acceptance.get("acceptance_status") == "PASS"
            and bool(info.get("run_id")) and info["run_id"] == acceptance.get("run_id")
            and bool(info.get("flow")) and info["flow"] == acceptance.get("flow"))


def run(root, cases, max_steps, *, harness=HARNESS):
    """Preflight the whole batch. Never resume, approve changes or retry an existing run."""
    flows = run_flows(harness)
    pending = []
    ok = True
    for case in cases:
        block = root / case.name
        workflow = read(block / "config/workflow.yaml")["flow"]
        require_flow(workflow, flows)
        if plain(block, block / "inputs/BlockSPEC.md") != case.spec.read_bytes():
            raise ValueError("题面不一致 " + case.name)
        project = read(block / "config/project.yaml")
        enabled = {k: v for k, v in project["inputs"].items() if v is not None}
        if enabled != {"spec": "inputs/BlockSPEC.md"} or project.get("input_images"):
            raise ValueError("请保持原题单一 SPEC 输入 " + case.name)
        state = projected_state(block)
        if state is not None:
            verify_baseline(state, case)
            print("已有运行，跳过", block, state.get("status"))
            ok &= completed(state, workflow)
            continue
        result = invoke("doctor", block, "--flow", workflow, harness=harness)
        check = response(result, "doctor")
        if (result.returncode or check.get("ready") is not True or check.get("workflow_id") != workflow
                or not check.get("flow")):
            raise ValueError(f"{block} 预检失败或流程不匹配，请在目标工作树运行 doctor 查看详情")
        pending.append((block, workflow, check["flow"]))
    for block, workflow, profile in pending:
        if projected_state(block) is not None:
            raise ValueError(f"{block} 在预检后已经启动，拒绝续跑")
        print("正在运行", block, flush=True)
        result = invoke("run", block, "--flow", workflow, "--max-steps", str(max_steps), harness=harness)
        info = response(result, "run") if result.stdout.strip() else {}
        print(block.name, info.get("status", "ERROR"), (info.get("acceptance") or {}).get("acceptance_status", "未交付"))
        ok &= result.returncode == 0 and info.get("flow") == profile and completed(info, workflow)
    return ok


def digest(value):
    return sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def projected_state(block):
    """Read the exported checkpoint only. A missing export never means an empty Block."""
    path = block / "state/state.json"
    pointer = block / "state/base/current.json"
    if not path.exists():
        if (path.is_symlink() or (block / ".harness/state.json").exists()
                or (pointer.parent.exists() and any(pointer.parent.iterdir()))):
            raise ValueError("已有运行但缺少状态导出，拒绝启动或评分 " + block.name)
        return None
    state = json.loads(plain(block, path))
    if not isinstance(state, dict) or not re.fullmatch(r"run-[A-Za-z0-9_.-]+", state.get("run_id", "")):
        raise ValueError("运行标识无效")
    if pointer.exists():
        binding = json.loads(plain(block, pointer))
        if (binding.get("run_id") != state["run_id"] or binding.get("epoch") != state["epoch"]
                or binding.get("baseline_ref") != digest(state["baseline"])):
            raise ValueError("Base 运行入口与状态导出不一致")
    elif pointer.parent.exists() and any(pointer.parent.iterdir()):
        raise ValueError("Base 运行入口缺失")
    return state


def verify_baseline(state, case):
    baseline = state["baseline"]
    basis = {k: v for k, v in baseline.items() if k not in ("hash", "framework_hash", "config_hash")}
    if (baseline["inputs"] != {"spec": sha(case.spec.read_bytes())} or baseline.get("input_images")
            or baseline.get("hash") != digest(basis) or baseline.get("flow") != state.get("flow")
            or baseline.get("workflow_id", baseline.get("flow")) != state.get("workflow_id", state.get("flow"))):
        raise ValueError("运行基线有变或并非原题单一 SPEC")


def tokens(block, state):
    # Jobs, task records and checkpoints may hold copies of the same attempt.
    run = state["run_id"]
    jobs = {p.stem: p for p in (block / "state/jobs/agent").glob(run + "-*.json")}
    saved = {}
    for key, task in state.get("tasks", {}).items():
        attempt = task.get("charged_attempt")
        audit = task.get("model_audit") or (task.get("record") or {}).get("model_audit")
        if audit and attempt and attempt == task.get("attempt"):
            saved[f"{run}-{key}-{attempt}"] = audit
    ids = jobs.keys() | saved.keys()
    if not ids or len(ids) != state.get("counters", {}).get("agent_calls"):
        return None
    total = 0
    for key in ids:
        try:
            audit = saved.get(key) or json.loads(plain(block, jobs[key])).get("model_audit") or {}
            if (audit.get("source") not in ("gateway_https_responses", "gateway_https_chat_completions")
                    or audit.get("error") or type(audit.get("requests")) is not int or audit["requests"] <= 0
                    or type(audit.get("completed")) is not int or audit["requests"] != audit["completed"]):
                return None
            for field in ("input_tokens", "output_tokens"):
                if type(audit.get(field)) is not int or audit[field] < 0:
                    return None
                total += audit[field]
        except (OSError, ValueError, AttributeError):
            return None
    return total


def metrics(block, state):
    events = state.get("events", [])
    info = dict(status=state.get("status"), flow=state.get("flow"), run_id=state.get("run_id"),
                workflow_id=state.get("workflow_id", state.get("flow")),
                framework_hash=state.get("baseline", {}).get("framework_hash"),
                calls=state.get("counters", {}).get("agent_calls"),
                human_resolutions=sum(e["event"] == "human_resolution" for e in events),
                builds=sum(e["event"] == "task_started:3.3" for e in events))
    if events and state.get("status") == "COMPLETE":
        start, end = (datetime.fromisoformat(e["at"].replace("Z", "+00:00"))
                      for e in (events[0], events[-1]))
        info["seconds"] = round((end-start).total_seconds(), 2)
    if state.get("flow") == "hierarchical":
        # Root counters exclude submodules.
        for key in ("calls", "builds", "human_resolutions"):
            info.pop(key)
    else:
        info["tokens"] = tokens(block, state)
    return info


def plain(root, path):
    if root not in path.parents or path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError("文件缺失、越界或含链接 " + str(path))
    return path.read_bytes()


def verify_manifest(path, report, state):
    manifest = json.loads(plain(path, path / "manifest.json"))
    for key in ("run_id", "flow", "approved_snapshot"):
        if not report.get(key) or manifest.get(key) != report[key]:
            raise ValueError("交付标识不一致 " + key)
    if report.get("workflow_status") != "COMPLETE" or report.get("acceptance_status") not in ("PASS", "FAIL"):
        raise ValueError("交付验收状态无效")
    expected = manifest["files"]
    identities = [report.get("workflow_id"), manifest.get("workflow_id")]
    if state:
        identities.append(state.get("workflow_id"))
    if "infinity" in identities or "infinity-route.json" in expected:
        if set(identities) != {"infinity"} or report["flow"] != "collab":
            raise ValueError("Infinity 交付标识不一致")
        route = plain(path, path / "infinity-route.json")
        if expected.get("infinity-route.json") != sha(route):
            raise ValueError("Infinity 执行路径哈希不一致")
        record = json.loads(route)
        if any(record.get(k) != report[k] for k in ("run_id", "approved_snapshot", "workflow_id")):
            raise ValueError("Infinity 执行路径与交付不一致")
    if state:
        frozen = state.get("approved_snapshot") or {}
        if (state["status"] != "COMPLETE" or state.get("acceptance") != report
                or report["run_id"] != state["run_id"] or report["flow"] != state["flow"]
                or frozen.get("hash") != report["approved_snapshot"] or frozen.get("run_id") != state["run_id"]
                or frozen.get("baseline_hash") != state["baseline"]["hash"]
                or frozen["hash"] != digest({k: v for k, v in frozen.items() if k != "hash"})):
            raise ValueError("状态与交付验收记录不一致")
        artifacts = frozen["artifacts"]
        pinned = {k: v["sha256"] for k, v in artifacts.items() if k.startswith("engineering/")}
        pinned["documents/acceptance.json"] = artifacts["contracts/acceptance.json"]["sha256"]
        expected_inputs = {k: v for k, v in expected.items()
                           if k.startswith("engineering/") or k == "documents/acceptance.json"}
        if pinned != expected_inputs:
            raise ValueError("交付清单与批准快照不一致")
    # Check both missing and additional sources, including wildcard compilation.
    engineering = {str(f.relative_to(path)) for f in (path / "engineering").rglob("*")
                   if f.is_file() or f.is_symlink()}
    if engineering != {name for name in expected if name.startswith("engineering/")}:
        raise ValueError("交付工程文件与清单不一致")
    for name in ("acceptance.json", "documents/acceptance.json", *engineering):
        if expected.get(name) != sha(plain(path, path / name)):
            raise ValueError("交付哈希不一致 " + name)


def candidate(case, block, info):
    """Return one unambiguous frozen project or a directory of plain RTL."""
    state = projected_state(block)
    if state:
        verify_baseline(state, case)
        info.update(metrics(block, state))
        info["spec_verified"] = True
    if (block / "delivery").is_dir() or state:
        dirs = list((block / "delivery").glob("run-*"))
        if not dirs:
            raise FileNotFoundError("尚无冻结交付")
        if len(dirs) != 1:
            raise ValueError("多份交付，请单独选择一份")
        project = dirs[0]
        if state and project.name != state["run_id"]:
            raise ValueError("交付与当前运行不一致")
    else:
        project = block
    if any((p / "DEMO_ONLY.txt").exists() for p in (block, project)):
        raise ValueError("框架合成演示不能作为真实交付")
    full = (project / "engineering").is_dir()
    if not full and (project != block or (project / "acceptance.json").exists() or (project / "state").exists()):
        raise ValueError("交付缺少冻结工程")
    design = project / "engineering/design" if full else project
    if not design.is_dir():
        raise FileNotFoundError("缺少设计目录")
    if full:
        report = json.loads(plain(project, project / "acceptance.json"))
        verify_manifest(project, report, state)
        if project != block and project.name != report["run_id"]:
            raise ValueError("交付目录与运行标识不一致")
    # Preserve explicit compile order from the adapter manifest when available.
    config = project / "engineering/verification/vcs.json"
    files = sorted(f for f in design.rglob("*") if f.suffix in (".sv", ".v"))
    if full and config.is_file():
        entries = [name for name in read(config)["sources"] if name.startswith("design/")]
        if len(entries) != len(set(entries)) or ("design/*.sv" in entries and len(entries) != 1):
            raise ValueError("重复或混合的设计源清单")
        if entries != ["design/*.sv"]:
            files = [project / "engineering" / name for name in entries]
        elif any(f.suffix != ".sv" or f.parent != design for f in files):
            raise ValueError("design/*.sv 只支持单层 .sv 文件")
    if not files:
        raise FileNotFoundError("无可评分的 RTL")
    hashes = {}
    for path in files:
        if path.suffix not in (".v", ".sv") or path.name.startswith("-"):
            raise ValueError("非 HDL 源文件")
        data = plain(design, path)
        # A format guard, not a substitute for an isolated EDA environment.
        if re.search(rb'\$(?:system|fopen|fwrite|fdisplay|readmem\w*|writemem\w*|dump\w*|finish|stop)\b|'
                     rb'\x60include\b|"DPI|R8_(?:BAD|DONE|RESULT)', data):
            raise ValueError("设计含不支持的仿真操作或外部依赖 " + path.name)
        hashes[str(path.relative_to(design))] = sha(data)
    info["sources"] = hashes
    if full:
        info.update(run_id=report["run_id"], flow=report["flow"], approved_snapshot=report["approved_snapshot"],
                    coverage=report.get("coverage_results", []))
        if report.get("workflow_id") == "infinity":
            info["workflow_id"] = "infinity"
        # A package detached from its checkpoint can be simulated but cannot prove the original SPEC.
        info["acceptance" if state else "reported_acceptance"] = report["acceptance_status"]
    return files, project if full else None
