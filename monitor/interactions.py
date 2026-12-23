"""从任务启动快照和本次任务包还原交接。只返回可展示的名称、版本关联和任务摘要。"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

REVIEWS = {"2.4", "2.5", "3.5"}
ORIGINALS = {"Block需求.md", "BlockSPEC.md", "设计约束.md", "验证约束.md"}
SYMPTOMS = {"mismatch": "结果不匹配", "timeout": "执行超时", "illegal_order": "顺序异常",
            "missing_coverage": "覆盖不足", "reset_error": "复位异常", "interface_error": "接口异常",
            "missing_requirement": "需求缺失", "missing_evidence": "证据缺失",
            "execution_error": "执行异常", "implementation_error": "实现异常"}
# 固定简述，避免将动态追加到 purpose 的逐问题分配、原票或 Agent 私有内容带到页面。
GOALS = {
    "1": "核对 SPEC 和已提供的约束，列出需要补充的输入。",
    "2.1": "编写详细设计方案，整理设计侧问题供评审。",
    "2.2": "编写验证方案，把需求、检查点和覆盖率目标写入验收矩阵。",
    "2.3.request": "提取验证需要观测的事件和信号，向设计侧提出接口需求。",
    "2.3.offer": "按观测需求约定导出信号、采样时机和事件，更新详细设计方案。",
    "2.3.confirm": "确认接口约定与采样语义，更新验证方案和验收矩阵。",
    "2.4": "独立检查设计方案和观测接口，逐项反馈需要修改的内容。",
    "2.5": "独立检查验证方案、检查点与验收标准，逐项反馈问题。",
    "3.1": "依照已批准的设计方案实现 RTL，记录实现中的问题。",
    "3.2": "实现激励、参考模型、检查器和覆盖率采集，准备验证工程。",
    "3.3": "组合两侧工程，检查编译、接口连接和验证环境自检结果。",
    "3.4": "执行仿真回归，记录各检查点结果并采集功能和代码覆盖率。",
    "3.5": "独立核查本轮工程与执行证据，对未通过项评分、归因并提交意见。",
    "4": "核对获批的冻结版本，汇总验收结论、证据缺口和交付清单。",
}
EXPECTED = {"3.3": ["构建与接口检查记录", "验证环境自检记录"],
            "3.4": ["执行结果报告", "覆盖率报告"], "4": ["Block 验收报告", "交付清单"]}
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)


def _object(read, sha, limit):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError
    raw = read(f"history/objects/sha256/{sha[:2]}/{sha}", limit)
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError
    return json.loads(raw)


def checkpoint(read, run, index, event, at):
    ref = json.loads(read(f"state/checkpoints/{index:08d}.json", 4096))
    if ref["run_id"] != run:
        raise ValueError
    state = _object(read, ref["state_hash"], 16 * 1024 * 1024)
    if (state["run_id"] != run or len(state["events"]) != index or
            state["events"][-1] != {"event": event, "at": at}):
        raise ValueError
    return state


def _feedback(read, sha):
    # 只展示已知现象和简短需求编号，不展示现场值、定位信息或原始评语。
    try:
        body = _object(read, sha, 256 * 1024)
        entries = body if isinstance(body, list) else body.get("issues", [body])
        if not entries or not isinstance(entries, list):
            return "受控反馈"
        symptoms = sorted({SYMPTOMS[e["symptom"]] for e in entries if e.get("symptom") in SYMPTOMS})
        refs = sorted({v for e in entries for v in e.get("requirement_ids", [])
                       if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,39}", v)})
        parts = [f"{len(entries)} 项反馈", "、".join(symptoms[:3]), "、".join(refs[:3])]
        return " · ".join(filter(None, parts))
    except ERRORS:
        return "受控反馈"


def _decision(entry):
    action = entry["action"]
    routes = {"design": "设计修复", "verification": "验证修复", "revise_design_plan": "设计方案修订",
              "revise_verification_plan": "验证方案修订", "revise_interface": "接口修订"}
    if action in ("revise", "repair"):
        keys = entry["batches"] if "batches" in entry else [entry.get("verdict")]
        names = [routes[k] for k in keys if k in routes]
        return "要求" + ("、".join(names) or "修改")
    return {"advance": "评审批准", "human": "需要人工处理",
            "supplement": "原组复核" if entry.get("recheck") else "补充证据"}.get(action, "")


class Interactions:
    def __init__(self, read, steps, public_path):
        self.read = read
        self.steps = steps
        self.public_path = public_path
        # 只缓存已解析的派发摘要，不保留原始快照。各网页服务只跟踪自己的 Block。
        self.start = lru_cache(maxsize=256)(self._start)

    def _start(self, run, index, at, key):
        state = checkpoint(self.read, run, index, "task_started:" + key, at)
        return self._dispatch(state, key)

    def _dispatch(self, state, key):
        task = state["tasks"][key]
        step = self.steps[key]
        attempt = int(task["attempt"])
        kind = task["kind"]
        materials = []
        goal = GOALS.get(key, GOALS.get(step))
        expected = list(EXPECTED.get(step, []))
        run = state["run_id"]
        if kind == "decision":
            goal = "汇总已提交的独立评审意见，核对通过条件，决定下一步去向。"
            expected = ["评审报告", "调度裁决"]
            for seat in task["deps"]:
                peer = state["tasks"][seat]
                if seat in self.steps and peer.get("record") and peer["status"] == "DONE":
                    materials.append(dict(name="独立评审意见 " + seat[-1], source=seat))
        elif kind == "acceptance":
            frozen = state.get("approved_snapshot") or {}
            if frozen:
                materials.append(dict(name="获批冻结版本", source="3.5"))
            for name, entry in frozen.get("artifacts", {}).items():
                if name in ("docs/验证结果评分与归因报告.md", "docs/执行结果报告.md", "docs/覆盖率报告.md"):
                    self._material(materials, name, entry)
        else:
            base = f"runs/{run}/tasks/{key}-a{attempt}"
            contract = json.loads(self.read(base + "/task.json", 2 * 1024 * 1024))
            if (contract["id"] != key or contract["attempt"] != attempt or
                    contract["basis_hash"] != task["basis_hash"] or contract["kind"] != kind):
                raise ValueError
            if kind == "review":
                expected = ["独立评审意见"]
            elif kind == "agent":
                for name in task.get("outputs", []):
                    if name in ("engineering/design/*", "engineering/verification/*"):
                        expected.append("RTL 工程" if step == "3.1" else "验证工程")
                    elif self.public_path(name):
                        expected.append(Path(name).name)
            for name, sha in contract["input_files"].items():
                if name.startswith("sources/") and name[8:] in ORIGINALS:
                    materials.append(dict(name=name[8:], source="inputs"))
                    continue
                entry = state["artifacts"].get(name)
                if not entry or entry["sha256"] != sha:
                    continue
                if name.startswith("feedback/") and key in ("2.1", "2.2", "2.3.request", "3.1", "3.2"):
                    kind = "feedback"
                    ids = task.get("issue_ids", [task.get("issue_id")])
                    groups = {state["issues"][i]["group"] for i in ids
                              if i in state.get("issues", {})}
                    source = next(iter(groups)) if len(groups) == 1 else None
                    materials.insert(0, dict(name=_feedback(self.read, sha), feedback=True,
                                             source=source if source in REVIEWS else "system"))
                    if step in ("3.1", "3.2"):
                        goal = ("修复 RTL" if step == "3.1" else "修复验证工程") + "，逐项记录改动并提交完整工程供重新验证。"
                    else:
                        goal = "按反馈修订材料并重新对接接口，提交复评。"
                else:
                    self._material(materials, name, entry)
            if kind != "feedback" and "定向补证" in task.get("purpose", ""):
                goal = "补充缺失依据和接口内容，重新提交独立评审。"
        return dict(task=key, step=step, attempt=attempt, kind=kind, goal=goal,
                    materials=materials, expected=expected)

    def _material(self, materials, name, entry):
        path = self.public_path(name)
        if not path or (entry["task_id"] != "system" and entry["task_id"] not in self.steps):
            return
        materials.append(dict(source=entry["task_id"], name=Path(path).name, path=path,
                              version=entry["attempt"], sha=entry["sha256"]))

    def collect(self, state, files):
        run = state["run_id"]
        events = state.get("events", [])
        stamps, next_start = {}, {}
        starts = []
        for index, event in enumerate(events, 1):
            action, _, key = event["event"].partition(":")
            if key not in self.steps:
                continue
            if action == "task_started":
                starts.append((index, event["at"], key))
                if key in stamps:
                    next_start[stamps[key]] = event["at"]
                stamps[key] = index
        visible = {(f["path"], f["sha"], f["producer"]): f["id"] for f in files}
        decisions = [d for d in state.get("decisions", []) if d["stage"] in REVIEWS]
        rows, missing, preparing = [], 0, False
        for index, at, key in starts:
            current = state["tasks"][key]
            try:
                row = self.start(run, index, at, key)
            except ERRORS:
                # 启动事件先于任务包落盘。不能用后续改写过的材料猜测历史来源。
                try:
                    if stamps[key] != index or current["status"] != "RUNNING" or not current.get("basis_hash"):
                        raise ValueError
                    row = self._dispatch(state, key)
                except ERRORS:
                    missing += 1
                    if stamps[key] == index and current["status"] == "RUNNING":
                        preparing = True
                    continue
            attempt = row["attempt"]
            status = "ENDED"
            if current["attempt"] == attempt:
                status = current.get("outcome") or current["status"]
                if status == "RUNNING" and state["status"] != "RUNNING":
                    status = state["status"]
            item = dict(row, id=f"{key}-a{attempt}", at=at, status=status, materials=[])
            for source in row["materials"]:
                m = {k: v for k, v in source.items() if k not in ("sha", "path")}
                sender = source["source"]
                if "path" in source and (sender == "system" or
                                         state["tasks"][sender]["attempt"] == source["version"]):
                    link = visible.get((source["path"], source["sha"], sender))
                    if link:
                        m["file_id"] = link
                item["materials"].append(m)
            if row["kind"] == "decision":
                decision = next((d for d in decisions if d["stage"] == key and d["at"] >= at
                                 and (index not in next_start or d["at"] < next_start[index])), None)
                if decision:
                    item["result"] = _decision(decision)
            rows.append(item)
        return dict(run_id=run, updated=events[-1]["at"] if events else None,
                    items=rows, unavailable=missing, preparing=preparing)
