"""协作流程的公开视图。只取共享的留言、就绪状态、已广播的批次与功能点审查记录。"""
import hashlib
import json
import re

FLOWS = ("collab", "hierarchical")
REPORT_STEPS = {"3.report.design": "设计报告", "3.report.verification": "验证报告"}
UNIT_STEPS = {"2.split": "模块拆分", "2.units": "子模块协作"}
ASSURANCE_STEPS = {"2.criteria": "必测场景", "3.mutants": "变异方案", "3.mutation": "变异测试"}
STEPS = {
    "1": "统一输入检查", "3.1": "设计 Agent", "3.2": "验证 Agent", "3.sync": "双方 Ready",
    "3.3": "构建与自检", "3.4": "仿真与回归", "3.5.debug": "Debug Agent",
    "3.5.audit": "独立功能点审查", "3.5": "结果裁决", "4": "验收交付",
}
AUTHORS = {"3.1": "design", "3.2": "verification"}
REVIEWERS = {"gpt": "GPT", "gemini": "Gemini"}
REVIEW_GATES = {"3.plan": "方案评审", "3.exit": "出口一致性校验"}
REVIEW_SEATS = {f"{gate}.{name}": name for gate in REVIEW_GATES for name in REVIEWERS}
REVIEW_STEPS = {key: REVIEWERS[name] + (" 评审" if key.startswith("3.plan.") else " 校验")
                for key, name in REVIEW_SEATS.items()}
REVIEW_STEPS.update(REVIEW_GATES)
GOALS = {
    "2.criteria": "按批准的原文范围冻结必测场景，明确激励、判据和高风险变异目标。",
    "3.mutants": "对照本轮场景与验证映射，选择可独立复现的 RTL 变异，覆盖评审要求的实测反例。",
    "3.mutation": "逐项对变异版 RTL 重跑验证，核对对应检查器是否检出错误。",
    "2.split": "依据 SPEC 拆分子模块，明确各模块的工作流、接口、需求和顶层集成场景。",
    "2.units": "并行调度各子模块的设计、验证和审查，全部通过后交给顶层集成。",
    "3.1": "根据 SPEC 和双方留言编写或修订设计方案与 RTL，说明本轮进展并提交 Ready 状态。",
    "3.2": "根据 SPEC 和双方留言编写或修订验证方案、矩阵与 TB，说明本轮进展并提交 Ready 状态。",
    "3.sync": "交换双方留言。双方均 Ready 后进入构建，否则将意见传给双方继续协作。",
    "3.5.debug": "独立只读分析失败证据，归纳根因和建议处理侧，提交一批待修复问题。",
    "3.5.audit": "仿真达标后，独立对照 SPEC 逐项核查设计方案、RTL、验证方案、TB 和执行证据。",
    "3.5": "调度器核对验收条件。通过后冻结本轮版本，否则把同一批问题发给两位作者。",
    **{key: ("独立对照 SPEC，检查设计与验证方案是否一致、完整。" if key.startswith("3.plan.")
             else "独立检查功能实现与验证证据是否一致，判断是否满足交付条件。") for key in REVIEW_SEATS},
    **{key: f"核对 GPT 的{title}报告，保留全部问题。通过后才能继续。"
       for key, title in REVIEW_GATES.items()},
}
OUTPUTS = {"contracts/module-plan.json": "模块拆分方案",
           "contracts/criteria.json": "必测场景清单",
           "contracts/scenario-map.json": "场景与检查映射",
           "contracts/mutants.json": "变异测试方案",
           "contracts/integration-tests.json": "集成场景与检查映射",
           "integration/routing.json": "集成问题修复去向",
           "contracts/design-sync.json": "设计侧留言与 Ready 状态",
           "contracts/verification-sync.json": "验证侧留言与 Ready 状态",
           "contracts/debug-batch.json": "根因分析与问题批次",
           "contracts/spec-audit.json": "独立功能点审查结论",
           **{f"contracts/{key}.json": REVIEW_STEPS[key] + "报告" for key in REVIEW_SEATS}}
