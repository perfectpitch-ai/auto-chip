"""用冻结的验证工程检查参考设计和三个单故障版本。仅在隔离 EDA 环境执行已审查的工程。"""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


_ID = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"
_SOURCE = r"(design|verification)/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.s?v"
_ERROR = re.compile(r"^\s*(?:error[-:]|fatal[-:]|UVM_(?:ERROR|FATAL)\b)", re.I)


def _read(root, name):
    path = root / name
    if path.resolve() != path:
        raise ValueError(f"路径越界或含链接 {name}")
    if not path.exists():
        raise FileNotFoundError(name)
    if not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"需要独立普通文件 {name}")
    return path.read_text(encoding="utf-8")


def _project(root):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("JSON 键名重复")
        return dict(pairs)

    config = json.loads(_read(root, "engineering/verification/vcs.json"), object_pairs_hook=unique)
    contract = json.loads(_read(root, "documents/acceptance.json"), object_pairs_hook=unique)
    checks = contract["required_checks"]
    if (not isinstance(checks, list) or not checks or len(set(checks)) != len(checks)
            or not all(re.fullmatch(_ID, x) for x in checks)):
        raise ValueError("无效的 required_checks")
    top = config["top"]
    if (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", top)
            or config.get("config", "default") != "default"
            or config.get("config_tops", {"default": top}) != {"default": top}):
        raise ValueError("只支持 default 单配置和普通 TB 顶层名")
    seed = config.get("seed", 1)
    matrix = "regression_matrix" in contract
    if matrix:
        rows = contract["regression_matrix"]
        if len(rows) != 1 or rows[0]["config"] != "default" or not isinstance(rows[0]["seeds"], list):
            raise ValueError("只支持 default 单配置")
        seed = rows[0]["seeds"][0]
    if type(seed) is not int or not 0 < seed < 2**31:
        raise ValueError("无效的随机种子")

    names = config["sources"]
    if (not isinstance(names, list) or not all(isinstance(name, str) for name in names)
            or len(set(names)) != len(names)
            or ("design/*.sv" in names and sum(n.startswith("design/") for n in names) != 1)):
        raise ValueError("无效的源文件清单")
    # 保留验证文件顺序，设计文件整体替换为一份可信 RTL。绝不执行交付工程的脚本。
    files = {}
    for index, name in enumerate(names):
        if name != "design/*.sv" and not re.fullmatch(_SOURCE, name):
            raise ValueError(f"不支持的源路径 {name}")
        if name.startswith("design/"):
            files["dut.sv"] = None
        else:
            text = _read(root, "engineering/" + name)
            if not text.strip() or re.search(
                    r'\x00|\$system\b|\$fopen\b|"DPI|`(?!(?:timescale|default_nettype|resetall|ifdef|ifndef|else|endif)\b)',
                    text, re.I):
                raise ValueError(f"不支持的 TB 源文件 {name}")
            files[f"tb_{index}{Path(name).suffix}"] = text
    if "dut.sv" not in files or len(files) == 1:
        raise ValueError("清单须同时包含设计和验证源文件")
    return top, files, seed, matrix, set(checks)


def _parse(log, expected, seed, matrix):
    seen = {}
    witnesses = set()
    scenarios = set()
    done = bound = sampled = False
    for raw in log:
        line = raw.strip()
        if _ERROR.match(line):
            raise ValueError("仿真诊断 " + line[:200])
        if not line.startswith("HARNESS_"):
            continue
        check = re.fullmatch(rf"HARNESS_CHECK ({_ID}) (PASS|FAIL)", line)
        witness = re.fullmatch(rf"HARNESS_WITNESS ({_ID}) ({_ID}) [1-9][0-9]{{0,18}}", line)
        scenario = re.fullmatch(rf"HARNESS_SCENARIO (SC-[0-9]{{3,6}}) ({_ID}) [1-9][0-9]{{0,18}}", line)
        if done:
            raise ValueError("完成后出现多余标记")
        if check and check[1] in expected and check[1] not in seen:
            seen[check[1]] = check[2]
        elif line == "HARNESS_DONE simulate":
            done = True
        elif witness and witness[2] in expected and witness.groups() not in witnesses:
            witnesses.add(witness.groups())
        elif scenario and scenario[2] in expected and scenario[1] not in scenarios:
            scenarios.add(scenario[1])
        elif matrix and not bound and line == f"HARNESS_RUN default {seed}":
            bound = True
        elif matrix and re.fullmatch("HARNESS_STIMULUS [0-9a-fA-F]+", line):
            sampled = True
        else:
            raise ValueError("未知或重复标记 " + line[:160])
    if not done or set(seen) != expected or (matrix and not (bound and sampled)):
        raise ValueError("缺少预期的检查、完成或矩阵标记")
    return sorted(key for key, state in seen.items() if state == "FAIL")


