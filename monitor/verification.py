"""只读汇总 3.3/3.4 进度。工具结果和日志仅供观察，验收由 Harness 复核。"""
import json
import re


_CHECK = re.compile(rb"^[ \t]*HARNESS_CHECK ([A-Za-z0-9][A-Za-z0-9_.-]{0,95}) (PASS|FAIL)[ \t]*\r?\n", re.M)


def _reports(state, step, pairs, read):
    task = state["tasks"][step]
    live = state.get("status") == "RUNNING" and task["status"] == "RUNNING"
    tools = ("build", "verification_selftest") if step == "3.3" else ("simulate", "coverage")
    result = task.get("result") or {}
    indexed = {}
    planned = set(pairs)
    for entry in result.get("reports", []):
        tool, row = entry["tool"], entry["result"]
        pair = (row.get("config"), row.get("seed")) if pairs != [None] else None
        if tool in tools and pair in planned:
            indexed[tool, pair] = row
    if indexed or not live:
        return indexed

    # 调度器整步结束后才写回 reports。中途只查看当前尝试、计划内的固定路径。
    base = f'workspaces/eda/{state["run_id"]}/{step}-a{int(task["attempt"])}'
    budget = 4 * 1024 * 1024

    def sample(path):
        nonlocal budget
        if budget <= 0:
            return b""
        try:
            data = read(path, min(budget, 1024 * 1024))
        except (OSError, ValueError):
            return b""
        budget -= len(data)
        return data

    for tool in tools:
        for pair in pairs[:128]:
            if budget <= 0:
                return indexed
            label = f"{tool}-{pair[0]}-{pair[1]}" if pair else tool
            work = f"{base}/{label}/work"
            raw = sample(work + "/result.json")
            if raw:
                try:
                    row = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                if (isinstance(row, dict) and row.get("status") in ("PASS", "FAIL", "INFRA_ERROR")
                        and (not pair or (row.get("config"), row.get("seed")) == pair)):
                    indexed[tool, pair] = row
            elif tool == "simulate":
                # 只取完整行和检查 ID，不将暂计标记当作已通过的证据。
                log = sample(work + "/vcs/simulate.log")
                if pair:
                    headers = re.findall(rb"^[ \t]*HARNESS_RUN ([^\r\n]+)\r?\n", log, re.M)
                    if headers != [f"{pair[0]} {pair[1]}".encode()]:
                        continue
                markers = _CHECK.findall(log)
                if markers:
                    indexed[tool, pair] = {"checks": [{"id": name.decode(), "status": status.decode()}
                                                      for name, status in markers]}
    return indexed


def _integration(rows, spec):
    build = rows.get(("build", None), {}).get("status")
    title = {"PASS": "构建通过", "FAIL": "构建失败", "INFRA_ERROR": "构建异常"}.get(build, "构建未确认")
    results = rows.get(("verification_selftest", None), {}).get("selftests", [])
    tests = {item["id"]: item for item in results}
    required = spec.get("required_selftests", [])
    if not required:
        return dict(summary=title, detail=title)
    done = passed = 0
    for item in required:
        row = tests.get(item["id"])
        if not row or row.get("status") not in ("PASS", "FAIL"):
            continue
        done += 1
        if (row["status"] != "PASS" or row.get("mode") != item["mode"]
                or row.get("expected_checker") != item["expected_checker"]):
            continue
        if item["mode"] == "positive":
            passed += row.get("injected") is False and row.get("detected") is False
        else:
            passed += (row.get("injected") is True and row.get("detected") is True
                       and row.get("observed_checker") == item["expected_checker"])
    total = len(required)
    return dict(summary=f"{title} · 自检 {done}/{total}",
                detail=f"{title}，自检已测 {done}/{total}，通过 {passed}/{total}。")


