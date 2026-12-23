"""从裁决和实际启动事件还原回路。失效传播也会增大 attempt，不能据此计轮。"""
import hashlib
import json
import re


ROUTES = {"design": "3.1", "verification": "3.2", "revise_design_plan": "2.1",
          "revise_verification_plan": "2.2", "revise_interface": "2.3"}
MANUAL = {"replan-design": "2.1", "replan-verification": "2.2", "replan-interface": "2.3",
          "repair-design": "3.1", "repair-verification": "3.2", "retest": "3.3"}
REVIEWS = {"2.4", "2.5", "3.5"}
PAIRS = ({"2.1", "2.2"}, {"2.4", "2.5"}, {"3.1", "3.2"})
STEPS = {"1", "2.3", "3.3", "3.4", "3.5", "4"}.union(*PAIRS)


def _step(task):
    return ".".join(task.split(".")[:2])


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


def _review_targets(entry, blocked):
    source, action = entry["stage"], entry["action"]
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


def history(state, read=None):
    events = [(event["at"], index, event) for index, event in enumerate(state.get("events", []), 1)
              if event.get("at") and event.get("event", "").startswith(
                  ("task_started:", "human_required", "human_resolution", "seed_extension_scheduled"))]
    events.extend((d["at"], 0, d) for d in state.get("decisions", []) if d.get("at"))
    pending, blocked, opened, result = {}, set(), [], []
    wait = None
    for _, index, entry in sorted(events, key=lambda row: row[0]):
        if not index:
            source = entry["stage"]
            action = entry["action"]
            if source in ("3.1", "3.2"):
                if action == "review":
                    blocked.add(source)
                else:
                    blocked.discard(source)
            # 回到原评审并作出新裁决，就结束这条路径。新裁决仍可能要求再次返工。
            for loop, gates, _ in opened:
                gates.discard(source)
                loop["closed"] = not gates
            opened = [item for item in opened if item[1]]
            if source in REVIEWS:
                kind, targets = _review_targets(entry, blocked)
                if targets:
                    pending[source] = kind, targets
                else:
                    pending.pop(source, None)
            continue

        event = entry["event"]
        if event == "human_required":
            wait = index
            continue
        if event == "human_resolution":
            target = "1" if entry.get("input_changed") else MANUAL.get(entry.get("route"))
            if target:
                pending.clear()
                owner = _wait_owner(read, state.get("run_id"), wait) if read and wait else None
                if (owner in REVIEWS or owner == "1") and target <= owner:
                    pending[owner] = "manual", [target]
            wait = None
            continue
        if event == "seed_extension_scheduled":
            pending["3.4"] = "seeds", ["3.4"]
            continue

        step = _step(event.split(":", 1)[1])
        if step not in STEPS:
            continue
        # 已决定但还在等对侧或被预算拦下的任务，直到出现启动事件才画。
        kind = next((kind for kind, targets in pending.values() if step in targets), None)
        if kind:
            # 两侧方案评审可能先后提出修改，调度器合并派发，按一次回退显示。
            gates = {s for s, (k, targets) in pending.items()
                     if k == kind and (step in targets or k == "revise")}
            routes = [[s, t] for s in sorted(gates) for t in pending.pop(s)[1]]
            loop = dict(kind=kind, edges=[], steps=[], closed=False)
            result.append(loop)
            opened.append((loop, gates, routes))
        for loop, _, routes in opened:
            _append(loop["steps"], step)
            for edge in routes:
                if edge[1] == step and edge not in loop["edges"]:
                    loop["edges"].append(edge)
    return result
