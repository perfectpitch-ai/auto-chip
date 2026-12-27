"""从裁决和实际启动事件还原回路。失效传播也会增大 attempt，不能据此计轮。"""
import hashlib
import json
import re

if __package__:
    from . import collab
else:
    import collab


ROUTES = {"design": "3.1", "verification": "3.2", "revise_design_plan": "2.1",
          "revise_verification_plan": "2.2", "revise_interface": "2.3"}
AUTHORS = {"2.1", "2.2"}
PANELS = {"2.4", "2.5"}
CHECKS = {"2.3", "2.3.judge", "2.6"}
REPLAN = {"design": ["2.1"], "verification": ["2.2"], "both": ["2.1", "2.2"]}
MANUAL = {**{"replan-" + k: v for k, v in REPLAN.items()},
          "replan-interface": ["2.3"], "repair-design": ["3.1"], "repair-verification": ["3.2"],
          "retest": ["3.3"]}
REVIEWS = PANELS | {"3.5", *collab.REVIEW_GATES}
ASSURANCE_GATES = {"3.4": "scenarios", "3.mutation": "mutation"}
PAIRS = (AUTHORS, PANELS, {"3.1", "3.2"},
         *({gate + "." + name for name in collab.REVIEWERS} for gate in collab.REVIEW_GATES))
STEPS = set(collab.STEPS).union(collab.UNIT_STEPS, collab.ASSURANCE_STEPS, collab.REVIEW_GATES, CHECKS, *PAIRS)


def _step(task):
    if task == "3.5.check":
        return "3.5"
    if task in ("2.3.request", "2.3.offer", "2.3.confirm"):
        return "2.3"
    group = task.split(".r", 1)[0]
    return group if group in REVIEWS else task