def _run(project, rtl, backend, timeout):
    top, files, seed, matrix, checks = project
    if backend == "iverilog":
        build = ["iverilog", "-g2012", "-s", top, "-o", "simv"]
        run = ["vvp", "-N", "simv"]
    elif backend == "vcs":
        build = ["vcs", "-full64", "-sverilog", "-top", top, "-o", "simv"]
        run = ["./simv"]
    else:
        raise ValueError(f"不支持的仿真器 {backend}")
    run += ["+HARNESS_MODE=simulate", "+HARNESS_CONFIG=default",
            f"+HARNESS_SEED={seed}", f"+ntb_random_seed={seed}"]
    with TemporaryDirectory(prefix="rtl8-tb-") as tmp:
        for name, body in files.items():
            (Path(tmp) / name).write_text(rtl if body is None else body, encoding="utf-8")
        for phase, argv in [("编译", build + list(files)), ("仿真", run)]:
            with (Path(tmp) / "output.log").open("w+", encoding="utf-8", errors="replace") as log:
                proc = subprocess.run(argv, cwd=tmp, stdin=subprocess.DEVNULL, stdout=log,
                                      stderr=subprocess.STDOUT, timeout=timeout)
                log.seek(0)
                if proc.returncode:
                    raise ValueError(f"{phase}退出码 {proc.returncode}，{log.read(300).strip()}")
                if phase == "仿真":
                    return _parse(log, checks, seed, matrix)
                if any(_ERROR.match(line) for line in log):
                    raise ValueError("编译器报告错误")


def replay(case, delivery: Path, backend: str, timeout: int) -> dict:
    result = dict(status="incomplete", killed=0, total=3, detail="", mutations=[], score=None)
    try:
        if delivery.is_symlink():
            raise ValueError("交付目录不能是链接")
        project = _project(delivery.resolve())
        result["seed"] = project[2]
        golden = Path(case.__file__).with_name(case.TOP + ".sv").read_text(encoding="utf-8")
        if len(case.MUTATIONS) != 3:
            raise ValueError("每题应声明三个变异")
    except FileNotFoundError as exc:
        return dict(result, status="missing", detail=str(exc))
    except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError) as exc:
        return dict(result, detail=str(exc))

    errors = (ValueError, OSError, subprocess.TimeoutExpired)
    try:
        failures = _run(project, golden, backend, timeout)
    except errors as exc:
        return dict(result, detail=f"参考设计回放未完成，{exc}")
    if failures:
        return dict(result, status="baseline_failed", detail="参考设计被误报 " + ", ".join(failures))

    for label, old, new in case.MUTATIONS:
        try:
            if golden.count(old) != 1 or old == new:
                raise ValueError("变异替换未唯一命中")
            failures = _run(project, golden.replace(old, new), backend, timeout)
            status = "killed" if failures else "survived"
            result["killed"] += bool(failures)
            item = dict(label=label, status=status, failed_checks=failures)
        except errors as exc:
            item = dict(label=label, status="incomplete", detail=str(exc))
        result["mutations"].append(item)
    if any(row["status"] == "incomplete" for row in result["mutations"]):
        return dict(result, detail="部分变异回放未完成，不计分")
    return dict(result, status="ok", score=round(100 * result["killed"] / 3, 2),
                detail=f"参考设计通过，检出 {result['killed']}/3")
