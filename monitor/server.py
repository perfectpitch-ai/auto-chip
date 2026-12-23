#!/usr/bin/env python3
"""只读查看一个 Block 的当前检查点及已发布文本产物。Python 3.9+。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import socketserver
import stat
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

if __package__:
    from . import interactions, loops, metrics, verification
else:
    import interactions, loops, metrics, verification

ROOT = Path(__file__).resolve().parent
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/interactions.js": ("interactions.js", "text/javascript"),
          "/metrics.js": ("metrics.js", "text/javascript"),
          "/mark.svg": ("mark.svg", "image/svg+xml"),
          "/style.css": ("style.css", "text/css")}
PREVIEW_LIMIT = 256 * 1024
STEPS = {
    "1": "统一输入检查",
    "2.1": "详细设计方案", "2.2": "验证方案", "2.3": "功能与接口对齐",
    "2.3.judge": "独立判断", "2.4": "设计方案评审", "2.5": "验证方案评审",
    "2.6": "全量一致性检查",
    "3.1": "设计实现", "3.2": "验证实现", "3.3": "构建与自检",
    "3.4": "验证与回归", "3.5": "结果评审", "4": "验收交付",
}
# 接口协商会更新两份方案及验收矩阵。按用途展示，保留实际写入者。
OWNERS = {"docs/详细设计方案.md": "2.1", "docs/验证方案.md": "2.2",
          "contracts/acceptance.json": "2.2", "docs/接口对接问题清单.md": "2.3"}
CONTRACTS = {"contracts/observation.json", "contracts/observation-request.json",
             "contracts/confirmation.json", "contracts/alignment.json",
             "contracts/acceptance.json", "contracts/approved-scope.json"}
CODE = {".sv", ".svh", ".v", ".vh", ".vhd", ".vhdl", ".py", ".cpp", ".h", ".c", ".f"}


def open_file(block, relative):
    """逐级打开，目录与文件均不跟随软链接。只接受单链接普通文件。"""
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("非法文件路径")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    directory = os.open(block, flags | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], flags, dir_fd=directory)
    finally:
        os.close(directory)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        os.close(fd)
        raise ValueError("不是单链接普通文件")
    return os.fdopen(fd, "rb")


def members(step):
    if step == "2.3":
        return ["2.3.request", "2.3.offer", "2.3.confirm"]
    if step in ("2.4", "2.5", "3.5"):
        return [step + ".r" + str(i) for i in range(1, 4)] + [step]
    return [step]


TASK_STEP = {key: step for step in STEPS for key in members(step)}


def cli_activity(stream):
    """只使用当前作业 JSONL 尾部完整事件的类型，不向页面转发日志或模型内容。"""
    start = max(0, os.fstat(stream.fileno()).st_size - 65536)
    stream.seek(start)
    lines = stream.read(65536).split(b"\n")
    # 第一行和末行可能正在被截断或追加。
    for line in reversed(lines[int(start > 0):-1]):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "item.started" and isinstance(event.get("item"), dict):
            return {"reasoning": "thinking", "command_execution": "tool",
                    "file_change": "writing", "agent_message": "output"}.get(
                        event["item"].get("type"), "processing")
        if kind == "turn.completed":
            return "collecting"
        if kind == "turn.failed":
            return "error"
        if kind in ("item.completed", "turn.started", "thread.started"):
            break
    return "processing"


def task_activity(block, state, key):
    task = state["tasks"][key]
    if task["kind"] not in ("agent", "review"):
        return {"3.3": "checking", "3.4": "testing", "4": "packing"}.get(key, "deciding")
    job = f'state/jobs/agent/{state["run_id"]}-{key}-{int(task["attempt"])}'
    try:
        with open_file(block, job + ".json") as stream:
            record = json.loads(stream.read(128 * 1024))
        status = record.get("state")
        if status == "EXITED":
            return "collecting" if record.get("exit_code") == 0 else "error"
        if status in ("TIMEOUT", "STOP_UNCONFIRMED"):
            return "error"
        # Docker 在整个作业期都可能保留 CREATING，且退出后才写日志。
        if record.get("runtime") == "singularity":
            if status == "CREATING":
                return "dispatched"
            if status == "RUNNING":
                with open_file(block, job + ".stdout") as stream:
                    return cli_activity(stream)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass  # 单个作业没有实时信号时，仍显示调度器的检查点。
    return "processing"


def node_info(step, tasks, workflow):
    keys = members(step)
    group = [tasks.get(key, {}) for key in keys]
    states = [task.get("status", "PENDING") for task in group]
    active = [key for key, status in zip(keys, states) if status == "RUNNING"]
    # READY/PAUSED 可能仍保存有未收件的 RUNNING 作业。
    if "WAITING" in states:
        status = "WAITING"
    elif active:
        status = "RUNNING" if workflow in ("RUNNING", "NEEDS_HUMAN") else (
            "PAUSED" if workflow == "PAUSED" else "READY")
    elif "AWAITING_PEER" in states:
        status = "AWAITING_PEER"
    elif (step in ("2.4", "2.5") and states == ["SKIPPED"] * 3 + ["DONE"]
          and all(t.get("outcome") == "REUSED" for t in group)):
        status = "REUSED"
    elif "SKIPPED" in states:
        status = "SKIPPED"
    elif all(s == "DONE" for s in states):
        status = next((t["outcome"] for t in group
                       if t.get("outcome") in ("BLOCKED", "FAIL", "INFRA_ERROR")), "DONE")
    elif "DONE" in states:
        status = "PARTIAL"
    elif any(t and all(tasks.get(d, {}).get("status") in ("DONE", "SKIPPED")
                       for d in t["deps"]) for t in group):
        status = "READY"
    else:
        status = "PENDING"
    title = "接口对接" if step == "2.3" and tasks and "2.3.judge" not in tasks else STEPS[step]
    return dict(id=step, title=title, status=status, active=active,
                attempt=group[-1].get("attempt", 1), finished=states.count("DONE"),
                total=len(keys))


def public_path(name):
    """仅发布 Harness 约定的文档、接口和工程文本，不遍历运行目录。"""
    if re.fullmatch(r"docs/[^/.][^/]*\.md", name):
        return "documents/" + name[5:]
    if name in CONTRACTS:
        return ("documents/" if name == "contracts/acceptance.json" else "interface/") + name[10:]
    if re.fullmatch(r"engineering/(design|verification)/[^/]+(?:/[^/]+)*", name):
        if any(p.startswith(".") for p in name.split("/")):
            return None
        if Path(name).suffix.lower() in CODE or name == "engineering/verification/vcs.json":
            return name
    return None


def files_for(state):
    run = state["run_id"]
    tasks = state["tasks"]
    files = []

    def add(path, node, producer, sha="", delivery=False):
        name = Path(path).name
        kind = ("code" if Path(name).suffix.lower() in CODE else
                "report" if "报告" in name or "记录" in name else "document")
        key = hashlib.sha256(f"{run}/{path}/{sha}".encode()).hexdigest()
        files.append(dict(id=key, name=name, path=path, node=node, kind=kind,
                          producer=producer, delivery=delivery, sha=sha))

    for name, entry in state["artifacts"].items():
        path = public_path(name)
        if not path:
            continue
        source = entry["task_id"]
        if name == "docs/人工介入说明.md":
            if not state.get("wait"):
                continue
            source = state["wait"]["task_id"]
        elif source != "system" and entry["attempt"] != tasks[source]["attempt"]:
            # 单侧返修保留对侧最终稿。只有作者当前输出清单仍引用它才可展示。
            owner = tasks.get(OWNERS.get(name), {})
            if owner.get("status") != "DONE" or owner.get("output_map", {}).get(name) != entry:
                continue
        node = OWNERS.get(name, TASK_STEP.get(source))
        if node:
            add(path, node, source, entry["sha256"])
    if state["status"] == "COMPLETE":
        for name in ("acceptance.json", "manifest.json"):
            add(f"delivery/{run}/{name}", "4", "4", delivery=True)
    return files


def acceptance_matrix(state, read):
    # 2.3 对接可能更新矩阵，只使用当前检查点指向的版本。
    entry = state["artifacts"].get("contracts/acceptance.json")
    if not entry:
        return {}
    try:
        raw = read(f'runs/{state["run_id"]}/documents/acceptance.json', 16 * 1024 * 1024)
        if hashlib.sha256(raw).hexdigest() == entry["sha256"]:
            spec = json.loads(raw)
            if isinstance(spec, dict):
                return spec
    except (OSError, ValueError, RecursionError):
        pass
    return {}


def progress(node, state, spec, results):
    """每个步骤只用本轮能观测到的工作量，未开始的卡片显示计划或前置条件。"""
    step, status = node["id"], node["status"]
    tasks = state["tasks"]
    task = tasks.get(step, {})
    checks = len(spec.get("required_checks", []))
    ready = status in ("PENDING", "READY")
    detail = ""
    wait = state.get("wait") or {}
    pending_revision = any(tasks.get(k, {}).get("status") == "AWAITING_PEER" for k in ("2.4", "2.5"))
    if (status == "WAITING" and wait.get("category") == "spec" and
            (wait.get("task_id") in members(step) or task.get("error", "").lstrip().startswith("SPEC"))):
        text = "SPEC 待用户决策"
        detail = "涉及规格歧义或新增功能，确认是否变更输入后再恢复。"
    elif status == "WAITING" and step in ("2.1", "2.2", "2.3", "2.3.judge", "2.6"):
        text = "等待人工处理"
    elif pending_revision and step in ("2.3", "2.3.judge"):
        text = "上轮已对齐 · 待重新对齐" if step == "2.3" else "上轮结论 · 待重新判断"
        detail = "当前评审使用上轮材料。收齐评审意见和本轮方案后再次对齐。"
    elif status == "REUSED":
        text = "已复用上轮批准"
        detail = "本侧方案和共享约定未变，原评审票已核对。本轮没有再次派发评审。"
    elif status == "SKIPPED":
        text = "本轮未执行"
    elif step in results:
        return results[step]
    elif step == "1":
        count = len(state.get("baseline", {}).get("inputs", {}))
        text = f'{"已核对" if status == "DONE" else "已载入"} {count} 份输入' if count else "待载入原始输入"
    elif step in ("2.1", "2.2"):
        expected = set(task.get("outputs", []))
        done = len(expected.intersection(task.get("output_map", {})))
        revising = any(p.startswith("previous/") for p in task.get("plan_package", {}).get("files", {}))
        text = f"已提交 {done}/{len(expected)} 份材料" if expected else "等待输入检查"
        if revising:
            text = "增量修改中" if status == "RUNNING" else "增量修改 · " + text
        if step == "2.2" and spec and done:
            detail = text
            text = f'{len(spec.get("requirements", []))} 条需求 · {checks} 个检查点'
    elif step == "2.3":
        parts = [tasks.get(key, {}) for key in members(step)]
        done = sum(t.get("status") == "DONE" and t.get("outcome") == "COMPLETE" for t in parts)
        label = ("验证提需", "设计回应", "验证确认", "已确认")[done]
        if status == "PENDING" and "2.3.judge" in tasks:
            label = "等待双方交稿"
        if status == "BLOCKED":
            label = "有未决项"
        text = f"对齐 {done}/3 · {label}"
    elif step == "2.3.judge":
        scope = next((d["verdict"] for d in reversed(state.get("decisions", []))
                      if d["stage"] == step and d["action"] == "review"), None) if status == "DONE" else None
        text = {"both": "设计与验证双侧评审", "design": "仅评设计 · 复用验证",
                "verification": "仅评验证 · 复用设计"}.get(scope,
                {"RUNNING": "核对修改与评审范围", "WAITING": "等待人工处理",
                 "PENDING": "等待双方对齐", "DONE": "已确定评审范围"}.get(status, "待判断评审范围"))
        detail = "以调度器最终分派为准。共享功能或接口变化时，两组都须重新评审。"
    elif step == "2.6":
        text = {"RUNNING": "对照原始输入逐条核对", "PENDING": "等待两组有效结论",
                "WAITING": "等待人工处理", "DONE": "已完成核对"}.get(status, "待核对原始输入")
        if status == "DONE" and task.get("frozen"):
            text = "方案已冻结"
            if spec.get("requirements"):
                text += f' · {len(spec["requirements"])} 条需求'
            detail = f'已对照原始输入核对终稿。冻结 {len(task["frozen"])} 份材料，进入实现前复验版本。'
    elif step in ("2.4", "2.5", "3.5"):
        seats = members(step)[:-1]
        count = sum(tasks.get(key, {}).get("status") == "DONE" for key in seats)
        label = {"DONE": "已批准", "AWAITING_PEER": "等对侧", "WAITING": "待人工"}.get(status)
        if not label and count == len(seats):
            label = "待裁决"
        text = f"已收评审 {count}/{len(seats)}" + (f" · {label}" if label else "")
        detail = "仅统计已提交的独立评审意见，批准以调度器裁决为准。"
        if step in ("2.4", "2.5"):
            side = "design" if step == "2.4" else "verification"
            received = 0
            for key in seats:
                seat = tasks.get(key, {})
                package = seat.get("plan_package")
                if (package and package["epoch"] == state["epoch"]
                        and package["attempt"] == seat["attempt"] == seat.get("charged_attempt")
                        and f"diff/{side}.patch" in package["files"]):
                    received += 1
            if received:
                detail = f"已为 {received} 席准备本侧完整材料及自上次送审以来的累计差异。" + detail
    elif step in ("3.1", "3.2"):
        design = step == "3.1"
        root = "engineering/design/" if design else "engineering/verification/"
        count = sum(name.startswith(root) for name in task.get("output_map", {}))
        if count:
            text = f"{count} 份 RTL 源码" if design else f"{count} 份工程文件"
            if task.get("mode") == "repair":
                text += " · 修复已提交"
        elif task.get("mode") == "repair":
            issues = task.get("issue_ids", [])
            text = f"本轮修复 {len(issues)} 项问题" if issues else "待提交修复"
        elif ready:
            text = "等待方案批准" if status == "PENDING" else "方案已批准"
        else:
            text = "待提交 RTL" if design else "待提交验证工程"
        if not design and checks:
            text += f" · {checks} 个检查点"
            detail = f"验收矩阵要求 {checks} 个检查点，实测结果见 3.4 验证与回归。"
    elif step == "3.3":
        count = len(spec.get("required_selftests", []))
        text = f"计划 {count} 项自检" if count else "等待构建与自检"
    elif step == "3.4":
        text = f"计划 {checks} 个检查点 · 覆盖率待采集" if checks else "等待回归数据"
    else:
        acceptance = state.get("acceptance", {})
        verdict = {"PASS": "验收通过", "FAIL": "验收未通过"}.get(acceptance.get("acceptance_status"))
        if verdict:
            text = f'{verdict} · {len(acceptance.get("unresolved_issues", []))} 项未决'
            detail = f'验收报告记录 {len(acceptance.get("failures", []))} 项失败或缺口。'
        else:
            text = "等待结果批准" if status == "PENDING" else "核对冻结版本与证据"
    return dict(summary=text, detail=detail)


def load_state(block):
    try:
        stream = open_file(block, "state/state.json")
    except FileNotFoundError:
        state = dict(status="NOT_STARTED", run_id=None, tasks={}, artifacts={})
    else:
        with stream:
            state = json.load(stream)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", state["run_id"]):
            raise ValueError
    return state


def snapshot(block):
    def read(path, limit):
        with open_file(block, path) as stream:
            # 大型 VCS 日志的检查结果通常在末尾。保留开头的配置标记与最新完整行。
            if path.endswith("/simulate.log") and os.fstat(stream.fileno()).st_size > limit:
                head = stream.read(limit // 4).rpartition(b"\n")[0]
                stream.seek(-(limit - limit // 4), os.SEEK_END)
                return head + b"\n" + stream.read(limit - limit // 4).partition(b"\n")[2]
            return stream.read(limit)

    state = load_state(block)
    project = state.get("baseline", {}).get("configs", {}).get("project", {})
    wait = state.get("wait") or {}
    events = state.get("events", [])
    tasks = state["tasks"]
    modern = not tasks or "2.3.judge" in tasks or "2.6" in tasks
    nodes = [node_info(s, tasks, state["status"]) for s in STEPS
             if modern or s not in ("2.3.judge", "2.6")]
    spec = acceptance_matrix(state, read)
    results = verification.metrics(state, spec, read)
    for node in nodes:
        node["progress"] = progress(node, state, spec, results)
        node["activity"] = {key: task_activity(block, state, key) for key in node["active"]
                            if node["status"] == "RUNNING"}
    audit = tasks.get("2.6", {})
    plan_ready = (state["status"] == "READY" and audit.get("status") == "DONE" and bool(audit.get("frozen"))
                  and all(tasks[key]["status"] == "PENDING" and tasks[key].get("mode") != "repair"
                          for key in ("3.1", "3.2")))
    return dict(block=project.get("block_id", block.name), run_id=state["run_id"], plan_ready=plan_ready,
                demo=(block / "DEMO_ONLY.txt").is_file(), status=state["status"],
                updated=events[-1]["at"] if events else None,
                wait=str(wait.get("reason", ""))[:600], spec_wait=wait.get("category") == "spec",
                acceptance=state.get("acceptance", {}).get("acceptance_status"),
                loops=loops.history(state, read), nodes=nodes, files=files_for(state))


def preview(block, data, key):
    item = next((f for f in data["files"] if f["id"] == key), None)
    if not item:
        raise FileNotFoundError
    path = item["path"] if item["delivery"] else f'runs/{data["run_id"]}/{item["path"]}'
    with open_file(block, path) as stream:
        raw = stream.read(PREVIEW_LIMIT + 1)
        if item["sha"]:
            digest = hashlib.sha256(raw)
            for chunk in iter(lambda: stream.read(PREVIEW_LIMIT), b""):
                digest.update(chunk)
            if digest.hexdigest() != item["sha"]:
                raise ValueError
    truncated = len(raw) > PREVIEW_LIMIT
    if b"\0" in raw:
        raise ValueError
    return dict(text=raw[:PREVIEW_LIMIT].decode("utf-8", errors="replace"), truncated=truncated)


class Handler(BaseHTTPRequestHandler):
    def address_string(self):
        return super().address_string() if isinstance(self.client_address, tuple) else "local"

    def respond(self, code, value, mime="application/json"):
        content = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if not re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::\d+)?", self.headers.get("Host", "")):
            return self.respond(403, {"error": "请通过本机地址访问"})
        path = urlsplit(self.path).path
        if path in STATIC:
            filename, mime = STATIC[path]
            return self.respond(200, (ROOT / filename).read_bytes(), mime)
        file_route = re.fullmatch(r"/api/files/([0-9a-f]{64})", path)
        if path not in ("/api/status", "/api/interactions", "/api/metrics") and not file_route:
            return self.respond(404, {"error": "未找到"})
        try:
            if path == "/api/metrics":
                return self.respond(200, self.server.metrics.collect(load_state(self.server.block)))
            if path == "/api/interactions":
                state = load_state(self.server.block)
                return self.respond(200, self.server.interactions.collect(state, files_for(state)))
            data = snapshot(self.server.block)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return self.respond(503, {"error": "暂时无法读取运行检查点"})
        if file_route:
            try:
                data = preview(self.server.block, data, file_route[1])
            except (OSError, ValueError):
                return self.respond(404, {"error": "文件已更新、缺失或无法预览，请刷新后重试"})
        self.respond(200, data)

    def log_request(self, code="-", size="-"):
        pass  # 轮询不刷屏


def create_server(block, port=8765, *, socket_path=None):
    def read(path, limit):
        with open_file(block, path) as stream:
            return stream.read(limit)

    block = Path(block).resolve()
    if not (block / "state").is_dir() or (block / "state").is_symlink():
        raise ValueError("--block 需要指向已初始化的 Block 目录（含 state/）")
    if socket_path is None:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    else:
        # 共享服务器上只允许通过本人私有目录里的套接字访问设计和验证材料。
        parent = Path(socket_path).parent.stat()
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("--socket 所在目录须归当前用户所有且权限为 0700")
        server = socketserver.ThreadingUnixStreamServer(str(socket_path), Handler)
        server.daemon_threads = True
    server.block = block
    server.interactions = interactions.Interactions(read, TASK_STEP, public_path)
    server.metrics = metrics.Metrics(read, TASK_STEP)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", required=True, type=Path, help="已初始化的 Block 目录")
    listen = parser.add_mutually_exclusive_group()
    listen.add_argument("--port", type=int, default=8765, help="本地端口，默认 8765")
    listen.add_argument("--socket", type=Path, help="共享主机上供 SSH 转发的私有 Unix 套接字")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1–65535")
    try:
        with create_server(args.block, args.port, socket_path=args.socket) as server:
            address = args.socket or f"http://127.0.0.1:{server.server_port}/"
            print(f"Auto-Chip · {server.block.name}  {address}  (Ctrl+C 停止)", flush=True)
            try:
                server.serve_forever()
            finally:
                if args.socket:
                    args.socket.unlink(missing_ok=True)
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
