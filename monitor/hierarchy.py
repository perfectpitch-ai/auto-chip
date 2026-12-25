"""分层协作只公开父流程登记的模块、进度和路由，不转发子线任务包。"""
import json
import re

if __package__:
    from . import collab
else:
    import collab

STATES = ("PENDING", "RUNNING", "READY", "NEEDS_HUMAN", "COMPLETE", "PAUSED")
VERDICTS = ("PASS", "FAIL")
GOALS = {
    "3.1": "依据拆分方案和冻结的子模块 RTL 完成顶层连接与集成设计。",
    "3.2": "依据原始 SPEC 和集成场景，从外部接口编写黑盒验证方案和测试工程。",
    "3.5.debug": "分析顶层失败证据，判断应由集成双方修复还是回派指定子模块。",
    "3.5.audit": "核对顶层 SPEC、模块通过记录、黑盒集成场景和执行证据，逐项给出结论。",
}


def _module(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,95}", value):
        return value
    return ""


def _step(value):
    parts = re.split(r"[\s,+/]+", value) if isinstance(value, str) else []
    return "/".join(parts) if parts and all(k in collab.STEPS for k in parts) else ""


def _unit(row):
    audit = row.get("audit")
    result = None
    if isinstance(audit, dict) and audit.get("verdict") in VERDICTS:
        passed, total = collab._number(audit.get("passed")), collab._number(audit.get("total"))
        if passed is not None and total is not None and passed <= total:
            result = dict(verdict=audit["verdict"], passed=passed, total=total)
    return dict(id=row["id"], summary=collab._text(row.get("summary")), requirements=collab._ids(row.get("requirements")),
                status=row.get("status") if row.get("status") in STATES else "PENDING",
                step=_step(row.get("step")), round=collab._number(row.get("round")),
                verdict=row.get("verdict") if row.get("verdict") in VERDICTS else None,
                revision=collab._number(row.get("revision")), audit=result, issues=collab._number(row.get("issues")),
                agent_calls=collab._number(row.get("agent_calls")), run_id=collab.identifier(row.get("run_id")))


def _live_step(state, unit, read):
    # 父检查点通常在子任务完成时刷新。仅补充当前已登记子线的执行步骤，验收仍以父流程为准。
    run, epoch = collab.identifier(state.get("run_id")), collab._number(state.get("epoch"))
    if (not read or not run or epoch is None or not unit["run_id"] or unit["status"] not in ("RUNNING", "READY")
            or state.get("status") != "RUNNING" or state["tasks"].get("2.units", {}).get("status") != "RUNNING"):
        return
    try:
        raw = read(f'units/{run}/e{epoch}/{unit["id"]}/state/state.json', collab.LIVE_LIMIT + 1)
        if len(raw) > collab.LIVE_LIMIT:
            return
        child = json.loads(raw)
        if child["run_id"] != unit["run_id"] or child.get("flow") != "collab" or child["status"] != "RUNNING":
            return
        source = child["unit_context"]
        if (source["parent"] != run or source["id"] != unit["id"] or collab._number(source["epoch"]) != epoch
                or collab._number(source["revision"]) != unit["revision"]):
            return
        active = [k for k in collab.STEPS if child["tasks"].get(k, {}).get("status") == "RUNNING"]
        if active:
            unit.update(status="RUNNING", step="/".join(active))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass


def summary(state, read=None):
    book = state.get("hierarchy") or {}
    units, ids, routes = [], set(), []
    for row in book.get("units", []):
        key = _module(row.get("id")) if isinstance(row, dict) else ""
        if key and key not in ids:
            ids.add(key)
            item = _unit(row)
            _live_step(state, item, read)
            units.append(item)
    for row in book.get("routes", []):
        if not isinstance(row, dict) or row.get("route") not in ("module", "integration"):
            continue
        unit = row.get("unit", "")
        if not isinstance(unit, str) or (unit not in ids and (unit or row["route"] == "module")):
            continue
        routes.append(dict(unit=unit, route=row["route"], reason=collab._text(row.get("reason"), 1600),
                           round=collab._number(row.get("round")), issue_id=collab.identifier(row.get("issue_id")),
                           batch_id=collab.identifier(row.get("batch_id")),
                           difficulty=row.get("difficulty") if row.get("difficulty") in ("simple", "complex") else None))
    return dict(top=_module(book.get("top")), units=units, routes=routes,
                integration_requirements=collab._ids(book.get("integration_requirements")),
                scenarios=[collab._text(v) for v in book.get("scenarios", []) if isinstance(v, str)])


def wait_message(wait, units):
    # 调度器的等待原因可能拼接子线的原始 Agent 说明。只给出公开的模块标识和处置方向。
    if wait.get("task_id") == "2.split":
        return "模块拆分暂停，请检查输入和拆分任务。"
    if wait.get("task_id") == "2.units":
        blocked = [u["id"] for u in units if u["status"] in ("NEEDS_HUMAN", "PAUSED") or u["verdict"] == "FAIL"]
        if blocked:
            return ("子模块等待处理，请使用 resume --unit 指定模块。待处理模块为 " + "、".join(blocked))[:600]
        return "子模块调度暂停，请检查调用额度和任务状态。"
    return str(wait.get("reason", ""))[:600]


def progress(step, status, units):
    if status == "WAITING":
        text = "等待人工处理"
    elif step == "2.split":
        text = {"DONE": f"已拆分 {len(units)} 个子模块", "RUNNING": "按 SPEC 拆分模块"}.get(status, "待拆分模块")
    elif units:
        passed = sum(u["status"] == "COMPLETE" and u["verdict"] == "PASS" for u in units)
        waiting = sum(u["status"] == "NEEDS_HUMAN" for u in units)
        active = sum(u["status"] == "RUNNING" for u in units)
        text = f"通过 {passed}/{len(units)}"
        if waiting:
            text += f" · {waiting} 项待处理"
        elif active:
            text += f" · {active} 项运行中"
    else:
        text = "等待模块拆分"
    return dict(summary=text, detail=collab.GOALS[step])