def _coverage(rows, pairs, spec, kind):
    values = []
    for pair in pairs:
        report = rows.get(("coverage", pair), {})
        actual = {(r["id"], r["config"], r["kind"]): r["value"] for r in report.get("coverage", [])}
        for target in spec.get("coverage_targets", []):
            if target["kind"] != kind or (pair and target["config"] != pair[0]):
                continue
            value = actual.get((target["id"], target["config"], kind))
            if type(value) not in (int, float) or not 0 <= value <= 100:
                return "—"
            values.append(value)
    return str(min(values)).removesuffix(".0") + "%" if values else "—"


def _regression(rows, pairs, spec):
    required = set(spec.get("required_checks", []))
    measured, passed = required.copy(), required.copy()
    count = 0
    for pair in pairs:
        simulation = rows.get(("simulate", pair), {})
        checks = simulation.get("checks", [])
        tested = {r["id"] for r in checks if r.get("status") in ("PASS", "FAIL")}
        measured &= tested
        count += len(tested & required)
        # 与 execution_matrix.evaluate 一致，整次仿真通过后才计入通过项。
        if simulation.get("status") != "PASS":
            passed.clear()
        else:
            passed &= tested - {r["id"] for r in checks if r["status"] != "PASS"}
    total = len(required)
    functional, code = (_coverage(rows, pairs, spec, kind) for kind in ("functional", "code"))
    title = f"已测 {len(measured)}/{total}" if total else ""
    confirmed = all(rows.get(("simulate", pair), {}).get("status") in ("PASS", "FAIL") for pair in pairs)
    verdict = f"通过 {len(passed)}/{total}" if confirmed else "通过数待确认"
    detail = f"检查点已测 {len(measured)}/{total}，{verdict}。" if total else ""
    if len(pairs) > 1 and total:
        if len(measured) < total:
            title = f"上报 {count}/{total * len(pairs)}"
        detail += f"共 {len(pairs)} 个配置与种子组合，全部上报才算已测，覆盖率取最低值。"
    detail += f"功能覆盖率 {functional}，代码覆盖率 {code}。"
    if "—" in (functional, code):
        detail += "— 表示数据未齐。"
    if any(rows.get(("simulate", pair), {}).get("status") == "FAIL" for pair in pairs):
        detail += "仿真未通过，按验收规则不计入通过数。"
    return dict(summary=" · ".join(filter(None, [title, f"功能 {functional}", f"代码 {code}"])), detail=detail)


def metrics(state, spec, read):
    """只返回短文本，缺少数据或单步异常不影响其他卡片。"""
    output = {}
    for step in ("3.3", "3.4"):
        task = state.get("tasks", {}).get(step, {})
        if not spec or task.get("status") not in ("RUNNING", "DONE"):
            continue
        try:
            pairs = [None]
            extension = state.get("seed_extension") if step == "3.4" and task["status"] == "RUNNING" else None
            if step == "3.4" and spec.get("regression_matrix"):
                extra = state.get("additional_seeds", {})
                pairs = [(r["config"], seed) for r in spec["regression_matrix"]
                         for seed in r["seeds"] + extra.get(r["config"], [])]
                if extension:
                    pairs = [(c, s) for c, s in pairs if c == extension["config"] and s in extension["seeds"]]
                if not pairs or not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", c)
                                        and type(s) is int and s > 0 for c, s in pairs):
                    continue
            rows = _reports(state, step, pairs, read)
            if not rows:
                continue
            info = _integration(rows, spec) if step == "3.3" else _regression(rows, pairs, spec)
            if state.get("workflow_id") == "infinity" and step == "3.4":
                info["detail"] += "Infinity 按每个配置与种子核对，代码和功能覆盖率都必须达到 100%。"
            if extension:
                info["summary"] = "增量" + info["summary"]
                info["detail"] += "本次只统计追加种子，完成后显示合并结果。"
            if task["status"] == "RUNNING":
                info["detail"] += "运行中暂计，最终以执行报告为准。"
            output[step] = info
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
            continue
    return output
