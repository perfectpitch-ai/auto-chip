"""计划、执行、冻结重算共用的配置和种子口径。"""
import json
from pathlib import Path

from adapters.vcs_adapter import Failure, digest as vcs_digest, stimulus_digest
from tools.tool_driver import INFRA_KINDS, result_kind
from capabilities.artifacts import HarnessError, digest, identifier, read_json, validate

PAIRED = ("simulate", "coverage")
INTEGRATION = ("build", "verification_selftest")


def validate_matrix(spec):
    if len(spec["required_tools"]) != len(set(spec["required_tools"])):
        raise HarnessError("required_tools 不得重复")
    targets = spec["coverage_targets"]
    configs = {t["config"] for t in targets}
    if "regression_matrix" not in spec:
        if len(configs) > 1:
            raise HarnessError("多个配置须声明 regression_matrix")
        return
    rows = spec["regression_matrix"]
    if not rows or len(rows) != len(configs) or {r["config"] for r in rows} != configs:
        raise HarnessError("回归配置须唯一且与覆盖目标的配置一致")
    for row in rows:
        config = identifier(row["config"])
        seeds = row["seeds"]
        if (not seeds or any(type(n) is not int or not 0 < n < 2**31 for n in seeds)
                or len(seeds) != len(set(seeds))):
            raise HarnessError("种子须为不重复的正 31 位整数: " + config)
        if {t["kind"] for t in targets if t["config"] == config} != {"code", "functional"}:
            raise HarnessError("配置缺少代码或功能覆盖目标: " + config)


def combinations(spec, state):
    """旧单配置无显式组合。附加种子不能引入新配置或替换原种子。"""
    validate_matrix(spec)
    matrix = spec.get("regression_matrix", [])
    extra = state.get("additional_seeds", {})
    if not isinstance(extra, dict) or set(extra) - {r["config"] for r in matrix}:
        raise HarnessError("附加种子配置不在批准的矩阵内")
    pairs = []
    for row in matrix:
        config = row["config"]
        seeds = extra.get(config, [])
        if (not isinstance(seeds, list) or any(type(n) is not int or not 0 < n < 2**31 for n in seeds)
                or len(set(seeds)) != len(seeds) or set(seeds).intersection(row["seeds"])):
            raise HarnessError("附加种子重复或不合法: " + config)
        pairs.extend((config, n) for n in row["seeds"] + seeds)
    return pairs


def jobs(task_id, spec, state, subset=None):
    """Build/selftest and static checks run once. Simulation and coverage share an exact pair."""
    if task_id == "3.3":
        return [(name, None) for name in INTEGRATION]
    pairs = combinations(spec, state)
    tools = list(spec["required_tools"])
    if subset is not None:
        requested = list(subset)
        if (not requested or len(requested) != len(set(requested)) or not set(requested).issubset(pairs)
                or any(type(seed) is not int for _, seed in requested)):
            raise HarnessError("增量执行必须指定已批准的非空组合子集")
        pairs, tools = requested, list(PAIRED)
    if tools.index("coverage") < tools.index("simulate"):
        tools.remove("simulate")
        tools.insert(tools.index("coverage"), "simulate")
    return [(tool, pair) for tool in tools for pair in (pairs if tool in PAIRED and pairs else [None])]


def job_name(tool, pair):
    return f"{tool}-{pair[0]}-{pair[1]}" if pair else tool


def repeated_stimulus(seen, config, seed, stimulus):
    previous = seen.setdefault((config, stimulus), seed)
    if seed != previous:
        return f"duplicate_stimulus:{config}:{previous},{seed}"


def issue(gate, task, tool, kind, reason, pair=None, *, dependent=False):
    row = dict(task_id=task, tool=tool, kind=kind, reason=reason)
    if pair:
        row.update(config=pair[0], seed=pair[1])
    if row not in gate["execution_errors"]:
        gate["execution_errors"].append(row)
    if not dependent and kind in INFRA_KINDS:
        gate["infra_error"] = True
    gate["failures"].append(reason)


