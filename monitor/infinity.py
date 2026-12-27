"""Read-only Infinity projection. No job contracts, raw notes, file paths or logs."""
import re


_DYNAMIC = re.compile(r"2\.inf\.(e\d{1,10}\.s\d{3,12})\.(plan|w[1-6])")
_STAGE = re.compile(r"e\d{1,10}\.s\d{3,12}")
_FLAGS = {"DONE", "RUNNING", "WAITING", "PENDING", "FAILED", "RETURNED", "SKIPPED", "CANCELLED", "BLOCKED"}
_OPS = {"input", "delivery", "planning", "criteria", "rtl", "verification", "coauthor", "consult",
        "revise", "sync", "submit", "plan_review", "plan_result", "build", "verify", "regression", "challenge",
        "mutation", "diagnose", "audit", "resolve", "release", "exit_result"}


def actor(key):
    match = isinstance(key, str) and _DYNAMIC.fullmatch(key)
    return ("planner" if match[2] == "plan" else "expert") if match else None


def steps(state, base):
    if state.get("workflow_id") != "infinity":
        return base
    result = dict(base)
    for stage in state.get("infinity", {}).get("stages", []):
        for item in stage.get("members", []):
            task = item.get("task", "")
            if isinstance(task, str) and actor(task):
                result[task] = task
    return result


def _text(value, limit):
    return value[:limit] if isinstance(value, str) and value.isprintable() else ""


def _values(record):
    result = {}
    for key in ("build", "check_lint", "gate", "scenarios", "acceptance"):
        if record.get(key) in ("PASS", "FAIL", "INFRA_ERROR"):
            result[key] = record[key]
    for key in ("code", "functional", "mutants", "killed", "failures", "pairs"):
        value = record.get(key)
        if type(value) in (int, float) and 0 <= value <= (100 if key in ("code", "functional") else 10**9):
            result[key] = value
        elif key in record and value is None and key in ("code", "functional"):
            result[key] = None
    for key in ("declared_code", "declared_functional"):
        values = record.get(key)
        if isinstance(values, list):
            result[key] = sorted({v for v in values if type(v) in (int, float) and 0 <= v <= 100})[:32]
    return result


def project(state, raw, base, *, detail=False):
    """Keep a separate occurrence for every attempt. Edges show dispatch order
    and forks, not the fixed sign-off DAG, which remains available as task_graph.
    """
    if state.get("workflow_id") != "infinity" or state.get("infinity", {}).get("version") != 1:
        return None
    tasks = {n["id"]: n for n in raw}
    current = state.get("epoch", 0)
    stages, nodes, seen, tail = [], [], set(), []
    epoch = None
    for stage in state["infinity"]["stages"]:
        key = stage["id"]
        if (not _STAGE.fullmatch(key) or type(stage["epoch"]) is not int or stage["epoch"] > current
                or stage["status"] not in _FLAGS or stage["action"] not in _OPS):
            raise ValueError("无效的 Infinity 阶段")
        if epoch != stage["epoch"]:
            epoch, tail = stage["epoch"], []
        prior = epoch != current
        group = dict(id=key, name=_text(stage["title"], 32) or "规划中", action=stage["action"],
                     status=stage["status"], tasks=[], epoch=epoch, prior=prior,
                     evidence=_values(stage.get("evidence", {})))
        if type(stage.get("round")) is int and 0 < stage["round"] < 10**9:
            group["round"] = stage["round"]
        if detail:
            group.update(reason=_text(stage.get("reason"), 480), goal=_text(stage.get("goal"), 480),
                         at=_text(stage.get("at"), 48), end=_text(stage.get("end"), 48),
                         outlook=[_text(s, 64) for s in stage.get("outlook", [])[:4] if _text(s, 64)])
        stages.append(group)
        fork, branches = None, {}
        for m in stage["members"]:
            task, attempt = m["task"], m["attempt"]
            dynamic = _DYNAMIC.fullmatch(task)
            if (not dynamic and task not in base or dynamic and dynamic[1] != key
                    or type(attempt) is not int or not 0 < attempt < 10**9 or m["status"] not in _FLAGS):
                raise ValueError("无效的 Infinity 任务")
            if m["status"] in ("CANCELLED", "SKIPPED") and not m.get("start"):
                # A rejected approval may cancel the remainder of a compound
                # action. Never use an unlaunched delivery as a predecessor.
                group.setdefault("not_started", []).append(task)
                continue
            ident = f"{task}-a{attempt}"
            if ident in seen:
                raise ValueError("重复的 Infinity 任务")
            seen.add(ident)
            original = tasks.get(task, {})
            latest = not prior and original.get("attempt") == attempt
            status = m["status"]
            if status in ("RUNNING", "PENDING") and latest:
                status = original["status"]
            if status == "DONE" and m.get("outcome") in ("FAIL", "INFRA_ERROR", "REUSED"):
                status = m["outcome"]
            if task == "3.4" and group["evidence"].get("gate") == "FAIL" and status == "DONE":
                status = "FAIL"
            if task == "4" and group["evidence"].get("acceptance") == "FAIL":
                status = "FAIL"
            role = actor(task) or original.get("role", "agent")
            if role == "planner":
                title = "规划下一步"
            elif role == "expert":
                expert = stage["experts"][int(dynamic[2][1:]) - 1]
                title = _text(expert["title"], 32)
            else:
                title = ""
            # A retry attaches to its own blocked occurrence. Parallel siblings
            # share one predecessor and must all finish before the next planner.
            if role == "expert" or stage["action"] in ("coauthor", "revise") and task in ("3.1", "3.2"):
                if fork is None:
                    fork = tail
                deps = [branches[task]] if task in branches else fork
                branches[task] = ident
                tail = list(branches.values())
            else:
                deps, tail = tail, [ident]
            n = dict(id=ident, task=task, attempt=attempt, status=status, role=role, step=base.get(task, task),
                     order=len(nodes), deps=deps, occurrence=True, latest=latest, prior=prior, title=title,
                     start=_text(m.get("start"), 48))
            if detail and role == "expert":
                n["objective"] = _text(expert["objective"], 480)
                if m.get("risk") in ("high", "medium", "low"):
                    n.update(risk=m["risk"], count=m.get("count") if type(m.get("count")) is int else None)
            group["tasks"].append(ident)
            nodes.append(n)
        if not group["tasks"]:
            stages.pop()
    return dict(version=1, stages=stages, nodes=nodes) if nodes else None
