#!/usr/bin/env python3
"""只读查看一个或多个 Block 的当前检查点及已发布文本产物。Python 3.9+。"""
import argparse
from collections import Counter
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path
import re
import socketserver
import stat
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import yaml

if __package__:
    from . import collab, comparison, evidence, filediff, health, hierarchy, interactions, loops, metrics, quality, rtl, portfolio, verification
else:
    import collab, comparison, evidence, filediff, health, hierarchy, interactions, loops, metrics, quality, rtl, portfolio, verification

ROOT = Path(__file__).resolve().parent
STATIC = {"/": ("home.html", "text/html"), "/inspect": ("index.html", "text/html"),
          "/progress/style.css": ("progress/style.css", "text/css"),
          "/progress/model.js": ("progress/model.js", "text/javascript"),
          "/progress/graphics.js": ("progress/graphics.js", "text/javascript"),
          "/progress/story.js": ("progress/story.js", "text/javascript"),
          "/progress/review.js": ("progress/review.js", "text/javascript"),
          "/progress/collab.css": ("progress/collab.css", "text/css"),
          "/progress/collab-model.js": ("progress/collab-model.js", "text/javascript"),
          "/progress/collab.js": ("progress/collab.js", "text/javascript"),
          "/progress/space.css": ("progress/space.css", "text/css"),
          "/progress/space-model.js": ("progress/space-model.js", "text/javascript"),
          "/progress/space-art.js": ("progress/space-art.js", "text/javascript"),
          "/progress/space.js": ("progress/space.js", "text/javascript"),
          "/progress/cards.css": ("progress/cards.css", "text/css"),
          "/progress/cards-model.js": ("progress/cards-model.js", "text/javascript"),
          "/progress/cards-stage.js": ("progress/cards-stage.js", "text/javascript"),
          "/progress/cards.js": ("progress/cards.js", "text/javascript"),
          "/progress/app.js": ("progress/app.js", "text/javascript"),
          "/app.js": ("app.js", "text/javascript"),
          "/atlas.js": ("atlas.js", "text/javascript"), "/atlas.css": ("atlas.css", "text/css"),
          "/panorama.js": ("panorama.js", "text/javascript"),
          "/fleet.js": ("fleet.js", "text/javascript"),
          "/studio.js": ("studio.js", "text/javascript"), "/studio.css": ("studio.css", "text/css"),
          "/canvas.js": ("canvas.js", "text/javascript"),
          "/collab.js": ("collab.js", "text/javascript"), "/collab.css": ("collab.css", "text/css"),
          "/hierarchy.js": ("hierarchy.js", "text/javascript"), "/hierarchy.css": ("hierarchy.css", "text/css"),
          "/interactions.js": ("interactions.js", "text/javascript"),
          "/metrics.js": ("metrics.js", "text/javascript"),
          "/review.js": ("review.js", "text/javascript"),
          "/review.css": ("review.css", "text/css"),
          "/rtl.js": ("rtl.js", "text/javascript"),
          "/rtl.css": ("rtl.css", "text/css"),
          "/insights.js": ("insights.js", "text/javascript"),
          "/quality.js": ("quality.js", "text/javascript"),
          "/journey.js": ("journey.js", "text/javascript"),
          "/journey.css": ("journey.css", "text/css"),
          "/insights.css": ("insights.css", "text/css"),
          "/filediff.js": ("filediff.js", "text/javascript"),
          "/filediff.css": ("filediff.css", "text/css"),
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
DUAL_TITLES = {
    "2.1": "设计方案与 RTL", "2.2": "验证方案与 TB",
    "3.1": "RTL 定稿与修复", "3.2": "TB 定稿与修复", "3.5": "结果归因与裁决",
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


def members(step, flow="classic"):
    if flow in collab.FLOWS:
        return [step]
    if step == "2.3":
        return ["2.3.request", "2.3.offer", "2.3.confirm"]
    if step == "3.5" and flow == "dual":
        return ["3.5.check", step]
    if step in ("2.4", "2.5", "3.5"):
        return [step + ".r" + str(i) for i in range(1, 4)] + [step]
    return [step]


TASK_STEP = {key: step for step in STEPS for key in members(step)}
TASK_STEP["3.5.check"] = "3.5"
TASK_STEP.update({step: step for step in (*collab.STEPS, *collab.REPORT_STEPS, *collab.UNIT_STEPS,
                                          *collab.REVIEW_STEPS, *collab.ASSURANCE_STEPS)})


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
        return {"2.units": "processing", "3.3": "checking", "3.4": "testing",
                "3.mutation": "testing", "4": "packing"}.get(key, "deciding")
    return job_activity(block, state["run_id"], key, int(task["attempt"]))


def job_activity(block, run, key, attempt, prefix=""):
    job = f'{prefix}state/jobs/agent/{run}-{key}-{attempt}'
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


def node_info(step, tasks, workflow, flow="classic"):
    keys = members(step, flow)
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
    if step in collab.REPORT_STEPS:
        title = collab.REPORT_STEPS[step]
    elif step in collab.UNIT_STEPS:
        title = collab.UNIT_STEPS[step]
    elif step in collab.ASSURANCE_STEPS:
        title = collab.ASSURANCE_STEPS[step]
    elif step in collab.REVIEW_STEPS:
        title = collab.REVIEW_STEPS[step]
    elif flow in collab.FLOWS:
        title = collab.STEPS[step]
    elif flow == "dual":
        title = DUAL_TITLES.get(step, STEPS[step])
    else:
        title = "接口对接" if step == "2.3" and tasks and "2.3.judge" not in tasks else STEPS[step]
    return dict(id=step, title=title, status=status, active=active,
                attempt=group[-1].get("attempt", 1), finished=states.count("DONE"),
                total=len(keys))


def task_parts(step, tasks, starts, flow):
    """保留合并节点内的实际执行者和交接顺序。失效重排会增大 attempt，只按启动事件计数。"""
    parts = []
    for key in members(step, flow):
        task = tasks.get(key, {})
        status = task.get("status", "PENDING")
        if status == "DONE" and task.get("outcome") in ("BLOCKED", "FAIL", "INFRA_ERROR"):
            status = task["outcome"]
        part = dict(task=key, actor=metrics.dual_actor(key), starts=starts[key], status=status)
        if task.get("basis_hash") and starts[key] and status not in ("PENDING", "SKIPPED"):
            part["dispatch"] = f'{key}-a{task["attempt"]}'
        parts.append(part)
    return parts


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
    owners = {} if state.get("flow") in collab.FLOWS else OWNERS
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
            if source in collab.UNIT_STEPS:
                continue  # 子线的原始等待原因不属于父级公开摘要。
        elif source != "system" and entry["attempt"] != tasks[source]["attempt"]:
            # 单侧返修保留对侧最终稿。只有作者当前输出清单仍引用它才可展示。
            owner = tasks.get(owners.get(name), {})
            if owner.get("status") != "DONE" or owner.get("output_map", {}).get(name) != entry:
                continue
        node = owners.get(name, TASK_STEP.get(source))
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


def progress(node, state, spec, results, space=None, units=None):
    """每个步骤只用本轮能观测到的工作量，未开始的卡片显示计划或前置条件。"""
    step, status = node["id"], node["status"]
    tasks = state["tasks"]
    task = tasks.get(step, {})
    dual = state.get("flow") == "dual"
    checks = len(spec.get("required_checks", []))
    ready = status in ("PENDING", "READY")
    detail = ""
    wait = state.get("wait") or {}
    pending_revision = any(tasks.get(k, {}).get("status") == "AWAITING_PEER" for k in ("2.4", "2.5"))
    if (status == "WAITING" and wait.get("category") == "spec" and
            (wait.get("task_id") in members(step, state.get("flow")) or task.get("error", "").lstrip().startswith("SPEC"))):
        text = "SPEC 待用户决策"
        detail = "涉及规格歧义或新增功能，确认是否变更输入后再恢复。"
    elif step in collab.UNIT_STEPS:
        return hierarchy.progress(step, status, units or [])
    elif state.get("flow") in collab.FLOWS and (step in collab.GOALS or step in collab.REPORT_STEPS):
        info = collab.progress(state, step, status, space)
        if state["flow"] == "hierarchical" and step in hierarchy.GOALS:
            info["detail"] = hierarchy.GOALS[step]
        return info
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
        done = sum(any(fnmatchcase(name, key) for name in task.get("output_map", {})) for key in expected)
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
        if status == "PENDING" and ("2.3.judge" in tasks or dual):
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
    elif step == "3.5" and dual:
        text = {"WAITING": "待人工处理", "DONE": "验收门槛已满足", "PAUSED": "已暂停"}.get(status)
        if not text:
            text = ("等待程序裁决" if node["finished"] else
                    "等待执行记录" if status == "PENDING" else "验证侧分析执行结果")
        detail = "验证 Agent 根据证据归因，调度器检查验收门槛，决定交付、补证或返修。"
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
        elif ready and dual:
            text = "等待双方对齐" if status == "PENDING" else "已对齐，等待定稿"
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
    entry = portfolio.base_entry(block, open_file)
    try:
        stream = open_file(block, "state/state.json")
    except FileNotFoundError:
        if entry is not None:
            raise ValueError("Base 已启动，尚未发布状态导出")
        state = dict(status="NOT_STARTED", run_id=None, tasks={}, artifacts={}, flow="collab", paired_reviews=True)
        # 运行前展示初始化选择。启动后只看锁定的状态，避免新配置改写历史流程。
        try:
            try:
                with open_file(block, "config/workflow.yaml") as stream:
                    config = yaml.safe_load(stream)
                    flow = config.get("flow")
                    state["paired_reviews"] = config.get("paired_reviews", True)
                    state["max_review_rounds"] = config.get("max_review_rounds")
            except FileNotFoundError:
                flow = None
            if not flow:
                with open_file(block, "config/project.yaml") as stream:
                    strict = yaml.safe_load(stream).get("assurance", {}).get("multi_model")
                flow = "classic" if strict is True else "collab"
            if flow in (*collab.FLOWS, "classic"):
                state["flow"] = flow
            elif flow in ("infinity", "collab-direct"):
                state.update(flow="collab", workflow_id=flow)
            elif flow == "dual":
                # Continue to read historical checkpoints, never offer this profile on a new run.
                state.update(status="NEEDS_HUMAN", retired=True, wait={
                    "reason": "原流程已移除。请选择 collab、classic、hierarchical 或 infinity，以下为默认流程预览。"})
        except (OSError, ValueError, AttributeError, KeyError, IndexError, TypeError,
                yaml.YAMLError, RecursionError, OverflowError):
            pass
    else:
        with stream:
            state = json.load(stream)
        portfolio.check_entry(state, entry)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", state["run_id"]):
            raise ValueError
    return state


def read_record(block, path, limit):
    with open_file(block, path) as stream:
        # 大型 VCS 日志的检查结果通常在末尾。两个页面均保留开头的配置标记与最新完整行。
        if path.endswith("/simulate.log") and os.fstat(stream.fileno()).st_size > limit:
            head = stream.read(limit // 4).rpartition(b"\n")[0]
            stream.seek(-(limit - limit // 4), os.SEEK_END)
            return head + b"\n" + stream.read(limit - limit // 4).partition(b"\n")[2]
        return stream.read(limit)


def snapshot(block):
    def read(path, limit):
        return read_record(block, path, limit)

    state = load_state(block)
    project = state.get("baseline", {}).get("configs", {}).get("project", {})
    wait = state.get("wait") or {}
    events = state.get("events", [])
    tasks = state["tasks"]
    flow = state.get("flow", "classic")
    dual = flow == "dual"
    hidden = set()
    if dual:
        hidden = {"2.3.judge", "2.4", "2.5", "2.6"}
    elif tasks and "2.3.judge" not in tasks and "2.6" not in tasks:
        hidden = {"2.3.judge", "2.6"}
    collaborative = flow in collab.FLOWS
    steps = collab.steps(state) if collaborative else STEPS
    nodes = [node_info(s, tasks, state["status"], flow) for s in steps if s not in hidden]
    if dual or collaborative:
        starts = Counter(e["event"].partition(":")[2] for e in events
                         if e.get("event", "").startswith("task_started:"))
        for node in nodes:
            node["parts"] = task_parts(node["id"], tasks, starts, flow)
    spec = acceptance_matrix(state, read)
    results = verification.metrics(state, spec, read)
    extra = {"collab": collab.summary(state, read)} if collaborative else {}
    # The rolled-up business steps intentionally hide individual review seats.
    # Keep their actual task dependencies atomic with the decisions and loops.
    extra["epoch"] = collab._number(state.get("epoch"), 0)
    extra["phases"] = portfolio.phases(block, state, open_file)
    try:
        extra["task_graph"] = portfolio.nodes(state, TASK_STEP)
        if state.get("workflow_id") == "infinity":
            extra["infinity"] = portfolio.infinity.project(state, extra["task_graph"], TASK_STEP, detail=True)
    except (KeyError, ValueError, TypeError, AttributeError):
        extra["task_graph"] = []  # A legacy status can lack the task kind.
    if flow == "hierarchical":
        extra["hierarchy"] = hierarchy.summary(state, read)
    for node in nodes:
        node["progress"] = progress(node, state, spec, results, extra.get("collab", {}).get("workspace"),
                                    extra.get("hierarchy", {}).get("units"))
        node["activity"] = {key: task_activity(block, state, key) for key in node["active"]
                            if node["status"] == "RUNNING"}
    audit = tasks.get("2.3.confirm" if dual else "2.6", {})
    plan_ready = (state["status"] == "READY" and audit.get("status") == "DONE" and bool(audit.get("frozen"))
                  and all(tasks[key]["status"] == "PENDING" and tasks[key].get("mode") != "repair"
                          for key in ("3.1", "3.2")))
    if flow == "hierarchical":
        plan_ready = (state["status"] == "READY" and tasks.get("2.units", {}).get("status") == "DONE"
                      and all(tasks.get(k, {}).get("status") == "PENDING" for k in collab.AUTHORS))
    elif collaborative:
        plan_ready = (state["status"] == "READY" and tasks.get("3.sync", {}).get("status") == "DONE"
                      and tasks.get("3.3", {}).get("status") == "PENDING"
                      and (not collab.paired(state) or state.get("workflow_id") == "collab-direct" or all(tasks["3.plan." + name]["status"] == "PENDING"
                                                          for name in collab.reviewers(state))))
    history, routes = loops.task_history(state, TASK_STEP, read)
    return dict(block=project.get("block_id", block.name), run_id=state["run_id"], plan_ready=plan_ready,
                flow=flow, workflow_id=state.get("workflow_id", flow), **extra,
                demo=flow in ("classic", *collab.FLOWS) and not state.get("retired") and (block / "DEMO_ONLY.txt").is_file(),
                retired=bool(state.get("retired")), status=state["status"],
                updated=events[-1].get("at") if events else None,
                wait=hierarchy.wait_message(wait, extra.get("hierarchy", {}).get("units", []),
                                            legacy=extra.get("hierarchy", {}).get("legacy", False)),
                spec_wait=wait.get("category") == "spec",
                acceptance=state.get("acceptance", {}).get("acceptance_status"),
                health=health.collect(state, block, spec),
                loops=history, task_routes=routes, nodes=nodes, files=files_for(state))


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
        # 请求只可选择启动时登记的代号，路径、工作目录和缓存不在请求之间共享。
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        if path == "/api/atlas":
            focus = tuple(query.get(k, [""])[0] for k in ("focus", "unit", "task"))
            if focus[0] and focus[0] not in self.server.views:
                return self.respond(404, {"error": "未登记的 Block"})
            return self.respond(200, self.server.portfolio.collect(focus))
        keys = query.get("block", [self.server.primary])
        view = self.server.views.get(keys[0]) if len(keys) == 1 else None
        if view is None:
            return self.respond(404, {"error": "未登记的 Block"})
        file_route = re.fullmatch(r"/api/files/([0-9a-f]{64})", path)
        diff_route = re.fullmatch(r"/api/diffs/([0-9a-f]{64})", path)
        if not (file_route or diff_route or path in ("/api/status", "/api/interactions", "/api/metrics",
                                                     "/api/quality", "/api/comparisons", "/api/rtl")):
            return self.respond(404, {"error": "未找到"})
        try:
            if diff_route:
                state = load_state(view.block)
                try:
                    versions = view.comparisons.versions(state, diff_route[1])
                    result = filediff.render(versions)
                except FileNotFoundError:
                    return self.respond(404, {"error": "未找到本次运行的文件变动，请重新选择轮次。"})
                except ValueError as exc:
                    return self.respond(422, {"error": str(exc)})
                return self.respond(200, result)
            if path == "/api/rtl":
                state = load_state(view.block)
                return self.respond(200, rtl.collect(state, files_for(state), view.read))
            if path == "/api/quality":
                state = load_state(view.block)
                read = view.read
                report = quality.collect(state, acceptance_matrix(state, read), read, public_path, files_for(state))
                report["urg"] = evidence.urg(state, read)
                report["benchmark"] = evidence.benchmark(state, view.benchmark)
                report["benchmark_unmatched"] = view.benchmark is not None and report["benchmark"] is None
                report["external_score"] = evidence.external_score(state, view.scores)
                report["scores_unmatched"] = (view.scores is not None and state["status"] == "COMPLETE"
                                              and report["external_score"] is None)
                return self.respond(200, report)
            if path == "/api/comparisons":
                return self.respond(200, view.comparisons.collect(load_state(view.block)))
            if path == "/api/metrics":
                return self.respond(200, view.metrics.collect(load_state(view.block)))
            if path == "/api/interactions":
                state = load_state(view.block)
                return self.respond(200, view.interactions.collect(state, files_for(state)))
            data = snapshot(view.block)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return self.respond(503, {"error": "暂时无法读取运行检查点"})
        if file_route:
            try:
                data = preview(view.block, data, file_route[1])
            except (OSError, ValueError):
                return self.respond(404, {"error": "文件已更新、缺失或无法预览，请刷新后重试"})
        self.respond(200, data)

    def log_request(self, code="-", size="-"):
        pass  # 轮询不刷屏


class BlockView:
    def __init__(self, block, benchmark=None, scores=None):
        self.block = block
        self.benchmark = benchmark
        self.scores = scores
        self.interactions = interactions.Interactions(self.read, TASK_STEP, public_path)
        self.metrics = metrics.Metrics(self.read, TASK_STEP)
        self.comparisons = comparison.Comparisons(self.read, self.metrics, public_path)

    def read(self, path, limit):
        return read_record(self.block, path, limit)


def block_paths(paths, listing=None, projects=None):
    """清单每行一个目录，相对路径以清单所在目录为准。只接受显式指定的目录。"""
    items = list(paths)
    if listing is not None:
        group = ""
        for line in listing.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]") and not (listing.parent / line).is_dir():
                group = line[1:-1].strip()
                if len(group) > 48 or any(c in group for c in "/\\"):
                    raise ValueError("项目名限 48 个字符，不能包含路径分隔符")
                continue
            path = listing.parent / line
            if group and projects is not None and projects.setdefault(path.resolve(), group) != group:
                raise ValueError("同一个 Block 不能同时属于两个项目")
            items.append(path)
    blocks = list(dict.fromkeys(Path(item).resolve() for item in items))
    if not blocks:
        raise ValueError("请用 --block 或 --blocks-file 指定至少一个 Block")
    for block in blocks:
        if not (block / "state").is_dir() or (block / "state").is_symlink():
            raise ValueError(f"{block} 需要指向已初始化的 Block 目录（含 state/）")
    return blocks


def create_server(block, port=8765, *, socket_path=None, benchmark=None, scores=None, extra_blocks=(), projects=None):
    blocks = block_paths([block, *extra_blocks])
    assessment = evidence.load_report(benchmark)
    grading = evidence.load_report(scores, scores=True)
    views = {hashlib.sha256(os.fsencode(b)).hexdigest()[:20]: BlockView(b, assessment if i == 0 else None, grading)
             for i, b in enumerate(blocks)}
    if socket_path is None:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    else:
        # 共享服务器上只允许通过本人私有目录里的套接字访问设计和验证材料。
        parent = Path(socket_path).parent.stat()
        if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
            raise ValueError("--socket 所在目录须归当前用户所有且权限为 0700")
        server = socketserver.ThreadingUnixStreamServer(str(socket_path), Handler)
        server.daemon_threads = True
    server.block = blocks[0]
    server.views = views
    server.primary = next(iter(views))
    server.portfolio = portfolio.Portfolio({k: v.block for k, v in views.items()}, open_file, TASK_STEP,
                                           job_activity, projects, grading)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--block", action="append", default=[], type=Path, help="已初始化的 Block 目录，可重复")
    parser.add_argument("--blocks-file", type=Path, help="UTF-8 清单，每行一个 Block 目录")
    parser.add_argument("--benchmark", type=Path, help="可选，绑定到同一冻结版本的独立故障注入实验 report.json")
    parser.add_argument("--scores", type=Path, help="可选，按运行和冻结快照匹配各 Block 的 RTL8 外测 scores.json")
    listen = parser.add_mutually_exclusive_group()
    listen.add_argument("--port", type=int, default=8765, help="本地端口，默认 8765")
    listen.add_argument("--socket", type=Path, help="共享主机上供 SSH 转发的私有 Unix 套接字")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1–65535")
    try:
        projects = {}
        blocks = block_paths(args.block, args.blocks_file, projects)
        with create_server(blocks[0], args.port, socket_path=args.socket, benchmark=args.benchmark,
                           scores=args.scores, extra_blocks=blocks[1:], projects=projects) as server:
            address = args.socket or f"http://127.0.0.1:{server.server_port}/"
            print(f"Auto-Chip · {server.block.name} · {len(blocks)} Block  {address}  (Ctrl+C 停止)", flush=True)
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
