"""分层协作只公开父流程登记的模块、进度和路由，不转发子线任务包。"""
import json
import re

if __package__:
    from . import collab, infinity
else:
    import collab, infinity

STATES = ("PENDING", "RUNNING", "READY", "NEEDS_HUMAN", "COMPLETE", "PAUSED")
VERDICTS = ("PASS", "FAIL")
PROFILES = {"classic": "classic", "collab": "collab", "infinity": "collab"}
CLASSIC_STEP = re.compile(r"1|2\.(?:[126]|3\.(?:request|offer|confirm|judge))|(?:2\.[45]|3\.5)(?:\.r[123])?|3\.[1-4]|4")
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


def matches_unit(child, parent, epoch, name, revision, run, flow):
    """只信任父级分配的工作流，旧子线缺省使用 collab。"""
    source = child.get("unit_context") or {}
    return (isinstance(flow, str) and flow in PROFILES and child.get("flow") == PROFILES[flow]
            and child.get("workflow_id", child.get("flow")) == flow
            and source.get("flow", flow) == flow and revision is not None
            and child.get("run_id") == run and source.get("parent") == parent and source.get("id") == name
            and collab._number(source.get("epoch")) == epoch and collab._number(source.get("revision")) == revision)


def _known_step(flow, key):
    if flow == "classic":
        return CLASSIC_STEP.fullmatch(key)
    return key in collab.STEPS or (flow == "infinity" and (
        key in collab.ASSURANCE_STEPS or key in collab.REVIEW_STEPS or infinity.actor(key)))


def _step(value, flow):
    parts = re.split(r"[\s,+/]+", value) if isinstance(value, str) else []
    return "/".join(parts) if parts and all(_known_step(flow, k) for k in parts) else ""


def _unit(row):
    flow = row.get("flow", "collab")
    audit = row.get("audit")
    result = None
    if isinstance(audit, dict) and audit.get("verdict") in VERDICTS:
        passed, total = collab._number(audit.get("passed")), collab._number(audit.get("total"))
        if passed is not None and total is not None and passed <= total:
            result = dict(verdict=audit["verdict"], passed=passed, total=total)
    return dict(id=row["id"], flow=flow, summary=collab._text(row.get("summary")), requirements=collab._ids(row.get("requirements")),
                status=row.get("status") if row.get("status") in STATES else "PENDING",
                step=_step(row.get("step"), flow), round=collab._number(row.get("round")),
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
        if child["status"] != "RUNNING" or not matches_unit(
                child, run, epoch, unit["id"], unit["revision"], unit["run_id"], unit["flow"]):
            return
        active = [k for k, task in child["tasks"].items() if _known_step(unit["flow"], k) and task.get("status") == "RUNNING"]
        if active:
            unit.update(status="RUNNING", step="/".join(active))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass


def summary(state, read=None):
    book = state.get("hierarchy") or {}
    units, ids, routes = [], set(), []
    for row in book.get("units", []):
        key = _module(row.get("id")) if isinstance(row, dict) else ""
        flow = row.get("flow", "collab") if key else None
        if key and key not in ids and isinstance(flow, str) and flow in PROFILES:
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
                legacy=bool(state.get("run_id")) and "default_flow" not in book,
                integration_requirements=collab._ids(book.get("integration_requirements")),
                scenarios=[collab._text(v) for v in book.get("scenarios", []) if isinstance(v, str)])


def wait_message(wait, units, *, legacy=False):
    # 调度器的等待原因可能拼接子线的原始 Agent 说明。只给出公开的模块标识和处置方向。
    if legacy and wait:
        blocked = [u["id"] for u in units if u["status"] in ("NEEDS_HUMAN", "PAUSED") or u["verdict"] == "FAIL"]
        suffix = "待处理模块为 " + "、".join(blocked) if blocked else ""
        return ("历史记录只读，续跑请使用原发布版本。" + suffix)[:600]
    if wait.get("task_id") == "2.split":
        return "模块拆分暂停，请检查输入和拆分任务。"
    if wait.get("task_id") == "2.units":
        failed = [u["id"] for u in units if u["status"] == "COMPLETE" and u["verdict"] == "FAIL"]
        if failed:
            return ("子模块验收未通过，请在父级核对基线并重新拆分。待处理模块为 " + "、".join(failed))[:600]
        blocked = [u["id"] for u in units if u["status"] in ("NEEDS_HUMAN", "PAUSED")]
        if blocked:
            return ("请在父级使用 resume --unit 指定模块。待处理模块为 " + "、".join(blocked))[:600]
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