LIVE_LIMIT = 4 * 1024 * 1024
OPERATIONS = {"send", "put", "confirm", "claim", "release", "submit", "verify", "reopen"}
POOL_STATES = {"open", "claimed", "pending_verification", "verified", "reopened"}
SOURCE_REF = r"[^#\\\x00-\x1f]+\.(?i:sv|svh|v|vh|vhd|vhdl|py|cc|cpp|c|h)"
AUDIT_REFS = {
    "spec_ref": r"sources/(?:BlockSPEC|Block需求|设计约束|验证约束)\.md",
    "design_ref": r"docs/(?:详细设计方案|设计报告)\.md", "verification_ref": r"docs/(?:验证方案|验证报告)\.md",
    "rtl_ref": "engineering/design/" + SOURCE_REF,
    "stimulus_ref": "engineering/verification/" + SOURCE_REF,
    "tb_ref": "engineering/verification/" + SOURCE_REF,
    "evidence_ref": (r"evidence/(?:regression\.json|raw/3\.4-a[1-9]\d*/[A-Za-z0-9_.-]+/"
                     r"vcs/simulate\.log)"),
}


def reviewers(state):
    """新协作默认只派 GPT。按检查点的任务判断历史双席，不能从缺失的回执推断已通过。"""
    tasks = state.get("tasks", {})
    if any(gate + ".gemini" in tasks for gate in REVIEW_GATES):
        return tuple(REVIEWERS)
    return ("gpt",)


def paired(state):
    if state.get("flow") != "collab":
        return False
    if state.get("tasks") or state.get("run_id"):
        tasks = state.get("tasks", {})
        return all(gate in tasks and all(f"{gate}.{name}" in tasks for name in reviewers(state))
                   for gate in (("3.exit",) if state.get("workflow_id") == "collab-direct" else REVIEW_GATES))
    return state.get("paired_reviews") is True


def assured(state):
    if state.get("run_id") or state.get("tasks"):
        return state.get("flow") == "collab" and ASSURANCE_STEPS.keys() <= state.get("tasks", {}).keys()
    return paired(state)


def goal(state, key, default=None):
    if state.get("workflow_id") == "collab-direct":
        if key in REPORT_STEPS:
            return "依据冻结工程和实测证据编写" + REPORT_STEPS[key] + "。"
        if key in ("3.1", "3.2", "3.sync", "3.5.audit"):
            return GOALS[key].replace("设计方案与 ", "").replace("验证方案、", "").replace("设计方案", "设计报告").replace("验证方案", "验证报告")
    if paired(state):
        if key == "3.sync":
            return "交换双方留言。双方均 Ready 后进入方案评审，否则继续协作。"
        if key == "3.5":
            names = " 和 ".join(REVIEWERS[k] for k in reviewers(state))
            return f"核对仿真结果与功能点审查。达标后交给 {names} 进行出口一致性校验。"
        if key in REVIEW_GATES and len(reviewers(state)) == 2:
            return f"汇总 GPT 和 Gemini 的{REVIEW_GATES[key]}意见，保留全部问题。双方都通过才能继续。"
    return GOALS.get(key, default)


def steps(state):
    # 未启动时显示新版流程。历史检查点只展示当时实际存在的分支。
    keys = list(STEPS)
    if state.get("flow") == "hierarchical":
        keys[1:1] = UNIT_STEPS
    if paired(state):
        for gate, before in (("3.plan", "3.3"), ("3.exit", "4")):
            if gate == "3.plan" and state.get("workflow_id") == "collab-direct":
                continue
            pos = keys.index(before)
            keys[pos:pos] = [*(f"{gate}.{name}" for name in reviewers(state)), gate]
    if assured(state):
        keys.insert(1, "2.criteria")
        pos = keys.index("3.4") + 1
        keys[pos:pos] = ["3.mutants", "3.mutation"]
    if state.get("workflow_id") == "collab-direct":
        pos = keys.index("3.5.debug")
        keys[pos:pos] = REPORT_STEPS
    if (state.get("run_id") or state.get("tasks")) and "3.5.audit" not in state.get("tasks", {}):
        keys.remove("3.5.audit")
    return keys