def check_binding(task, entry, pair, spec, fingerprint, state, store):
    """Reopen immutable job/result and sampled input evidence. Never hash the seed or log header."""
    name, prefix, result = entry["tool"], entry["evidence_prefix"], entry["result"]
    job_record = state["artifacts"][prefix + "job.json"]
    expected = "evidence/raw/%s-a%d/%s/" % (task, job_record["attempt"], job_name(name, pair))
    if prefix != expected:
        raise HarnessError("wrong evidence workspace")

    def proof(path):
        item = state["artifacts"][prefix + path]
        if item["task_id"] != task or item["attempt"] != job_record["attempt"]:
            raise HarnessError("wrong evidence origin")
        return store.get(item["sha256"])

    job = json.loads(proof("job.json"))
    slot = state.get("baseline", {}).get("configs", {}).get("tools", {}).get("tools", {}).get(name, {})
    if "plugin" in slot or "plugin" in job:
        if any(job.get(k) != slot.get(k) for k in ("plugin", "plugin_sha256", "command", "timeout_seconds")):
            raise HarnessError("tool plugin differs from baseline")
    if (job["tool"] != name or job["source_fingerprint"] != fingerprint or job["acceptance"] != spec
            or json.loads(proof("result.json")) != result):
        raise HarnessError("job, result or approved inputs differ")
    if state.get("workflow_id") == "infinity":
        from capabilities.infinity import attest
        attest(name, job, result, slot, proof)
    if pair:
        additional = pair[1] in state.get("additional_seeds", {}).get(pair[0], [])
        if ((job["config"], job["seed"]) != pair or type(job["seed"]) is not int
                or job.get("additional_seed", False) is not additional):
            raise HarnessError("job configuration or seed differs")
    elif state.get("workflow_id") != "infinity" or name not in PAIRED:
        return
    elif any(k in job for k in ("config", "seed", "additional_seed")):
        raise HarnessError("unexpected job profile")
    if job["command"][:2] == ["python3", "/adapters/vcs_adapter.py"]:
        receipt = json.loads(proof("vcs/completed.json" if name == "simulate" else "vcs/upstream.json"))
        if ((pair and (receipt["config"], receipt["seed"]) != pair)
                or (not pair and ("config" in receipt or "seed" in receipt))
                or receipt["source_fingerprint"] != fingerprint or receipt["acceptance"] != vcs_digest(spec)):
            raise HarnessError("VCS receipt does not belong to this job")
        if name == "coverage":
            simulation = prefix.rsplit("/", 2)[0] + "/" + job_name("simulate", pair) + "/vcs/completed.json"
            if receipt != json.loads(store.get(state["artifacts"][simulation]["sha256"])):
                raise HarnessError("coverage and simulation receipts differ")
        elif (receipt["result"] != vcs_digest(result)
              or receipt["commands"] != vcs_digest(json.loads(proof("vcs/commands.json")))
              or receipt["files"]["simulate.log"] != digest(proof("vcs/simulate.log"))):
            raise HarnessError("VCS result, log or commands changed")
    if not pair:
        return
    if name == "simulate":
        log = proof(result["stimulus_log"]).decode(errors="replace")
        actual = stimulus_digest(log.splitlines(), *pair)
        if actual != result["stimulus_sha256"]:
            raise HarnessError("stimulus digest mismatch")
        return actual
    if any(row["config"] != pair[0] for row in result["coverage"]):
        raise HarnessError("coverage belongs to another configuration")


def collect_reports(gate, spec, state, store, integration, regression, fingerprint):
    """Only the designated stage and tool may satisfy a requirement."""
    schema = read_json(Path(__file__).resolve().parents[2] / "schemas/tool-result.schema.json")["anyOf"][0]
    indexed = {}
    stimuli = {}
    for task, report in (("3.3", integration), ("3.4", regression)):
        if not report:
            skipped = (state.get("tasks", {}).get(task, {}).get("status") == "SKIPPED"
                       or task == "3.4" and integration and integration["status"] == "FAIL")
            issue(gate, task, "runner", "NOT_RUN", "missing_execution_evidence", dependent=skipped)
            continue
        if report["task_id"] != task or report["source_fingerprint"] != fingerprint:
            issue(gate, task, "runner", "INVALID_EVIDENCE", "stale_" + task)
        if report["status"] != "PASS":
            gate["failures"].append("execution_" + task)
            if report["status"] == "INFRA_ERROR":
                gate["infra_error"] = True
            if not any(row["result"]["status"] != "PASS" for row in report["reports"]):
                issue(gate, task, "runner", result_kind(report), report.get("reason") or "execution_" + task)
        expected = set(jobs(task, spec, state))
        for row in report["reports"]:
            tool, result = row["tool"], row["result"]
            validate(result, schema)
            pair = ((result.get("config"), result.get("seed"))
                    if tool in PAIRED and "regression_matrix" in spec else None)
            key = tool, pair
            if result["status"] != "PASS":
                issue(gate, task, tool, result_kind(result), result["reason"] or "execution_" + tool, pair)
                if result["status"] == "INFRA_ERROR":
                    gate["infra_error"] = True
            elif result.get("error_kind") or any(r["status"] != "PASS" for k in ("checks", "selftests") for r in result[k]):
                issue(gate, task, tool, "INVALID_EVIDENCE", "inconsistent_pass:" + tool, pair)
            elif tool == "build" and not result["checks"]:
                issue(gate, task, tool, "INSUFFICIENT_EVIDENCE", "missing_build_checks")
            if key not in expected or key in indexed:
                issue(gate, task, tool, "INVALID_EVIDENCE", "unexpected_or_duplicate_job:" + str(key), pair)
                continue
            indexed[key] = result
            prefix = row.get("evidence_prefix", "")
            for field in ("checks", "coverage", "selftests"):
                for item in result[field]:
                    for path in item["evidence"]:
                        try:
                            store.get(state["artifacts"][prefix + path]["sha256"])
                        except (KeyError, HarnessError, OSError):
                            issue(gate, task, tool, "INVALID_EVIDENCE", "missing_or_corrupt_proof:" + item["id"], pair)
            slot = state.get("baseline", {}).get("configs", {}).get("tools", {}).get("tools", {}).get(tool, {})
            if (pair or prefix.startswith("evidence/raw/") or "plugin" in slot
                    or state.get('workflow_id') == 'infinity') and result["status"] == "PASS":
                try:
                    stimulus = check_binding(task, row, pair, spec, fingerprint, state, store)
                    if stimulus:
                        problem = repeated_stimulus(stimuli, *pair, stimulus)
                        if problem:
                            issue(gate, task, tool, "INSUFFICIENT_EVIDENCE", problem, pair)
                except (Failure, KeyError, HarnessError, ValueError, OSError, TypeError, AttributeError) as exc:
                    issue(gate, task, tool, "INVALID_EVIDENCE", f"invalid_binding:{tool}:{pair}:{exc}", pair)
        for tool, pair in sorted(expected - set(indexed)):
            upstream = {"coverage": "simulate", "verification_selftest": "build"}.get(tool)
            dependent = indexed.get((upstream, pair), {}).get("status") == "FAIL"
            issue(gate, task, tool, "NOT_RUN", "missing_job:" + job_name(tool, pair), pair,
                  dependent=dependent)
    return indexed


