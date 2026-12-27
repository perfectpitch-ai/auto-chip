"""可选的独立实验与 URG 仪表板。仅返回绑定到当前冻结版本的标量结果。"""
import hashlib
import json
import math
import re

ERRORS = (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError)


def urg(state, read):
    """仅提取单一冻结报告。多个配置的总览不能用其中任意一份代替。"""
    try:
        snapshot = state["approved_snapshot"]
        sha = state["acceptance"]["approved_snapshot"]
        if state["status"] != "COMPLETE" or not sha or snapshot["hash"] != sha:
            return None
        (path, item), = [(k, v) for k, v in snapshot["artifacts"].items()
                         if k.startswith("evidence/raw/") and k.endswith("/vcs/urgReport/dashboard.txt")]
        if item["task_id"] != "3.4" or ".." in path.split("/"):
            return None
        raw = read(f'delivery/{state["run_id"]}/{path}', 512 * 1024)
        if hashlib.sha256(raw).hexdigest() != item["sha256"]:
            return None
        lines = raw.decode().split("Total Coverage Summary", 1)[-1].strip().splitlines()
        if len(lines) < 2 or b"Total Coverage Summary" not in raw:
            return None
        fields, values = lines[0].split(), lines[1].split()
        if len(fields) != len(values) or len(set(fields)) != len(fields):
            return None
        measures = {}
        for name, value in zip(fields, values):
            if name not in ("LINE", "BRANCH", "COND", "TOGGLE", "GROUP") or value in ("--", "N/A"):
                continue
            pct = float(value)
            if not math.isfinite(pct) or not 0 <= pct <= 100:
                return None
            measures[name] = pct
        return measures or None
    except ERRORS:
        return None


def benchmark(state, report):
    """不跨版本或跨运行归因。未测、等价和无法判定的样本均不纳入检出率。"""
    if report is None:
        return None
    try:
        run = state["run_id"]
        snapshot = state["acceptance"]["approved_snapshot"]
        base = state["baseline"]
        if not (state["status"] == "COMPLETE" and state["acceptance"]["acceptance_status"] == "PASS"
                and snapshot and state["approved_snapshot"]["hash"] == snapshot
                and report["assessment_only"] is True and report["mode"] == "single"
                and report["frozen"] == [snapshot] and report["inputs"] == base["inputs"]
                and report["scope"] == base.get("scope_sha")):
            return None
        pair, = report["pairs"]
        records = report["mutations"]
        if pair["status"] != "PASS" or not records or len(records) > 4096:
            return None
        for row in [pair, *records]:
            # Older reports omitted the binding only on excluded, unexecuted equivalent mutations.
            if row.get("status") == "EQUIVALENT" and "design" not in row and "verification" not in row:
                continue
            if row["design"] != run or row["verification"] != run:
                return None
        if any(r["status"] not in ("DETECTED", "SURVIVED", "WRONG_CHECKER", "EQUIVALENT", "INCONCLUSIVE")
               for r in records):
            return None
        detected = sum(r["status"] == "DETECTED" for r in records)
        missed = [r["mutation"] for r in records if r["status"] in ("SURVIVED", "WRONG_CHECKER")]
        total = detected + len(missed)
        if (total != report["evaluable"] or detected != report["detected"]
                or len({r["mutation"] for r in records}) != len(records)
                or not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", k) for k in missed)):
            return None
        result = dict(total=total, detected=detected, missed=missed, excluded=len(records) - total)
        wrong = sum(r["status"] == "WRONG_CHECKER" for r in records)
        if wrong:
            result["wrong_checker"] = wrong
        return result
    except ERRORS:
        return None


def external_score(state, report):
    """Select one frozen RTL8 result. Never serve traces, source names or other Blocks' scores."""
    if report is None:
        return None
    try:
        run = state["run_id"]
        receipt = state["acceptance"]
        frozen = state["approved_snapshot"]
        if (report["mode"] != "score" or state["status"] != "COMPLETE" or not run
                or not frozen["hash"] or frozen["hash"] != receipt["approved_snapshot"]
                or frozen["run_id"] != run or receipt["run_id"] != run
                or not re.fullmatch("[0-9a-f]{64}", report["suite"])):
            return None
        row, = [r for r in report["cases"] if r["harness"].get("run_id") == run]
        h = row["harness"]
        sources = h["sources"]
        if (h["spec_verified"] is not True or h["approved_snapshot"] != frozen["hash"]
                or h["flow"] != state["flow"] or h["acceptance"] != receipt["acceptance_status"]
                or h["workflow_id"] != state.get("workflow_id", state["flow"])
                or state["baseline"]["inputs"] != {"spec": row["spec_hash"]} or state["baseline"].get("input_images")
                or not sources or any(frozen["artifacts"]["engineering/design/" + name]["sha256"] != digest
                                     for name, digest in sources.items())):
            return None
        status, score = row["status"], row["score"]
        if (status not in ("pass", "mismatch", "interface", "compile", "runtime", "timeout", "incomplete")
                or type(score) not in (int, float) or not 0 <= score <= 100 or status == "pass" and score != 100
                or not re.fullmatch(r"[0-9]{2}_[A-Za-z0-9_]+", row["name"])):
            return None
        return dict(case=row["name"][:2], status=status, score=score, grader=report["suite"][:12])
    except ERRORS:
        return None


def load_report(path, *, scores=False):
    if not path:
        return None
    if not path.is_file() or path.is_symlink():
        raise ValueError("请指定独立实验或外测报告的普通 JSON 文件")
    limit = (16 if scores else 2) * 1024 * 1024
    with path.open("rb") as f:
        raw = f.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("外部报告过大")
        report = json.loads(raw)
    if not isinstance(report, dict) or (scores and (report.get("mode") != "score"
            or not isinstance(report.get("cases"), list))):
        raise ValueError("请选择与参数对应的报告。--scores 只接受 score 生成的 scores.json")
    return report