def identifier(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", value):
        return value


def _number(value, default=None):
    return value if type(value) is int and 0 <= value < 2**53 else default


def _text(value, size=2000):
    return value[:size] if isinstance(value, str) else ""


def _sides(value):
    return [side for side in AUTHORS.values() if isinstance(value, list) and side in value]


def _ids(value):
    return [v for v in value if identifier(v)] if isinstance(value, list) else []


def _audit_id(value):
    if identifier(value) and ":" not in value:
        return value


def model_name(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,191}", value):
        return value


def _nonblocking(item, stage):
    if not isinstance(item, dict):
        return False
    classification = item.get("severity"), item.get("category")
    if (classification == ("P2", "enhancement") and item.get("disposition") == "advisory"
            and "scenario_id" in item and item["scenario_id"] is None):
        return True
    if not re.fullmatch(r"SC-[0-9]{3,6}", _text(item.get("scenario_id"))):
        return False
    if classification == ("P2", "enhancement"):
        return item.get("disposition", "advisory") == "advisory"
    return (stage == "plan" and classification == ("P1", "empirical")
            and item.get("disposition", "required") == "required")


def _classification(item):
    # 待实测反例必须验证。只有已确认的改进建议可免修，旧版无分级的问题仍按必修呈现。
    advisory = item.get("category") == "enhancement" and _nonblocking(item, "exit")
    result = {"disposition": "advisory" if advisory else "required"}
    if item.get("severity") in ("P0", "P1", "P2"):
        result["severity"] = item["severity"]
    if item.get("category") in ("spec_conflict", "missing_function", "missing_check",
                                "unexecutable", "empirical", "enhancement"):
        result["category"] = item["category"]
    if re.fullmatch(r"SC-[0-9]{3,6}", _text(item.get("scenario_id"))):
        result["scenario_id"] = item["scenario_id"]
    return result


def _report_nonblocking(item, stage, name, issues):
    if _nonblocking(item, stage):
        return True
    # 原始回执没有调度器分级。仅当汇总中逐字段匹配同一席的建议时，允许它没有对应场景。
    return (isinstance(item, dict) and "disposition" not in item and item.get("scenario_id") is None
            and dict(item, reviewer=name, disposition="advisory") in issues)


def repair_count(record):
    return sum(i["disposition"] == "required" and i.get("category") != "empirical" for i in record["issues"])


def review_status(state):
    """方案、功能点和出口共用评审轮次。历史运行没有轮次上限时不补算。"""
    if state.get("flow") != "collab" or state.get("unit_context"):
        return None
    book = state.get("collab", {})
    rounds = book.get("review_rounds")
    wait = state.get("wait") or {}
    stopped = state.get("status") == "NEEDS_HUMAN" and wait.get("category") == "review_limit"
    if not stopped and state.get("status") != "NOT_STARTED" and not isinstance(rounds, list):
        return None
    count = len(rounds) if isinstance(rounds, list) else 0
    config = (state if state.get("status") == "NOT_STARTED" else
              state.get("baseline", {}).get("configs", {}).get("workflow", {}))
    limit = min(_number(config.get("max_review_rounds")) or 3, 3)
    if not stopped:
        return dict(round=count, limit=limit)
    # 同一停点的轮询、跨标签页、重载均用同一通知标识。浏览器不保存等待原因或项目名。
    key = [state.get("run_id"), wait.get("at"), wait.get("task_id"), book.get("round")]
    stop_id = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return dict(round=_number(wait.get("review_round")) or count, limit=min(_number(wait.get("review_limit")) or limit, 3),
                stop_id=stop_id)


def reviews(state):
    """仅展示汇总后可反馈的内容。原始证据、输入指纹和模型审计明细不出检查点。"""
    records = []
    required = reviewers(state)
    for row in state.get("collab", {}).get("reviews", []):
        if not isinstance(row, dict) or row.get("stage") not in ("plan", "exit"):
            continue
        rnd, reports, models = _number(row.get("round")), row.get("reports"), row.get("models")
        if not rnd or not isinstance(reports, dict) or not isinstance(row.get("issues"), list):
            continue
        if set(reports) != set(required):
            continue
        public, issues = {}, []
        for name in required:
            report = reports.get(name)
            if (not isinstance(report, dict) or report.get("task_id") != f'3.{row["stage"]}.{name}'
                    or not _number(report.get("attempt")) or report.get("verdict") not in ("PASS", "FAIL")):
                break
            public[name] = dict(attempt=report["attempt"], verdict=report["verdict"],
                                model=model_name(models.get(name)) if isinstance(models, dict) else None)
        if len(public) != len(required):
            continue
        for item in row["issues"]:
            if not isinstance(item, dict) or item.get("reviewer") not in required:
                continue
            hint = item.get("suggested_side")
            issues.append(dict(reviewer=item["reviewer"], requirement_id=_audit_id(item.get("requirement_id")),
                               check_ids=_ids(item.get("check_ids")), problem=_text(item.get("problem"), 1200),
                               action=_text(item.get("action"), 800), **_classification(item),
                               suggested_side=hint if hint in ("design", "verification", "both") else "unknown"))
        # 旧记录没有分级，任何问题都阻塞。该运行的所有评审都需通过。
        passed = (row.get("verdict") == "PASS" and len(issues) == len(row["issues"])
                  and all(_nonblocking(i, row["stage"]) for i in row["issues"])
                  and all(r["verdict"] == "PASS" and isinstance(reports[k].get("issues", []), list)
                          and all(_report_nonblocking(i, row["stage"], k, row["issues"])
                                  for i in reports[k].get("issues", []))
                          for k, r in public.items()))
        records.append(dict(stage=row["stage"], round=rnd, verdict="PASS" if passed else "FAIL",
                            reports=public, issues=issues))
    return records


def assurance(state):
    """仅返回已汇总的门槛结果和问题数，不公开变异代码或原始失败日志。"""
    return [dict(round=row["round"], stage=row["stage"], passed=row["passed"], failures=len(row["failures"]))
            for row in state.get("collab", {}).get("assurance", [])
            if isinstance(row, dict) and _number(row.get("round")) and row.get("stage") in ("scenarios", "mutation")
            and type(row.get("passed")) is bool and isinstance(row.get("failures"), list)]


def mutation_summary(state):
    task = state.get("tasks", {}).get("3.mutation", {})
    result = task.get("result")
    if task.get("status") not in ("DONE", "WAITING") or not isinstance(result, dict):
        return None
    rows = result.get("results")
    if not isinstance(rows, list) or not rows:
        return None
    counts = dict.fromkeys(("KILLED", "SURVIVED", "INVALID", "ERROR"), 0)
    ids, missed = set(), []
    for row in rows:
        if not isinstance(row, dict) or not _audit_id(row.get("id")) or row["id"] in ids:
            return None
        status = row.get("status")
        if status not in tuple(counts):
            return None
        ids.add(row["id"])
        counts[status] += 1
        if status == "SURVIVED":
            missed.append(row["id"])
    return dict(total=len(rows), detected=counts["KILLED"], missed=missed, invalid=counts["INVALID"],
                errors=counts["ERROR"])


def review_progress(state, key, status):
    task = state["tasks"].get(key, {})
    verdict = model = None
    if key in REVIEW_SEATS:
        text = {"DONE": "已提交", "READY": "待执行", "RUNNING": "独立核对中"}.get(status, "待核对")
        if status in ("DONE", "FAIL"):
            if task.get("verdict") in ("PASS", "FAIL"):
                verdict = task["verdict"]
                text = "通过" if verdict == "PASS" else "未通过"
            audit = (task.get("record") or {}).get("model_audit") or {}
            if (isinstance(audit, dict) and audit.get("status") == "confirmed"
                    and audit.get("source") in ("gateway_https_responses", "gateway_https_chat_completions")
                    and not audit.get("error") and _number(audit.get("requests"))
                    and audit["requests"] == _number(audit.get("completed"))
                    and audit.get("actual_model") == audit.get("expected_model")):
                model = model_name(audit.get("actual_model"))
    else:
        seats = {name: state["tasks"].get(f"{key}.{name}", {}) for name in reviewers(state)}
        count = sum(t.get("status") == "DONE" for t in seats.values())
        text = f"已收报告 {count}/{len(seats)}"
        if status in ("DONE", "FAIL", "WAITING"):
            current = next((r for r in reversed(reviews(state)) if key == "3." + r["stage"]
                            and r["round"] == state["collab"].get("round", 1)
                            and all(r["reports"][k]["attempt"] == t.get("attempt") for k, t in seats.items())), None)
            if current:
                if current["verdict"] == "FAIL":
                    count = repair_count(current)
                    verdict, text = "FAIL", f'未通过 · {count} 项必修' if count else "未通过"
                elif status == "DONE" and task.get("verdict") == "PASS" and all(
                        t.get("status") == "DONE" and t.get("verdict") == "PASS" for t in seats.values()):
                    verdict, text = "PASS", "双方通过" if len(seats) == 2 else "GPT 通过"
    if status == "WAITING":
        text = "等待人工处理"
    return dict(summary=text, detail=goal(state, key) + (f" 实际模型 {model}" if model else ""),
                verdict=verdict, model=model)


def _reference(field, value):
    # 引用仅作定位，不据此打开文件。禁止绝对路径、隐藏文件、上级目录及未授权的证据类型。
    if (isinstance(value, str) and len(value) <= 512
            and re.fullmatch(AUDIT_REFS[field] + r"#L[1-9][0-9]{0,9}", value)
            and all(part and not part.startswith(".") for part in value.partition("#")[0].split("/"))):
        return value
    return ""


def _point(row):
    if not isinstance(row, dict) or row.get("verdict") not in ("PASS", "FAIL"):
        return None
    key, requirement = _audit_id(row.get("id")), _audit_id(row.get("requirement_id"))
    if not key or not requirement:
        return None
    hint = row.get("suggested_side")
    suggestion = _text(row.get("suggestion"), 800).strip()
    return dict(id=key, requirement_id=requirement, behavior=_text(row.get("behavior"), 800),
                check_ids=_ids(row.get("check_ids")), verdict=row["verdict"], reason=_text(row.get("reason"), 1600),
                **({"suggestion": suggestion} if suggestion else {}),
                suggested_side=hint if hint in ("design", "verification", "both") else "unknown",
                **{key: _reference(key, row.get(key)) for key in AUDIT_REFS})


def audits(state, *, attempt=None):
    records = []
    for row in state.get("collab", {}).get("audits", []):
        if not isinstance(row, dict) or row.get("verdict") not in ("PASS", "FAIL"):
            continue
        rnd, version = _number(row.get("round")), _number(row.get("attempt"))
        if attempt is not None and version != attempt:
            continue
        points = row.get("points")
        if not (rnd and version and isinstance(points, list) and points):
            continue
        public = [_point(p) for p in points]
        if None not in public:  # 不隐去异常条目后以缩小的分母展示通过数。
            records.append(dict(round=rnd, attempt=version, verdict=row["verdict"], points=public,
                                batch_id=identifier(row.get("batch_id"))))
    return records


def current_audit(state):
    task = state["tasks"].get("3.5.audit", {})
    if task.get("status") == "DONE" and _number(task.get("attempt")):
        records = audits(state, attempt=task["attempt"])
        return records[-1] if records else None


def audit_result(record):
    failures = sum(p["verdict"] == "FAIL" for p in record["points"])
    total = len(record["points"])
    return f"审查通过 · {total} 个功能点" if record["verdict"] == "PASS" else f"审查未通过 · {failures}/{total} 项失败"


def audit_issue(row):
    if row.get("origin") == "audit":
        return dict(origin="audit", point_id=_audit_id(row.get("point_id")),
                    requirement_id=_audit_id(row.get("requirement_id")))
    return {}


def _live(state, read, sequence):
    """两位作者的中间进度可先于收件。已结束或其他运行、轮次的临时记录均不能覆盖检查点。"""
    if (not read or state.get("status") != "RUNNING" or
            not any(state["tasks"].get(key, {}).get("status") == "RUNNING" for key in AUTHORS)):
        return None
    book = state.get("collab", {})
    try:
        raw = read(f'runs/{state["run_id"]}/collab/live.json', LIVE_LIMIT + 1)
        if len(raw) > LIVE_LIMIT:
            return None
        live = json.loads(raw)
        if "checksum" in live:
            checksum = live.pop("checksum")
            encoded = json.dumps(live, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
            if hashlib.sha256(encoded).hexdigest() != checksum:
                return None
        workspace = live["workspace"]
        batch = book.get("active_batch") or None
        if (live["run_id"] == state["run_id"] and _number(live["epoch"]) == state["epoch"]
                and _number(live["round"]) == book["round"] and live["batch_id"] == batch
                and _number(workspace.get("round", live["round"])) == book["round"]
                and workspace.get("batch_id", batch) == batch
                and _number(workspace.get("seq"), -1) >= sequence
                and all(isinstance(workspace.get(k), list) for k in ("events", "pool", "blocked"))
                and isinstance(workspace.get("board"), dict)):
            return workspace
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        pass
    return None


def workspace(state, read):
    """只返回协作双方可见内容。省略运行时身份、请求去重信息及原始证据引用。"""
    book = state.get("collab", {})
    saved = book.get("workspace") or {}
    newer = _live(state, read, _number(saved.get("seq"), 0))
    snapshot = newer or saved
    seq = _number(snapshot.get("seq"), 0)
    events, board, pool = [], {}, []
    for item in snapshot.get("events", []):
        if not isinstance(item, dict):
            continue
        op, side = _text(item.get("op"), 20), item.get("side")
        n = _number(item.get("seq"))
        if op not in OPERATIONS or side not in ("design", "verification", "system") or not n or n > seq:
            continue
        event = dict(seq=n, op=op, side=side, at=_text(item.get("at"), 48), round=_number(item.get("round")),
                     batch_id=identifier(item.get("batch_id")), issue_id=identifier(item.get("issue_id")))
        if op in ("put", "send"):
            event["text"] = _text(item.get("text"))
        if op in ("put", "confirm"):
            event.update(key=_text(item.get("key"), 96), version=_number(item.get("version")))
        events.append(event)
    for key, row in snapshot.get("board", {}).items():
        if (not isinstance(row, dict) or not isinstance(key, str) or not 1 <= len(key) <= 96
                or key in ("__proto__", "prototype", "constructor")):
            continue
        author = row.get("author")
        board[key] = dict(key=key, text=_text(row.get("text")), version=_number(row.get("version")),
                          author=author if author in AUTHORS.values() else None,
                          confirmed=_sides(row.get("confirmed")), updated_at=_text(row.get("updated_at"), 48))
    for item in snapshot.get("pool", []):
        if not isinstance(item, dict):
            continue
        batch, issue = identifier(item.get("batch_id")), identifier(item.get("issue_id"))
        status, hint = _text(item.get("status"), 32), item.get("suggested_side")
        if not batch or not issue or status not in POOL_STATES:
            continue
        pool.append(dict(batch_id=batch, issue_id=issue, root_cause=_text(item.get("root_cause"), 1600),
                         ledger_ids=_ids(item.get("ledger_ids")) or [issue], check_ids=_ids(item.get("check_ids")),
                         suggested_side=hint if hint in ("design", "verification", "both") else "unknown",
                         owners=_sides(item.get("owners")), status=status, **audit_issue(item)))
    return dict(seq=seq, live=newer is not None, round=_number(snapshot.get("round"), book.get("round", 1)),
                batch_id=identifier(snapshot.get("batch_id")), events=events, board=board, pool=pool,
                blocked=[_text(v) for v in snapshot.get("blocked", []) if isinstance(v, str)])


def exchange(item):
    """只取公开留言与回复，不转发原始任务包或私有说明。"""
    result = dict(round=item.get("round"), batch_id=identifier(item.get("batch_id")))
    if item.get("blocked"):
        result["blocked"] = [_text(v) for v in item["blocked"] if isinstance(v, str)]
    for side in AUTHORS.values():
        note = item.get(side, {})
        text = note.get("message")
        actions = [dict(issue_id=row["issue_id"], action=row["action"], reason=row["reason"][:2000])
                   for row in note.get("actions", []) if identifier(row.get("issue_id"))
                   and row.get("action") in ("fix", "no_change", "discuss") and isinstance(row.get("reason"), str)]
        result[side] = dict(ready=note.get("ready") is True, actions=actions,
                            message=text[:8000] if isinstance(text, str) else "")
    return result


def summary(state, read=None):
    book = state.get("collab", {})
    messages = [exchange(item) for item in book.get("messages", [])]
    batches = []
    for batch in book.get("batches", []):
        key = identifier(batch.get("batch_id"))
        if not key:
            continue
        issues = []
        for issue in batch.get("issues", []):
            if not identifier(issue.get("issue_id")):
                continue
            ledger = issue.get("ledger_ids") or [issue["issue_id"]]
            hint = issue.get("suggested_side")
            issues.append(dict(issue_id=issue["issue_id"], root_cause=_text(issue.get("root_cause"), 1600),
                               check_ids=_ids(issue.get("check_ids")), ledger_ids=_ids(ledger),
                               suggested_side=hint if hint in ("design", "verification", "both") else "unknown",
                               **audit_issue(issue)))
        batches.append(dict(batch_id=key, issues=issues,
                            deferred=[v for v in batch.get("deferred", []) if identifier(v)]))
        if batch.get("origin") == "audit":
            batches[-1]["origin"] = "audit"
    return dict(round=book.get("round", 1), messages=messages, batches=batches,
                audits=audits(state), workspace=workspace(state, read),
                **({"assurance": assurance(state)} if assured(state) else {}),
                review_status=review_status(state), **({"reviews": reviews(state)} if paired(state) else {}))


def progress(state, key, status, space=None):
    book = state.get("collab", {})
    messages = book.get("messages", [])
    last = messages[-1] if messages else {}
    current = book.get("round", 1)
    task = state["tasks"].get(key, {})
    if key in REVIEW_STEPS:
        return review_progress(state, key, status)
    detail = goal(state, key)
    if status == "WAITING":
        text = "等待人工处理"
    elif key in REPORT_STEPS:
        text = {"DONE": "报告已提交", "RUNNING": "核对实测证据", "SKIPPED": "验证未通过"}.get(status, "验证通过后编写报告")
    elif key in ASSURANCE_STEPS:
        text = {"2.criteria": "核对条款与判据", "3.mutants": "设计变异反例", "3.mutation": "检查错误检出能力"}[key]
        if status == "DONE":
            text = {"2.criteria": "已冻结必测场景", "3.mutants": "已提交变异方案", "3.mutation": "已执行"}[key]
        elif status == "SKIPPED":
            text = "未满足执行条件"
        if key == "3.mutation":
            result = mutation_summary(state)
            if result:
                text = f'检出 {result["detected"]}/{result["total"]}'
                detail += (f' 漏检 {len(result["missed"])} 项，无效 {result["invalid"]} 项，'
                           f'执行异常 {result["errors"]} 项。')
                if result["detected"] != result["total"]:
                    return dict(summary=text, detail=detail, verdict="FAIL")
    elif key in AUTHORS:
        label = "设计方案与 RTL" if key == "3.1" else "验证方案与 TB"
        if state.get("workflow_id") == "collab-direct":
            label = "实现 RTL" if key == "3.1" else "实现 TB 与验收矩阵"
        received = task.get("pool_ids", task.get("issue_ids", []))
        pool = [i for i in (space or {}).get("pool", []) if i["batch_id"] == task.get("repair_origin")]
        owned = sum(AUTHORS[key] in item["owners"] for item in pool)
        if pool:
            label = f"已认领 {owned}/{len(pool)} 项"
        elif received:
            label = f"收到 {len(received)} 项"
        if status == "DONE":
            # 未经同步的当轮留言不能提前展示，也不能沿用上一轮 Ready。
            note = last.get(AUTHORS[key], {}) if last.get("round") == current else {}
            label = ("Ready" if note.get("ready") else "继续协商") if note else "已提交，待同步"
            if note.get("ready"):
                actions = {item.get("action") for item in note.get("actions", [])}
                if pool:
                    label = f"认领 {owned} 项 · Ready" if owned else "无需改动 · Ready"
                elif actions == {"no_change"}:
                    label = "无需改动 · Ready"
                elif "fix" in actions:
                    label = "已修复 · Ready"
                else:
                    label = "RTL · Ready" if key == "3.1" else "TB · Ready"
        text = f"第 {current} 轮 · {label}"
    elif key == "3.sync":
        if status == "DONE":
            text = f"第 {current} 轮已同步 · " + ("进入方案评审" if "3.plan" in state["tasks"] else "进入构建")
        elif status == "RUNNING":
            text = "正在核对双方 Ready"
        else:
            submitted = sum(state["tasks"].get(t, {}).get("status") == "DONE" for t in AUTHORS)
            text = f"第 {current} 轮 · 已提交 {submitted}/2"
    elif key == "3.5.debug":
        skip = "环境异常，等待处理" if task.get("gate", {}).get("infra_error") else "仿真达标，无需查因"
        text = {"SKIPPED": skip, "RUNNING": "只读分析失败证据",
                "DONE": "已提交根因分析", "READY": "失败待查因"}.get(status, "仅失败时调用")
    elif key == "3.5.audit":
        text = {"SKIPPED": "未满足审查条件", "RUNNING": "逐项核对 SPEC 与证据",
                "DONE": "已提交，待裁决", "READY": "仿真达标，待审查"}.get(status, "仿真达标后审查")
        record = current_audit(state)
        if record:
            text = audit_result(record)
    else:
        text = {"DONE": "验收门槛已满足", "RUNNING": "核对结果与证据", "READY": "待程序裁决"}.get(
            status, "通过交付，失败按批返修")
        if paired(state):
            text = {"DONE": "达标 · 进入出口校验", "PENDING": "达标后进入出口校验"}.get(status, text)
    return dict(summary=text, detail=detail)
