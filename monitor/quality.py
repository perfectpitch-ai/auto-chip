"""质量与收敛。仅读取本次矩阵、调度器裁决及交付见证，不返回原票或原始日志。"""
import hashlib
import json
import re

if __package__:
    from . import collab, metrics, verification
    from .interactions import ERRORS, SYMPTOMS
else:
    import collab
    import metrics
    import verification
    from interactions import ERRORS, SYMPTOMS


VERDICTS = {
    "ready": "通过", "approve": "通过", "verification": "验证修复", "design": "设计修复",
    "revise_design_plan": "修订设计方案", "revise_verification_plan": "修订验证方案",
    "revise_interface": "修订接口", "inconclusive": "证据不足", "input": "修改输入", "human": "人工处理",
}
SOURCES = {"requirements", "spec", "design_constraints", "verification_constraints"}
ISSUE_STATUSES = {"disputed", "confirmed", "rejected", "verified", "awaiting_evidence"}


def _id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value) else None


def _percent(value):
    return value if type(value) in (float, int) and 0 <= value <= 100 else None


def _witnesses(state, read, wanted, pairs):
    """仅保留冻结清单内的正见证。同一组合内的重复记录不能累加为多次采样。"""
    acc = state.get("acceptance", {})
    run = state.get("run_id")
    snapshot = acc.get("approved_snapshot")
    if not (_id(run) and snapshot and wanted and acc.get("run_id") == run
            and state.get("status") == "COMPLETE" and (state.get("approved_snapshot") or {}).get("hash") == snapshot):
        return None
    try:
        base = "delivery/" + run + "/"
        manifest = json.loads(read(base + "manifest.json", 4 * 1024 * 1024))
        if manifest["run_id"] != run or manifest["approved_snapshot"] != snapshot:
            return None
        digest = manifest["files"]["witnesses.json"]
        data = read(base + "witnesses.json", 16 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != digest:
            return None
        records = json.loads(data)
        if not isinstance(records, list):
            return None
        combinations = {(None, None) if p is None else p for p in pairs}
        seen, by_requirement = set(), {}
        for row in records:
            config, seed = row.get("config"), row.get("seed")
            if (config, seed) not in combinations or (seed is not None and type(seed) is not int):
                continue
            for item in row["observations"]:
                req, check, count = item["requirement"], item["check"], item["count"]
                key = (config, seed, req, check)
                if (req, check) not in wanted or type(count) is not int or count <= 0 or key in seen:
                    continue
                seen.add(key)
                by_requirement.setdefault(req, []).append(dict(check=check, config=config, seed=seed, count=count))
        return by_requirement
    except ERRORS:
        return None


def _plan_excerpts(state, read, files, items):
    """只摘录可预览版本中编号、来源和检查集合均匹配的验证方案表格行。"""
    plan = next((f for f in files if f["path"] == "documents/验证方案.md"), None)
    run = _id(state.get("run_id"))
    if not run or not plan or not items:
        return
    try:
        limit = 256 * 1024
        raw = read(f"runs/{run}/documents/验证方案.md", limit + 1)
        if len(raw) > limit or b"\0" in raw or hashlib.sha256(raw).hexdigest() != plan["sha"]:
            return
        lines = raw.decode("utf-8").splitlines()
    except ERRORS:
        return
    index = {item["id"]: item for item in items}
    seen = set()
    for number, text in enumerate(lines, 1):
        text = text.strip()
        if not text.startswith("|") or not text.endswith("|"):
            continue
        fields = [part.strip() for part in text[1:-1].split("|", 3)]
        if len(fields) != 4:
            continue
        key, source, checks, description = fields
        item = index.get(key)
        if not item or item["source"] != source or not description:
            continue
        if {k.strip() for k in checks.split(",")} != set(item["checks"]):
            continue
        if key in seen:  # 多个候选时避免误指向其中某一行。
            item.update(description=None, plan_line=None)
            continue
        seen.add(key)
        item.update(description=description[:180] + ("…" if len(description) > 180 else ""), plan_line=number)


def _verification(state, spec, read):
    """所有组合均满足才算通过。未返回的工具结果不能当成零覆盖或已失败。"""
    task = state.get("tasks", {}).get("3.4", {})
    matrix = spec.get("regression_matrix", [])
    extras = state.get("additional_seeds", {})
    pairs = [(r["config"], seed) for r in matrix for seed in r["seeds"] + extras.get(r["config"], [])]
    if any(not _id(c) or type(seed) is not int or seed < 1 for c, seed in pairs):
        raise ValueError
    targets = spec.get("coverage_targets", [])
    configs = {c for c, _ in pairs} or {c["config"] for c in targets if _id(c.get("config"))}
    seeds = {s for _, s in pairs}
    scope = dict(configs=len(configs) or None, seeds=len(seeds) or None, pairs=len(pairs) or None,
                 config=next(iter(configs)) if len(configs) == 1 else None,
                 seed=next(iter(seeds)) if len(seeds) == 1 else None)
    extension = state.get("seed_extension") if task.get("status") == "RUNNING" else None
    if extension:
        pairs = [(c, s) for c, s in pairs if c == extension["config"] and s in extension["seeds"]]
    pairs = pairs or [None]
    active = task.get("status") in ("RUNNING", "DONE")
    rows = verification._reports(state, "3.4", pairs, read) if active and spec else {}
    required = {k for k in spec.get("required_checks", []) if _id(k)}
    tested, passed, failed = required.copy(), required.copy(), set()
    results, confirmed, gaps = False, True, []
    coverage, unmet = [], set()
    for pair in pairs:
        sim = rows.get(("simulate", pair), {})
        results |= bool(sim)
        confirmed &= sim.get("status") in ("PASS", "FAIL")
        known = {c["id"] for c in sim.get("checks", []) if c.get("status") in ("PASS", "FAIL")} & required
        bad = {c["id"] for c in sim.get("checks", []) if c.get("status") == "FAIL"} & required
        if bad or required - known:
            gaps.append(dict(config=pair[0] if pair else None, seed=pair[1] if pair else None,
                             failed=sorted(bad), missing=sorted(required - known)))
        failed |= bad
        tested &= known
        passed &= known - bad if sim.get("status") == "PASS" else set()
        report = rows.get(("coverage", pair), {})
        values = {(r["id"], r["kind"], r["config"]): _percent(r.get("value"))
                  for r in report.get("coverage", [])}
        for target in targets:
            config, key, kind = _id(target.get("config")), _id(target.get("id")), target.get("kind")
            if not key or not config or kind not in ("code", "functional") or pair and config != pair[0]:
                continue
            value, threshold = values.get((key, kind, config)), _percent(target.get("threshold"))
            declared = threshold
            if state.get("workflow_id") == "infinity" and threshold is not None:
                threshold = 100
            met = None if value is None or threshold is None else value >= threshold
            coverage.append(dict(id=key, kind=kind, config=config, seed=pair[1] if pair else None,
                                 requirement_id=_id(target.get("requirement_id")),
                                 actual=value, threshold=threshold, passed=met))
            if declared != threshold:
                coverage[-1]["declared_threshold"] = declared
            if not met:
                unmet.add(target.get("requirement_id"))
    checks = dict(total=len(required) or None, tested=len(tested) if results and required else None,
                  passed=len(passed) if confirmed and required else None,
                  failed=sorted(failed), missing=sorted(required - tested) if results else [],
                  gaps=gaps if results else [], incremental=bool(extension))
    reqs = spec.get("requirements", [])
    if any(not _id(r.get("id")) or not isinstance(r["checks"], list) or
           not all(_id(k) for k in r["checks"]) for r in reqs):
        # 不得悄悄删去异常条款，缩小分母后给出通过率。
        raise ValueError
    wanted = {(r["id"], k) for r in reqs for k in r["checks"]}
    observations = _witnesses(state, read, wanted, pairs)
    # 需求的所有关联检查和覆盖目标必须满足。正在跑追加种子时不单凭增量给出整体验收数。
    ready = confirmed and not extension and all(r["passed"] is not None for r in coverage)
    items = []
    for req in reqs:
        key, linked = req["id"], req["checks"]
        samples = observations.get(key, []) if observations is not None else []
        met = bool(linked) and set(linked) <= passed and key not in unmet
        items.append(dict(id=key, source=req.get("source") if req.get("source") in SOURCES else None,
                          checks=linked, passed=met if ready else None, description=None, plan_line=None,
                          observations=samples, witnesses=len(samples) if observations is not None else None))
    passed_reqs = sum(item["passed"] for item in items) if items and ready else None
    requirements = dict(total=len(reqs) or None, passed=passed_reqs, mappings=len(wanted) or None,
                        witnesses=sum(map(len, observations.values())) if observations is not None else None)
    return dict(scope=scope, requirements=requirements, requirement_items=items, checks=checks, coverage=coverage)


def _branch(state, key):
    task = state["tasks"].get(key, {})
    status = task.get("status")
    attempt = metrics._count(task.get("attempt"))
    return dict(job=f"{key}-a{attempt}" if attempt and status == "DONE" else None,
                status=status if status in ("RUNNING", "DONE", "WAITING", "SKIPPED") else None,
                calls=sum(e.get("event") == "agent_budget_reserved:" + key for e in state.get("events", [])))


def _review(state):
    # 裁决形成后才展示结论。双 Agent 的验证作者归因不参与独立席位统计。
    decisions = [d for d in state.get("decisions", []) if d.get("stage") == "3.5"]
    decision = decisions[-1] if decisions else {}
    group = state.get("tasks", {}).get("3.5", {})
    if group.get("status") not in ("DONE", "WAITING"):
        decision = {}
    if state.get("flow") in collab.FLOWS:
        diagnosis = _branch(state, "3.5.debug")
        gate = state["tasks"].get("3.5.debug", {}).get("gate", {})
        book = state.get("collab", {})
        diagnosis.update(infra_error=diagnosis["status"] == "SKIPPED" and bool(gate.get("infra_error")),
                         exchanges=len(book.get("messages", [])), repairs=len(book.get("batches", [])))
        action = decision.get("action")
        if group.get("status") == "WAITING":
            action = "human"
        review = dict(action=action if action in ("advance", "repair", "human") else None, verdict=None,
                      approved=None, valid=None, votes=[], diagnosis=diagnosis)
        if collab.assured(state):
            review["mutation"] = collab.mutation_summary(state)
        if "3.5.audit" in collab.steps(state):
            record = collab.current_audit(state)
            review["audit"] = dict(**_branch(state, "3.5.audit"),
                                   verdict=record["verdict"] if record else None,
                                   points=len(record["points"]) if record else None,
                                   failed=sum(p["verdict"] == "FAIL" for p in record["points"]) if record else None)
        return review
    if state.get("flow") == "dual":
        check = state.get("tasks", {}).get("3.5.check", {})
        status = check.get("status")
        attempt = metrics._count(check.get("attempt"))
        # SPEC 冲突可能在派发诊断之前就进入 WAITING，此时不存在可跳转的任务包。
        job = f"3.5.check-a{attempt}" if attempt and status == "DONE" else None
        # 返修会撤销本轮归因报告。下一次技术故障不能继承上一版裁决。
        report = group.get("output_map", {}).get("docs/验证结果归因报告.md", {})
        if status != "DONE" or not report or report.get("attempt") != group.get("attempt"):
            decision = {}
        if group.get("status") == "WAITING":
            status = "WAITING"
        verdict = decision.get("verdict")
        action = decision.get("action")
        return dict(action=action if action in ("advance", "repair", "revise", "supplement", "human") else None,
                    verdict=verdict if verdict in VERDICTS else None, approved=None, valid=None, votes=[],
                    diagnosis=dict(job=job, status=status if status in ("RUNNING", "DONE", "WAITING") else None,
                                   decisions=len(decisions),
                                   repairs=sum(d.get("action") == "repair" for d in decisions),
                                   revisions=sum(d.get("action") == "revise" for d in decisions)))
    approved, votes = 0, []
    valid = {v["role"]: v for v in decision.get("valid_votes", [])}
    invalid = decision.get("invalid_votes", [])
    for seat in (1, 2, 3):
        task = state.get("tasks", {}).get("3.5.r" + str(seat), {})
        role = task.get("role")
        if role not in valid and role not in invalid:
            continue
        counted = role in valid
        vote = valid[role] if counted else (task.get("record", {}).get("packet", {}).get("review") or {})
        audit = metrics._audit(task)
        model = collab.model_name(audit.get("actual_model"))
        if (audit.get("source") not in metrics.GATEWAYS or audit.get("status") != "confirmed" or
                model != audit.get("expected_model") or audit.get("error")):
            model = None
        scores = vote.get("scores", {})
        parts = [scores.get(k) for k in ("evidence", "traceability", "reasoning")]
        score = sum(parts) if all(type(n) is int and 0 <= n <= 2 for n in parts) else None
        verdict = vote.get("verdict")
        approved += counted and verdict in ("ready", "approve")
        votes.append(dict(seat=seat, model=model, verdict=verdict if verdict in VERDICTS else None,
                          label=VERDICTS.get(verdict, "结论未知") if counted else "无效票",
                          score=score, valid=counted, minority=role in decision.get("minority", [])))
    return dict(action=_id(decision.get("action")), verdict=_id(decision.get("verdict")),
                approved=approved if votes else None, valid=sum(v["valid"] for v in votes) if votes else None,
                votes=votes)


def _issue_location(target, public_path):
    """仅展示问题首次提出时的公开引用位置。不能直接把原行号套到最新版本。"""
    loc = target.get("location")
    if not public_path or not isinstance(loc, dict) or not isinstance(loc.get("path"), str):
        return None
    path = public_path(loc["path"])
    line, column = metrics._count(loc.get("line")), metrics._count(loc.get("column"))
    return dict(path=path, line=line, column=column) if path and line and column else None


def _issues(state, public_path=None):
    items = []
    collaborative = state.get("flow") in collab.FLOWS
    dual = state.get("flow") == "dual" or collaborative
    for key, issue in state.get("issues", {}).items():
        if not (collab.identifier(key) if collaborative else _id(key)):
            continue
        history = [dict(status=h["status"], attempt=metrics._count(h.get("attempt")),
                        verdict=h.get("verdict") if h.get("verdict") in VERDICTS else None,
                        split=not dual and bool(h.get("minority")))
                   for h in issue.get("history", []) if h.get("status") in ISSUE_STATUSES]
        target = issue.get("target", {})
        feedback = target.get("feedback", {})
        closed = issue.get("resolved") is True
        items.append(dict(id=key, stage=_id(issue.get("group")),
                          summary=SYMPTOMS.get(feedback.get("symptom"), "批次问题" if collaborative else
                                               "诊断问题" if dual else "评审问题"),
                          history=history, config=_id(target.get("config")),
                          location=_issue_location(target, public_path),
                          dispatches=[k for k in issue.get("dispatches", [])
                                      if _id(k) and re.fullmatch(r"[23]\.\d+(?:\.[a-z]+)?-a[1-9]\d*", k)],
                          checks=[k for k in issue.get("check_ids", []) if isinstance(k, str)
                                  and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}", k)],
                          requirements=[k for k in issue.get("requirement_ids", []) if _id(k)],
                          repairs=metrics._count(issue.get("repairs")), stagnant=metrics._count(issue.get("stagnant")),
                          closed=closed, pending=not closed and issue.get("awaiting_evaluation") is True,
                          split=bool(history and history[-1]["split"])))
        if collaborative:
            items[-1]["batch_ids"] = [k for k in issue.get("dispatches", []) if collab.identifier(k)]
            items[-1]["dispatches"] = []  # 真实任务链接由对比页按该批的各次启动快照提供。
            if target.get("origin") == "audit":
                reqs = [k for k in feedback.get("requirement_ids", []) if _id(k)] or items[-1]["requirements"]
                items[-1].update(summary="功能点审查问题", origin="audit",
                                 point_id=_id(target.get("point_id")), requirements=reqs)
    items.sort(key=lambda i: (i["closed"], not i["split"], i["stage"] != "3.5"))
    if "issues" not in state:
        return dict(total=None, closed=None, open=None, pending=None, items=[])
    closed = sum(i["closed"] for i in items)
    return dict(total=len(items), closed=closed, open=len(items) - closed, pending=sum(i["pending"] for i in items),
                items=items)


def collect(state, spec, read, public_path=None, files=()):
    try:
        data = _verification(state, spec, read)
    except ERRORS:
        data = _verification(state, {}, read)
    _plan_excerpts(state, read, files, data["requirement_items"])
    events = state.get("events", [])
    acceptance = state.get("acceptance", {}).get("acceptance_status")
    return dict(run_id=state.get("run_id"), updated=events[-1]["at"] if events else None,
                acceptance=acceptance if acceptance in ("PASS", "FAIL") else None,
                issues=_issues(state, public_path), review=_review(state), **data)
