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
        if not (state["status"] == "COMPLETE" and snapshot and state["approved_snapshot"]["hash"] == snapshot
                and report["assessment_only"] is True and report["mode"] == "single"
                and report["frozen"] == [snapshot] and report["inputs"] == base["inputs"]
                and report["scope"] == base["scope_sha"]):
            return None
        pair, = report["pairs"]
        records = report["mutations"]
        if pair["status"] != "PASS" or not records or len(records) > 4096:
            return None
        for row in [pair, *records]:
            if row["design"] != run or row["verification"] != run:
                return None
        detected = sum(r["status"] == "DETECTED" for r in records)
        missed = [r["mutation"] for r in records if r["status"] == "SURVIVED"]
        total = detected + len(missed)
        if (total != report["evaluable"] or detected != report["detected"]
                or len({r["mutation"] for r in records}) != len(records)
                or not all(re.fullmatch(r"[A-Za-z0-9_.-]{1,96}", k) for k in missed)):
            return None
        return dict(total=total, detected=detected, missed=missed, excluded=len(records) - total)
    except ERRORS:
        return None


def load_report(path):
    if not path:
        return None
    if not path.is_file() or path.is_symlink():
        raise ValueError("--benchmark 需要指向独立实验的 report.json 文件")
    with path.open("rb") as f:
        report = json.loads(f.read(2 * 1024 * 1024))
    if not isinstance(report, dict):
        raise ValueError("无效的独立实验报告")
    return report