def _wait_owner(read, run, index):
    # human_resolution 不带原等待点。只读取对应的人工暂停快照，找不到时不猜测。
    try:
        ref = json.loads(read(f"state/checkpoints/{index:08}.json", 4096))
        key = ref["state_hash"]
        if ref["run_id"] != run or not re.fullmatch("[0-9a-f]{64}", key):
            return None
        raw = read(f"history/objects/sha256/{key[:2]}/{key}", 8 * 1024 * 1024)
        if hashlib.sha256(raw).hexdigest() == key:
            return _step(json.loads(raw)["wait"]["task_id"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def _append(steps, step):
    # 接口的三次交接和同组多人投票在图中都只占一张卡片。
    if steps and step in steps[-1]:
        return
    if steps and any({steps[-1][0], step} <= pair for pair in PAIRS):
        steps[-1].append(step)
    else:
        steps.append([step])


def _review_targets(source, entry, blocked):
    action = entry["action"]
    if source in collab.REVIEW_GATES and action == "repair":
        return action, list(collab.AUTHORS)
    if source in CHECKS and action == "revise":
        # 早期对齐和终检没有记录返修方，只在下一次对齐前按实际启动补边。
        return action, REPLAN.get(entry.get("verdict") or "both", [])
    if action in ("repair", "revise"):
        # 早期调度器每次裁决只派一个目标，未写入 batches。
        if "batches" not in entry:
            target = ROUTES.get(entry.get("verdict"))
            if target and (action == "repair") == target.startswith("3."):
                return action, [target]
        return action, [ROUTES[k] for k, ids in entry.get("batches", {}).items() if k in ROUTES and ids]
    if action == "supplement":
        if entry.get("recheck"):
            return "recheck", [source]
        plans = {"2.4": ["2.1"], "2.5": ["2.2"]}
        return action, plans.get(source, sorted(blocked) or ["3.3"])
    return None, []


class _Loop:
    """只把真正派发的目标画到图上。多组返修各自记录来源，等所有来源重新裁决。"""
    def __init__(self, kind):
        self.row = dict(kind=kind, edges=[], steps=[], closed=False)
        self.gates = set()
        self.routes = []
        self.returning = False
        # 详情与流程图共用同一次路径判定，不按 attempt 或整个时间窗猜测归属。
        self.origins = {}
        self.starts = []
        self.returns = {}

    def add(self, source, targets, origin):
        self.origins[source] = origin
        if source in collab.REVIEW_GATES:
            self.row["origin"] = source.split(".")[1]
        elif source in ASSURANCE_GATES and self.row["kind"] == "repair":
            self.row["origin"] = ASSURANCE_GATES[source]
        if source in ("3.5", *collab.REVIEW_GATES) and collab.identifier(origin.get("batch_id")):
            self.row["batch_id"] = origin["batch_id"]
        self.gates.add(source)
        if source in AUTHORS and set(targets) == AUTHORS:
            self.gates.update(AUTHORS)
        self.routes.extend([source, t] for t in targets)

    def decision(self, source, entry):
        if source in self.gates:
            self.returns[source] = entry
            self.gates.remove(source)
            self.returning = True
            self.row["closed"] = not self.gates

    def start(self, step, index):
        # 一侧已经再次裁决时，下一轮的返修不能混入尚在等另一侧裁决的旧回路。
        if (self.returning or self.row["kind"] == "recheck") and step not in self.gates:
            return
        self.starts.append(index)
        _append(self.row["steps"], step)
        for edge in self.routes:
            if edge[1] == step and edge not in self.row["edges"]:
                self.row["edges"].append(edge)
        if step == "2.3":
            # 旧裁决缺少结构化目标。下一轮作者启动不能反推成这次也派了两侧。
            self.routes.clear()


def history(state, read=None):
    return [loop.row for loop in traces(state, read)]


def task_history(state, steps, read=None):
    """Preserve dispatch identity before step roll-up, including every seat.

    A public start timestamp joins directly to the metering/interaction rows.
    No decision payloads, job paths or raw scheduler events cross this boundary.
    """
    events = state.get("events", [])
    history_rows, routes = [], []
    for loop in traces(state, read):
        history_rows.append(loop.row)
        launches = []
        for i in loop.starts:
            event = events[i - 1]
            task = event["event"].partition(":")[2]
            if task in steps:
                launches.append(dict(task=task, at=event["at"]))
        routes.append(launches)
    return history_rows, routes


def traces(state, read=None):
    collaborative = state.get("flow") in collab.FLOWS
    assured = collab.assured(state)
    audit_batches = {b["batch_id"] for b in state.get("collab", {}).get("batches", [])
                     if b.get("origin") == "audit" and collab.identifier(b.get("batch_id"))}
    events = [(event["at"], index, event) for index, event in enumerate(state.get("events", []), 1)
              if event.get("at") and event.get("event", "").startswith(
                  ("task_started:", "human_required", "human_resolution", "seed_extension_scheduled"))]
    events.extend((d["at"], 0, d) for d in state.get("decisions", []) if d.get("at"))
    pending, blocked, opened, result = {}, set(), [], []
    wait = None
    panel_revision = None
    for _, index, entry in sorted(events, key=lambda row: row[0]):
        if not index:
            source = entry["stage"]
            # 2.3 的请求和提案只是中间交接，须等确认节点真正裁决。
            if source == "2.3.confirm":
                source = "2.3"
            action = entry["action"]
            if assured and source in ASSURANCE_GATES:
                # 3.4 的普通 review 记录只说明回归结束，场景门槛仍可能失败。
                if action != "repair":
                    continue
                pending[source] = "repair", list(collab.AUTHORS), entry
            if source in ("3.1", "3.2"):
                if action == "review":
                    blocked.add(source)
                else:
                    blocked.discard(source)
            # 回到原评审并作出新裁决，就结束这条路径。新裁决仍可能要求再次返工。
            for loop in opened:
                loop.decision(source, entry)
            opened = [loop for loop in opened if loop.gates]
            if source in REVIEWS | CHECKS and (not collaborative or source == "3.5" or
                                             (source in collab.REVIEW_GATES and collab.paired(state))):
                kind, targets = _review_targets(source, entry, blocked)
                if state.get("flow") == "hierarchical" and source == "3.5" and kind == "repair":
                    # 同一批也会供集成双方查阅。以首次真正启动的修复步骤判断是否先回派子线。
                    targets = ["2.units", *targets]
                if targets:
                    pending[source] = kind, targets, entry
                else:
                    pending.pop(source, None)
            continue

        event = entry["event"]
        if event == "human_required":
            wait = index
            continue
        if collaborative and event in ("human_resolution", "seed_extension_scheduled"):
            if entry.get("input_changed"):
                pending.clear()
                opened.clear()
            continue
        if event == "human_resolution":
            targets = ["1"] if entry.get("input_changed") else MANUAL.get(entry.get("route"))
            if targets:
                pending.clear()
                panel_revision = None
                for loop in opened:
                    loop.routes.clear()
                owner = _wait_owner(read, state.get("run_id"), wait) if read and wait else None
                if owner in REVIEWS | CHECKS | AUTHORS | {"1"} and targets[0] <= owner:
                    pending[owner] = "manual", targets, state["events"][wait - 1]
            wait = None
            continue
        if event == "seed_extension_scheduled":
            pending["3.4"] = "seeds", ["3.4"], entry
            continue

        step = _step(event.split(":", 1)[1])
        if step not in STEPS:
            continue
        if assured and step in ("3.mutants", "3.5.audit"):
            # 场景与变异通过时没有单独的决策记录，只能由已放行的下一步确认。
            source = "3.4" if step == "3.mutants" else "3.mutation"
            for loop in opened:
                loop.decision(source, dict(stage=source, at=entry["at"], action="advance"))
            opened = [loop for loop in opened if loop.gates]
        # 已决定但还在等对侧或被预算拦下的任务，直到出现启动事件才画。
        for source, (kind, targets, origin) in list(pending.items()):
            if step not in targets:
                continue
            if "2.units" in targets:
                targets = ["2.units"] if step == "2.units" else [k for k in targets if k != "2.units"]
            del pending[source]
            # 设计可先返修，验证仍在投票或补评。同一轮从首个返修启动合并至对齐开始。
            merge = source in PANELS and kind == "revise"
            loop = panel_revision if merge else None
            if loop is None:
                loop = _Loop(kind)
                result.append(loop)
                opened.append(loop)
                if merge:
                    panel_revision = loop
            loop.add(source, targets, origin)
            if loop.row.get("batch_id") in audit_batches:
                loop.row["origin"] = "audit"
        if step == "2.3":
            panel_revision = None
            # 未实际派发的作者返修只能属于本轮，不能等下一轮其他裁决启动作者再连边。
            for source in CHECKS | PANELS:
                pending.pop(source, None)
        for loop in opened:
            if loop is panel_revision and step in PANELS:
                continue
            loop.start(step, index)
    return result
