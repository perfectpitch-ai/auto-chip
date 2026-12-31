"""从任务启动快照和本次任务包还原交接。只返回可展示的名称、版本关联和任务摘要。"""
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

if __package__:
    from . import collab, hierarchy, infinity
else:
    import collab, hierarchy, infinity

REVIEWS = {"2.4", "2.5", "3.5"}
CHECKS = {"2.3.confirm", "2.3.judge", "2.6"}
AUTHORS = {"2.1": "设计", "2.3.offer": "设计", "2.2": "验证", "2.3.request": "验证", "2.3.confirm": "验证"}
PLAN_NAMES = {
    "contracts/confirmation.json": "验证侧确认结果", "contracts/alignment.json": "功能与接口对齐记录",
    "contracts/plan-approvals.json": "既有批准与待处理问题",
    "contracts/plan-judge.json": "修改与评审范围判断", "contracts/plan-audit.json": "全量一致性检查结论",
}
# 历史输入的路径不属于当前可预览文件。只列已知类型，不返回私有底稿、差异内容及历史摘要。
HISTORY = {
    "previous/docs/详细设计方案.md": "上版详细设计方案",
    "previous/docs/设计方案问题清单.md": "上版设计方案问题清单",
    "previous/docs/验证方案.md": "上版验证方案",
    "previous/docs/验证方案问题清单.md": "上版验证方案问题清单",
    "previous/contracts/acceptance.json": "上版验收矩阵",
    "previous/contracts/observation.json": "上版接口约定",
    "previous/contracts/observation-request.json": "上版观测需求",
    "diff/last-change.patch": "本侧最近一次修改差异",
    "diff/inputs.patch": "原始输入差异",
    "diff/design.patch": "设计侧自上次送审以来的累计差异",
    "diff/verification.patch": "验证侧自上次送审以来的累计差异",
    "feedback/design-last.json": "设计侧上次返修反馈",
    "feedback/verification-last.json": "验证侧上次返修反馈",
}
ORIGINALS = {"Block需求.md", "BlockSPEC.md", "设计约束.md", "验证约束.md"}
SYMPTOMS = {"mismatch": "结果不匹配", "timeout": "执行超时", "illegal_order": "顺序异常",
            "missing_coverage": "覆盖不足", "reset_error": "复位异常", "interface_error": "接口异常",
            "missing_requirement": "需求缺失", "missing_evidence": "证据缺失",
            "execution_error": "执行异常", "implementation_error": "实现异常"}