def evaluate(gate, spec, state, indexed):
    """Conservative per-check minimum for repair tracking, detailed per-seed rows for review."""
    measures = gate["measures"]
    failures = gate["failures"]
    for pair in combinations(spec, state) or [None]:
        sim = indexed.get(("simulate", pair), {})
        cov = indexed.get(("coverage", pair), {})
        suffix = f":{pair[0]}:{pair[1]}" if pair else ""
        checks = {}
        for row in sim.get("checks", []):
            if row["id"] in checks:
                issue(gate, "3.4", "simulate", "INVALID_EVIDENCE", "duplicate_check:" + row["id"] + suffix, pair)
            checks[row["id"]] = row["status"] == "PASS" and checks.get(row["id"], True)
        for check in spec["required_checks"]:
            valid = checks.get(check, False) and sim["status"] == "PASS"
            measures[check] = min(measures.get(check, 100), 100 if valid else 0)
            if not valid:
                failures.append(check)
                if check not in checks and sim.get("status") == "PASS":
                    issue(gate, "3.4", "simulate", "INSUFFICIENT_EVIDENCE", "missing_check:" + check + suffix, pair)
        missing = {q["id"] for q in spec["requirements"]
                   if sim.get("status") != "PASS" or not all(checks.get(c) for c in q["checks"])}
        points = {}
        for row in cov.get("coverage", []):
            key = row["id"], row["config"], row["kind"]
            if key in points:
                issue(gate, "3.4", "coverage", "INVALID_EVIDENCE", "duplicate_coverage_" + row["id"] + suffix, pair)
            points[key] = row["value"]
        for target in spec["coverage_targets"]:
            if pair and target["config"] != pair[0]:
                continue
            name = target["id"]
            value = points.get((name, target["config"], target["kind"]))
            threshold = 100 if state.get("workflow_id") == "infinity" else target["threshold"]
            valid = value is not None and value >= threshold
            entry = dict(target, threshold=threshold, actual=value, passed=valid)
            if threshold != target["threshold"]:
                entry["declared_threshold"] = target["threshold"]
            if pair:
                entry["seed"] = pair[1]
            gate["coverage_results"].append(entry)
            measures[name] = min(measures.get(name, 100), value if value is not None else -1)
            if not valid:
                missing.add(target["requirement_id"])
                failures.append(name)
                if value is None and cov.get("status") == "PASS":
                    issue(gate, "3.4", "coverage", "INSUFFICIENT_EVIDENCE", "missing_coverage:" + name + suffix, pair)
                elif value is not None:
                    issue(gate, "3.4", "coverage", "COVERAGE_FAILURE", name + suffix, pair)
        if pair:
            gate["matrix_results"].append(dict(
                config=pair[0], seed=pair[1], stimulus_sha256=sim.get("stimulus_sha256"),
                simulate=sim.get("status", "NOT_RUN"), coverage=cov.get("status", "NOT_RUN"),
                missing_or_failed=sorted(missing)))

    selftest = indexed.get(("verification_selftest", None), {})
    tests = {}
    for row in selftest.get("selftests", []):
        if row["id"] in tests:
            issue(gate, "3.3", "verification_selftest", "INVALID_EVIDENCE", "duplicate_selftest_" + row["id"])
        tests[row["id"]] = row
    for required in spec["required_selftests"]:
        name = required["id"]
        row = tests.get(name)
        valid = (row and row["status"] == "PASS" and row["mode"] == required["mode"]
                 and row["expected_checker"] == required["expected_checker"])
        if valid and required["mode"] in ("negative", "end_to_end"):
            valid = row["injected"] and row["detected"] and row["observed_checker"] == required["expected_checker"]
        if valid and required["mode"] == "positive":
            valid = not row["injected"] and not row["detected"]
        measures[name] = 100 if valid else 0
        if not valid:
            failures.append(name)
            if not row and selftest.get("status") == "PASS":
                issue(gate, "3.3", "verification_selftest", "INSUFFICIENT_EVIDENCE", "missing_selftest:" + name)