# 固定简述，避免将动态追加到 purpose 的逐问题分配、原票或 Agent 私有内容带到页面。
LEGACY_GOALS = {
    "2.3.request": "提取验证需要观测的事件和信号，向设计侧提出接口需求。",
    "2.3.offer": "按观测需求约定导出信号、采样时机和事件，更新详细设计方案。",
    "2.3.confirm": "确认接口约定与采样语义，更新验证方案和验收矩阵。",
}
GOALS = {
    "1": "核对 SPEC 和已提供的约束，列出需要补充的输入。",
    "2.1": "编写详细设计方案，整理设计侧问题供评审。",
    "2.2": "编写验证方案，把需求、检查点和覆盖率目标写入验收矩阵。",
    "2.3.request": "收齐两侧方案后，验证侧提出功能、组合场景和观测接口需求。",
    "2.3.offer": "逐项回应功能与观测需求，约定信号和采样时机，增量修订设计方案。",
    "2.3.confirm": "验证侧核对功能和接口，更新验证方案与验收矩阵。仍有分歧时指出需要修改的一侧。",
    "2.3.judge": "独立判断是否还需修改，再决定双侧评审或单侧复评。涉及 SPEC 变更时交用户决定。",
    "2.4": "独立检查设计方案和观测接口，逐项反馈需要修改的内容。",
    "2.5": "独立检查验证方案、检查点与验收标准，逐项反馈问题。",
    "2.6": "对照完整原始输入逐条核对两份终稿、功能、接口和验收矩阵。偏差退回对应作者，涉及 SPEC 的问题交用户决定。",
    "3.1": "依照已批准的设计方案实现 RTL，记录实现中的问题。",
    "3.2": "实现激励、参考模型、检查器和覆盖率采集，准备验证工程。",
    "3.3": "组合两侧工程，检查编译、接口连接和验证环境自检结果。",
    "3.4": "执行仿真回归，记录各检查点结果并采集功能和代码覆盖率。",
    "3.5": "独立核查本轮工程与执行证据，对未通过项评分、归因并提交意见。",
    "4": "核对获批的冻结版本，汇总验收结论、证据缺口和交付清单。",
}
DUAL_GOALS = {
    "2.1": "设计 Agent 依据 SPEC 编写设计方案和首版 RTL。",
    "2.2": "验证 Agent 依据 SPEC 编写验证方案、验收矩阵和首版 TB。",
    "3.1": "原设计 Agent 按对齐结果提交完整 RTL。",
    "3.2": "原验证 Agent 按对齐结果提交完整验证工程。",
    "3.5.check": "原验证 Agent 根据执行证据，逐项诊断问题、提出修复意见或确认就绪。",
    "3.5": "调度器核对验证侧归因、未决问题及验收门槛，决定下一步去向。",
}
EXPECTED = {"3.3": ["构建与接口检查记录", "验证环境自检记录"],
            "3.mutation": ["逐项变异检出结果"],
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
        if isinstance(body, dict) and isinstance(body.get("alignment_issues"), list):
            return f"{len(body['alignment_issues'])} 项功能或接口分歧"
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


def _decision(entry, dual=False, paired=False):
    action = entry["action"]
    if entry.get("stage") in collab.REVIEW_GATES and action == "advance":
        return "方案评审通过，进入构建" if entry["stage"] == "3.plan" else "出口校验通过，进入验收交付"
    if paired and entry.get("stage") == "3.5" and action == "advance":
        return "执行检查达标，进入出口一致性校验"
    if entry.get("stage") in collab.UNIT_STEPS and action == "advance":
        return "拆分完成，进入子模块协作" if entry["stage"] == "2.split" else "子模块通过，进入顶层集成"
    if entry.get("stage") == "3.sync":
        if action == "discuss":
            return "双方交换意见，继续协作"
        if action == "advance":
            return "双方 Ready，进入方案评审" if paired else "双方 Ready，进入构建"
    if action == "repair" and collab.identifier(entry.get("batch_id")):
        return f"批次 {entry['batch_id']} 已发给双方"
    if entry.get("stage") in CHECKS:
        if action == "review":
            return {"both": "设计与验证并行评审", "design": "仅评审设计",
                    "verification": "仅评审验证"}.get(entry.get("verdict"), "")
        if action == "advance":
            return "终检通过，冻结方案" if entry["stage"] == "2.6" else "功能与接口已对齐"
        if action == "revise":
            return {"design": "退回设计方案修订", "verification": "退回验证方案修订",
                    "both": "退回设计与验证双方修订"}.get(entry.get("verdict"), "退回方案修订")
    if action == "human" and entry.get("verdict") == "input":
        return "等待用户决定 SPEC"
    if dual and action == "advance":
        return "验收门槛已满足"
    if dual and action == "supplement" and entry.get("recheck"):
        return "验证侧复核"
    routes = {"design": "设计修复", "verification": "验证修复", "revise_design_plan": "设计方案修订",
              "revise_verification_plan": "验证方案修订", "revise_interface": "接口修订"}
    if action in ("revise", "repair"):
        keys = entry["batches"] if "batches" in entry else [entry.get("verdict")]
        names = [routes[k] for k in keys if k in routes]
        return "要求" + ("、".join(names) or "修改")
    return {"advance": "评审批准", "human": "需要人工处理",
            "supplement": "原组复核" if entry.get("recheck") else "补充证据"}.get(action, "")


def _controls(events, wait, steps):
    """Publish the transitions, never free-form resolutions, credentials or task payloads."""
    controls = []
    for event in events:
        kind = event.get("event")
        if kind not in ("human_required", "human_resolution", "paused", "resumed", "step_limit_reached"):
            continue
        if kind == "resumed" and controls and controls[-1]["kind"] == "human_resolution":
            continue
        row = dict(kind=kind, at=event.get("at"))
        if kind == "human_resolution":
            # A normal continuation can also emit human_resolution without any approval.
            row["recorded"] = bool(event.get("reason"))
            if event.get("route") in ("replan-both", "replan-design", "replan-verification",
                                     "retest", "repair-design", "repair-verification", "repair-both"):
                row["route"] = event["route"]
            row["changed"] = event.get("input_changed") is True
        controls.append(row)
    if controls and controls[-1]["kind"] == "human_required" and wait.get("task_id") in steps:
        controls[-1]["task"] = wait["task_id"]
    return controls


def _handoffs(state, task, step):
    # 前置条件只表示调度状态。独立角色的原始结论和另一侧私有文档不会随之转交。
    labels = {}
    if task["id"] == "2.3.request":
        labels = {"2.1": "设计稿已收齐", "2.2": "验证稿已收齐"}
    elif task["kind"] == "review" and step in ("2.4", "2.5"):
        labels = {"2.3.judge": "本侧需独立评审"}
    elif step == "2.6":
        labels = {"2.4": "设计评审", "2.5": "验证评审"}
    elif step == "2.split":
        labels = {"1": "顶层输入已核对"}
    elif step == "2.criteria":
        labels = {"1": "原始输入已核对"}
    elif step == "2.units":
        labels = {"2.split": "模块拆分方案"}
    elif step in ("3.1", "3.2"):
        labels = {"2.6": "终检通过，方案已冻结", "2.3.confirm": "双方已对齐", "2.units": "各子模块已验收"}
        if step == "3.1":
            labels["2.criteria"] = "必测场景已冻结"
    elif step == "3.mutants":
        labels = {"3.4": "本轮场景实测已通过"}
    elif step == "3.mutation":
        labels = {"3.mutants": "变异方案已核对"}
    elif state.get("flow") in collab.FLOWS and step == "3.3":
        labels = {"3.sync": "双方 Ready，工程已锁定", "3.plan": "方案评审通过"}
    elif step in collab.REVIEW_SEATS:
        labels = {"3.sync": "双方 Ready，工程已锁定", "3.5": "执行检查达标"}
    elif state.get("flow") in collab.FLOWS and step in ("3.5.debug", "3.5.audit"):
        labels = {"3.3": "构建与自检证据", "3.4": "仿真与回归证据", "3.mutation": "变异测试结果"}
    for dep in task.get("deps", []):
        peer = state["tasks"].get(dep, {})
        if dep in labels and peer.get("status") == "DONE":
            name = labels[dep]
            if step == "2.6":
                name += "复用原批准" if peer.get("outcome") == "REUSED" else "已通过"
            yield dict(source=dep, name=name, signal=True)


class Interactions:
    def __init__(self, read, steps, public_path):
        self.read = read
        self.steps = steps
        self.public_path = public_path
        # 只缓存已解析的派发摘要，不保留原始快照。各网页服务只跟踪自己的 Block。
        self.start = lru_cache(maxsize=256)(self._start)
        self.execution = lru_cache(maxsize=128)(self._execution)

    def _execution(self, run, index, at, key, attempt):
        saved = checkpoint(self.read, run, index, "task_boundary:" + key, at)["tasks"][key]
        result = saved.get("outcome")
        if saved.get("attempt") == attempt and result in ("PASS", "FAIL", "INFRA_ERROR"):
            return result
        return None

    def _start(self, run, index, at, key):
        state = checkpoint(self.read, run, index, "task_started:" + key, at)
        return self._dispatch(state, key)

    def _dispatch(self, state, key):
        task = state["tasks"][key]
        step = self.steps.get(key, key)
        attempt = int(task["attempt"])
        kind = task["kind"]
        dual = state.get("flow") == "dual"
        collaborative = state.get("flow") in collab.FLOWS
        modern = dual or collaborative or "2.3.judge" in state["tasks"]
        materials = list(_handoffs(state, task, step)) if modern else []
        goal = GOALS.get(key, GOALS.get(step))
        if collaborative:
            goal = collab.goal(state, key, goal)
            if state["flow"] == "hierarchical":
                goal = hierarchy.GOALS.get(key, goal)
        elif dual:
            goal = DUAL_GOALS.get(key, goal)
        elif not modern:
            goal = LEGACY_GOALS.get(key, goal)
        expected = list(EXPECTED.get(step, []))
        run = state["run_id"]
        extra = {}
        if state.get("workflow_id") == "infinity":
            extra["_epoch"] = state.get("epoch")
            if infinity.actor(key):
                planner = infinity.actor(key) == "planner"
                goal = "按当前证据选择下一步工作和分工" if planner else "独立核查受委托的专项问题"
                expected = ["本次规划、理由与目标" if planner else "带材料出处的专项建议"]
        if collaborative and key in (*collab.AUTHORS, *collab.REVIEW_STEPS, "3.mutants", "3.mutation", "3.sync", "3.5.audit"):
            book = state.get("collab", {})
            extra["round"] = book.get("round", 1)
            extra["_epoch"] = state.get("epoch")
            if key in collab.AUTHORS:
                batch = collab.identifier(task.get("repair_origin"))
                if batch and any(b.get("batch_id") == batch for b in book.get("batches", [])):
                    extra["batch_id"] = batch
                    kind = "feedback"
                    received = task.get("pool_ids", task.get("issue_ids", []))
                    materials.append(dict(source="3.5", feedback=True,
                                          name=f"批次 {batch} · 双方收到 {len(received)} 项问题"))
                if book.get("messages"):
                    last = book["messages"][-1]
                    materials.append(dict(source="3.sync", name=f"第 {last['round']} 轮双方留言", signal=True))
        if collaborative and kind == "decision":
            if key == "2.units":
                expected = ["各子模块的验收结果", "顶层集成材料"]
                active = collab.identifier(state.get("collab", {}).get("active_batch"))
                if active and state.get("hierarchy", {}).get("repairs"):
                    extra["batch_id"] = active
                    materials.append(dict(source="3.5", feedback=True, name=f"批次 {active} · 回派子模块"))
            elif key == "3.sync":
                expected = ["双方 Ready 状态", "进入方案评审或继续协作" if "3.plan" in state["tasks"] else "进入构建或继续协作"]
                for peer in collab.AUTHORS:
                    materials.append(dict(source=peer, name="本轮留言与 Ready 状态", signal=True))
            elif key in collab.REVIEW_GATES:
                expected = ["评审结论与全部问题", "通过或返修"]
                for name in collab.reviewers(state):
                    peer = key + "." + name
                    if state["tasks"].get(peer, {}).get("status") == "DONE":
                        materials.append(dict(source=peer, name=collab.REVIEW_STEPS[peer] + "报告", signal=True))
            else:
                expected = ["协作与根因分析报告", "调度裁决"]
                for peer, label in (("3.3", "自检结果"), ("3.4", "仿真结果"), ("3.5.debug", "根因分析"),
                                    ("3.5.audit", "独立功能点审查结论")):
                    if state["tasks"].get(peer, {}).get("status") == "DONE":
                        materials.append(dict(source=peer, name=label, signal=True))
                        if peer == "3.5.audit":
                            expected.insert(0, "独立功能点审查报告")
                            if state["flow"] == "hierarchical":
                                expected.insert(0, "分层集成报告")
        elif collaborative and key == "3.mutation" and kind == "eda":
            # Each mutant has its own EDA job. No standalone Agent packet is created.
            if state["tasks"].get("3.4", {}).get("status") == "DONE":
                materials.append(dict(source="3.4", name="通过的基线仿真", signal=True))
        elif kind == "decision":
            if not dual:
                goal = "汇总已提交的独立评审意见，核对通过条件，决定下一步去向。"
            expected = ["验证结果归因报告" if dual else "评审报告", "调度裁决"]
            for seat in task["deps"]:
                peer = state["tasks"][seat]
                if seat in self.steps and peer.get("record") and peer["status"] == "DONE":
                    materials.append(dict(name="验证侧归因" if dual else "独立评审意见 " + seat[-1], source=seat))
        elif kind == "acceptance":
            frozen = state.get("approved_snapshot") or {}
            if frozen:
                materials.append(dict(name="获批冻结版本", source="3.exit" if collab.paired(state) else "3.5"))
            for name, entry in frozen.get("artifacts", {}).items():
                if name in ("docs/验证结果评分与归因报告.md", "docs/验证结果归因报告.md",
                            "docs/执行结果报告.md", "docs/覆盖率报告.md", "docs/协作与根因分析报告.md",
                            "docs/独立功能点审查报告.md", "docs/分层集成报告.md"):
                    self._material(materials, name, entry)
        else:
            base = f"runs/{run}/tasks/{key}-a{attempt}"
            contract = json.loads(self.read(base + "/task.json", 2 * 1024 * 1024))
            if (contract["id"] != key or contract["attempt"] != attempt or
                    contract["basis_hash"] != task["basis_hash"] or contract["kind"] != task["kind"]):
                raise ValueError
            package = task.get("plan_package") or {}
            history = {}
            if package.get("attempt") == attempt and package.get("epoch") == state.get("epoch"):
                history = package.get("files", {})
            if kind == "review":
                expected = ["验证侧归因"] if dual else ["独立评审意见"]
            elif task["kind"] == "agent":
                for name in task.get("outputs", []):
                    if name in ("engineering/design/*", "engineering/verification/*"):
                        expected.append("RTL 工程" if name == "engineering/design/*" else "验证工程")
                    elif collaborative and name in collab.OUTPUTS:
                        expected.append(collab.OUTPUTS[name])
                    elif name in PLAN_NAMES:
                        expected.append(PLAN_NAMES[name])
                    elif self.public_path(name):
                        expected.append(Path(name).name)
            for name, sha in contract["input_files"].items():
                if state.get("workflow_id") == "infinity" and name.startswith("infinity/"):
                    entry = state["artifacts"].get(name, {})
                    if entry.get("sha256") == sha:
                        producer = entry["task_id"]
                        if infinity.actor(producer):
                            label = "规划依据和工作目标" if infinity.actor(producer) == "planner" else "本侧可见的专项意见"
                            materials.append(dict(source=producer, name=label, signal=True))
                        else:
                            label = "本轮证据和可用行动" if name.endswith("/request.json") else "人工处理意见"
                            materials.append(dict(source="system", name=label, signal=True))
                    continue
                if collaborative and name.startswith("feedback/"):
                    if key == "3.mutants" and name == "feedback/probes.json" and "3.plan" in state["tasks"]:
                        materials.append(dict(source="3.plan", name="方案评审的待实测反例清单", signal=True))
                    if key == "3.2" and name == "feedback/verification-gap.json":
                        kind = "feedback"
                        materials.append(dict(source="system", name="场景或变异测试缺口", feedback=True))
                    if key == "3.5.audit" and name == "feedback/audit-points.json":
                        materials.append(dict(source="3.5", name="上次审查功能点清单", signal=True))
                    if key in collab.AUTHORS and name == "feedback/paired-review.json":
                        kind = "feedback"
                        failed = next((r for r in reversed(collab.reviews(state)) if r["verdict"] == "FAIL"), None)
                        source = "3." + failed["stage"] if failed else "system"
                        label = "评审反馈"
                        if failed:
                            label = f'{collab.REVIEW_GATES[source]} · 收到 {collab.repair_count(failed)} 项必修问题'
                            decision = next((d for d in reversed(state.get("decisions", []))
                                             if d.get("stage") == source and d.get("action") == "repair"), None)
                            if decision and collab.identifier(decision.get("batch_id")):
                                extra["batch_id"] = decision["batch_id"]
                        materials.append(dict(source=source, name=label, feedback=True))
                    continue  # 只列受控批次与公开留言，不读取原始处理意见。
                if name.startswith("sources/") and name[8:] in ORIGINALS:
                    materials.append(dict(name=name[8:], source="inputs"))
                    continue
                if name in history and history[name] == sha:
                    if name == "feedback/alignment-issues.json":
                        kind = "feedback"
                        materials.insert(0, dict(name=_feedback(self.read, sha), feedback=True,
                                                 source="2.3.confirm"))
                    elif name in HISTORY:
                        materials.append(dict(name=HISTORY[name], source="system", history=True))
                    continue
                entry = state["artifacts"].get(name)
                if not entry or entry["sha256"] != sha:
                    continue
                if (collaborative and name in ("contracts/criteria.json", "contracts/scenario-map.json",
                                               "contracts/mutants.json") and entry.get("task_id") in self.steps):
                    materials.append(dict(name=collab.OUTPUTS[name], source=entry["task_id"], signal=True))
                    continue
                if name in PLAN_NAMES and entry.get("task_id") in self.steps:
                    materials.append(dict(name=PLAN_NAMES[name], source=entry["task_id"]))
                    continue
                if name.startswith("feedback/") and key in ("2.1", "2.2", "2.3.request", "3.1", "3.2"):
                    kind = "feedback"
                    ids = task.get("issue_ids", [task.get("issue_id")])
                    groups = {state["issues"][i]["group"] for i in ids
                              if i in state.get("issues", {})}
                    sources = sorted(groups & REVIEWS)
                    if not sources and sha == task.get("plan_history", {}).get("last_feedback"):
                        # 调度器代确认、判断或终检任务发布本轮受控返修单。
                        sources = [d["stage"] for d in reversed(state["decisions"])
                                   if d["stage"] in CHECKS and d["action"] == "revise"][:1]
                    materials.insert(0, dict(name=_feedback(self.read, sha), feedback=True,
                                             source=sources[0] if sources else "system"))
                    for source in sources[1:]:
                        materials.append(dict(name="共同提出修改", source=source, signal=True))
                    if step in ("3.1", "3.2"):
                        goal = ("修复 RTL" if step == "3.1" else "修复验证工程") + "，逐项记录改动并提交完整工程供重新验证。"
                    elif dual and key == "2.3.request":
                        goal = "按归因反馈修订功能与观测需求，重新与设计侧对齐。"
                    elif dual:
                        goal = "按反馈修订本侧方案和工程，收齐双方结果后重新对齐功能和接口。"
                    elif modern and key == "2.3.request":
                        goal = "按评审意见修订功能与观测需求，重新与设计侧对齐。"
                    elif modern:
                        goal = "按反馈增量修订本侧方案，收齐双方结果后重新对齐功能和接口。"
                    else:
                        goal = "按反馈修订材料并重新对接接口，提交复评。"
                else:
                    self._material(materials, name, entry)
            if kind != "feedback" and "定向补证" in task.get("purpose", ""):
                goal = ("按原始条款和执行证据复核未决问题，重新提交归因。" if dual else
                        "补充缺失依据和接口内容，重新提交独立评审。")
            if modern:
                if key in AUTHORS:
                    goal += f" {AUTHORS[key]}侧作者优先接续同侧会话，已有底稿时仅修改受影响的内容。"
                elif key in ("2.3.judge", "2.6") or step in ("2.4", "2.5"):
                    goal += " 使用独立上下文核对完整原文，复评时参考累计差异。"
        return dict(task=key, step=step, attempt=attempt, kind=kind, goal=goal,
                    materials=materials, expected=expected, **extra)

    def _material(self, materials, name, entry):
        path = self.public_path(name)
        if not path or (entry["task_id"] != "system" and entry["task_id"] not in self.steps):
            return
        materials.append(dict(source=entry["task_id"], name=Path(path).name, path=path,
                              version=entry["attempt"], sha=entry["sha256"]))

    def collect(self, state, files):
        run = state["run_id"]
        mapping = infinity.steps(state, self.steps)
        receipts = {(m["task"], m["attempt"]): stage.get("evidence", {})
                    for stage in state.get("infinity", {}).get("stages", []) for m in stage.get("members", [])
                    if m.get("task") == "3.4" and m.get("start")}
        events = state.get("events", [])
        stamps, next_start, boundaries = {}, {}, {}
        starts = []
        for index, event in enumerate(events, 1):
            action, _, key = event["event"].partition(":")
            if key not in mapping:
                continue
            if action == "task_started":
                starts.append((index, event["at"], key))
                if key in stamps:
                    next_start[stamps[key]] = event["at"]
                stamps[key] = index
            elif action == "task_boundary" and key in stamps:
                boundaries.setdefault(stamps[key], (index, event["at"]))
        visible = {(f["path"], f["sha"], f["producer"]): f["id"] for f in files}
        collaborative = state.get("flow") in collab.FLOWS
        dual = state.get("flow") == "dual"
        stages = REVIEWS | CHECKS if dual or "2.3.judge" in state.get("tasks", {}) else REVIEWS
        if collaborative:
            stages = {"3.sync", "3.5", *collab.UNIT_STEPS, *collab.REVIEW_GATES}
        module_batches = {r["batch_id"] for r in state.get("hierarchy", {}).get("routes", [])
                          if r.get("route") == "module" and collab.identifier(r.get("batch_id"))}
        messages = {note["round"]: note for note in state.get("collab", {}).get("messages", [])}
        audits = {(r["round"], r["attempt"]): collab.audit_result(r) for r in collab.audits(state)}
        reviews = {(r["round"], f'3.{r["stage"]}.{name}', t["attempt"]): t
                   for r in collab.reviews(state) for name, t in r["reports"].items()} if collab.paired(state) else {}
        decisions = [d for d in state.get("decisions", []) if d["stage"] in stages]
        wait = state.get("wait") or {}
        rows, missing, preparing = [], 0, False
        for index, at, key in starts:
            current = state["tasks"].get(key, {"status": "SKIPPED", "attempt": None})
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
                if status == "RUNNING" and state["status"] not in ("RUNNING", "NEEDS_HUMAN"):
                    status = state["status"]
            item = dict(row, id=f"{key}-a{attempt}", at=at, status=status, materials=[])
            stamped = "_epoch" in item
            same_epoch = item.pop("_epoch", None) == state.get("epoch")
            if collaborative and stamped and not same_epoch:
                item["prior_baseline"] = True
            # Re-scheduled regressions lose the old verdict in the current task.
            # Only recover it from that dispatch's own checked terminal snapshot.
            if collaborative and key in ("3.3", "3.4", "3.mutation") and status == "ENDED" and index in boundaries:
                try:
                    item["status"] = self.execution(run, *boundaries[index], key, attempt) or status
                except ERRORS:
                    pass
            if collaborative and same_epoch and key == "3.5.audit":
                result = audits.get((row.get("round"), attempt))
                if result:
                    item["result"] = result
            if key == "3.4" and receipts.get((key, attempt), {}).get("gate") == "FAIL":
                item.update(status="FAIL", result="本轮工具证据未满足 Infinity 放行条件")
            if same_epoch and key in collab.REVIEW_SEATS:
                report = reviews.get((row.get("round"), key, attempt))
                if report:
                    item["result"] = " · ".join(filter(None, (report["verdict"], report["model"])))
            for source in row["materials"]:
                m = {k: v for k, v in source.items() if k not in ("sha", "path")}
                sender = source["source"]
                if "path" in source and (sender == "system" or
                                         state["tasks"][sender]["attempt"] == source["version"]):
                    link = visible.get((source["path"], source["sha"], sender))
                    if link:
                        m["file_id"] = link
                item["materials"].append(m)
            if key in stages:
                decision = next((d for d in decisions if d["stage"] == key and d["at"] >= at
                                 and d["action"] != "reuse"
                                 and (index not in next_start or d["at"] < next_start[index])), None)
                if decision:
                    item["result"] = _decision(decision, dual or collaborative, "3.plan" in state["tasks"])
                    if collaborative and decision.get("action") in ("advance", "repair", "revise", "discuss",
                                                                      "supplement", "human", "review", "retry"):
                        item["decision"] = dict(action=decision["action"], at=decision["at"])
                    if collaborative and same_epoch and key == "3.sync" and row.get("round") in messages:
                        item["exchange"] = collab.exchange(messages[row["round"]])
                    if collaborative and key in ("3.5", *collab.REVIEW_GATES) and collab.identifier(decision.get("batch_id")):
                        item["batch_id"] = decision["batch_id"]
                        if item["batch_id"] in module_batches:
                            item["result"] = f"批次 {item['batch_id']} 先回派子模块，再重新集成"
            if (current["attempt"] == attempt and wait.get("task_id") == key
                    and wait.get("category") == "spec"):
                item.update(status="WAITING", result="等待用户决定 SPEC")
            rows.append(item)
        # 复用不会启动席位或裁决任务。只显示已记录的复用决定，不能虚构新任务号。
        for index, decision in enumerate(decisions):
            group = decision["stage"]
            if group in ("2.4", "2.5") and decision["action"] == "reuse" and decision.get("verdict") == "approve":
                rows.append(dict(id=f"{group}-reuse-{index}", task=group, step=group, attempt=None,
                                 at=decision["at"], kind="reuse", status="REUSED",
                                 goal="本侧材料和共享接口未变，已核验原评审票，沿用原批准结论。",
                                 materials=[dict(source="2.3.judge", name="本侧无需复评", signal=True)],
                                 expected=[]))
        rows.sort(key=lambda row: row["at"])
        return dict(run_id=run, updated=events[-1]["at"] if events else None,
                    items=rows, unavailable=missing, preparing=preparing,
                    controls=_controls(events, wait, mapping))
