#!/usr/bin/env python3
"""RTL8 · independent tests for Block Harness."""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import blocks
import judge
import ppt_source
import report
import tb_replay


def select(cases, only):
    if not only:
        return list(cases.values())
    requested = {key.strip().zfill(2) for key in only.split(",")}
    chosen = [case for case in cases.values() if case.name[:2] in requested]
    if len(chosen) != len(requested):
        raise ValueError("题号不在所选题集中")
    return chosen


def version(cases, suite):
    paths = [judge.BASE / name for name in ("judge.py", "bench.py", "blocks.py", "tb_replay.py", "report.py")]
    if any(hasattr(case, "SOURCE") for case in cases):
        paths += [judge.BASE / "ppt_source.py", ppt_source.manifest(suite)]
    for case in cases:
        paths += [case.spec, case.golden, Path(case.__file__)]
    return judge.sha(b"".join(bytes.fromhex(judge.sha(path.read_bytes())) for path in paths))


def score_case(case, args):
    info = {}
    files = []
    project = None
    with tempfile.TemporaryDirectory(prefix="rtl8-") as tmp:
        work = Path(tmp).resolve()
        groups = judge.vectors(case, args.seeds, work)
        if args.action == "selftest":
            result = judge.calibrate(case, groups, work, args.timeout)
            files = [case.golden]
            info["sources"] = {case.golden.name: judge.sha(case.golden.read_bytes())}
        else:
            try:
                files, project = blocks.candidate(case, args.root / case.name, info)
            except FileNotFoundError as exc:
                result = judge.fail("missing", str(exc))
            except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
                result = judge.fail("invalid", str(exc))
            else:
                result = judge.simulate(case, groups, work, files, args.timeout)
                if args.tb and project:
                    result["tb"] = tb_replay.replay(case, project, args.tb, args.timeout)
        if args.lint and files:
            result["lint"] = judge.lint(case, work, files, args.timeout)
        if case.combo and not result["groups"]:
            result["dimensions"] = dict.fromkeys(case.weights, 0)
        if hasattr(case, "SOURCE"):
            pin = args.pin
            entry = pin["problems"][case.SOURCE]
            result["source"] = dict(problem=case.SOURCE, ref=pin["ref"], level=entry["level"],
                                    classification=entry["classification"])
            if args.ppt_root and files:
                result["upstream"] = ppt_source.replay(case, args, groups, files, entry,
                    args.pinned[case.SOURCE], work / "vectors.hex")
        result.update(name=case.name, title=case.TITLE, level=case.LEVEL, top=case.TOP,
                      spec_hash=judge.sha(case.spec.read_bytes()), harness=info,
                      vector_hash=judge.sha((work / "vectors.hex").read_bytes()))
    return result


def evaluate(cases, args):
    if not all(shutil.which(tool) for tool in ("iverilog", "vvp")):
        raise ValueError("RTL 外测需要 PATH 中的 iverilog 和 vvp")
    if args.action == "score" and (not args.root.is_dir() or not any(
            (args.root / case.name).exists() for case in cases)):
        raise ValueError("请提供含所选题目子目录的根目录")
    extensions = [c for c in cases if hasattr(c, "SOURCE")]
    if extensions:
        args.pin = blocks.read(ppt_source.manifest(args.suite))
        entries = args.pin["problems"]
        if {c.SOURCE for c in extensions} != set(entries) or len(entries) != len(extensions):
            raise ValueError("题包与回放清单不匹配")
    if args.ppt_root:
        if not extensions:
            raise ValueError("--ppt-root 需要包含扩展题的题集")
        args.pinned = {c.SOURCE: ppt_source.checked_files(args.ppt_root.resolve(), c,
                       entries[c.SOURCE]) for c in extensions}
    if len(set(args.seeds)) != len(args.seeds) or min(args.seeds) <= 0:
        raise ValueError("种子须为互不重复的正整数")
    if args.timeout <= 0:
        raise ValueError("超时时限应大于零")
    tool = subprocess.run(["iverilog", "-V"], capture_output=True, text=True, check=True)
    lint_version = None
    if args.lint:
        lint_version = subprocess.check_output(["verilator", "--version"], text=True).strip()
    data = dict(mode=args.action, label=args.label, seeds=args.seeds, suite=version(cases, args.suite),
                selection=args.suite, replay_upstream=bool(args.ppt_root),
                timeout=args.timeout, verilator=lint_version,
                iverilog=tool.stdout.splitlines()[0], tb_backend=getattr(args, "tb", None),
                weights=judge.WEIGHTS, cases=[])
    if args.ppt_root:
        data["directed_total"] = sum(len(e["tests"]) for e in entries.values())
    for case in cases:
        row = score_case(case, args)
        data["cases"].append(row)
        print(f'{case.name:16} {row["status"]:12} {row["score"]:6.2f}', flush=True)
    n = len(cases)
    data["summary"] = report.summarize(data["cases"], n)
    if any(case.combo for case in cases):
        data["comb_weights"] = judge.COMB_WEIGHTS
    if args.suite in ("all", "public"):
        count = len(extensions)
        data["subsets"] = {"rtl8": report.summarize(data["cases"][:8]),
                           f"ppt{count}": report.summarize(data["cases"][8:], count)}
    blocks.save(args.out / "scores.json", data)
    report.render(args.out, data)
    print(f'RTL 均分 {data["summary"]["score"]:.2f}  全过 {data["summary"]["passed"]}/{n}')
    if args.action == "selftest":
        summary = data["summary"]
        print(f'外部评分器检出 {summary["detected"]}/{3*n}')
        if args.ppt_root:
            count = len(extensions)
            print(f'上游参考 {summary["golden_pass"]}/{count}，定向测试 {summary["directed_pass"]}/{data["directed_total"]}，'
                  f'定向检出 {summary["directed_kills"]}/{3*count}')
        return (summary["passed"] == n and summary["detected"] == 3*n
                and (not args.lint or summary["lint_clean"] == n)
                and (not args.ppt_root or (summary["golden_pass"] == count and
                     summary["directed_pass"] == data["directed_total"] and summary["directed_valid"] == 3*count)))
    return True  # A valid measurement may have any score.


def compare(old, new, out):
    def read(path):
        return blocks.read(path / "scores.json" if path.is_dir() else path)
    a, b = read(old), read(new)
    for key in ("mode", "seeds", "suite", "weights", "iverilog", "tb_backend", "verilator", "timeout"):
        if a[key] != b[key]:
            raise ValueError(f"评测条件不一致 {key}，请用同一评测器和参数重测两版")
    for key in ("selection", "comb_weights", "replay_upstream"):
        if a.get(key) != b.get(key):
            raise ValueError("题集或上游回放条件不一致")
    names = judge.suite_names(a.get("selection", "rtl8"))
    if any(tuple(c["name"] for c in report_data["cases"]) != names for report_data in (a, b)):
        raise ValueError("题号、次序或分母不一致")
    deltas = {}
    for before, after in zip(a["cases"], b["cases"]):
        if (before["name"], before["vector_hash"]) != (after["name"], after["vector_hash"]):
            raise ValueError("题号或测试向量不一致")
        deltas[after["name"]] = round(after["score"] - before["score"], 6)
    result = dict(before=a["label"], after=b["label"], cases=deltas,
                  delta=round(b["summary"]["score"]-a["summary"]["score"], 6),
                  dimensions={k: round(b["summary"]["dimensions"][k]-a["summary"]["dimensions"][k], 6)
                              for k in judge.WEIGHTS})
    if "subsets" in a:
        result["subsets"] = {k: round(b["subsets"][k]["score"] - a["subsets"][k]["score"], 6)
                             for k in a["subsets"]}
    blocks.save(out / "changes.json", result)
    report.render(out, b, a)
    print(f'RTL 均分变化 {result["delta"]:+.2f}')


def main():
    parser = argparse.ArgumentParser(description="RTL8 · Block Harness 外部评分")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "run", "score", "selftest", "compare"):
        sub = commands.add_parser(action)
        if action != "compare":
            sub.add_argument("--suite", choices=judge.SUITES, default="rtl8",
                             help="默认 rtl8，公开扩展 ppt5，公开全集 public；ppt6 和 all 需要授权题包")
        if action in ("prepare", "run", "score"):
            sub.add_argument("root", type=Path, help="所选题目的共同父目录")
        if action in ("prepare", "run"):
            sub.add_argument("--only", help="只处理指定题号，如 01,04,08")
            sub.add_argument("--harness", type=Path, default=blocks.HARNESS,
                             help="目标工作树的 framework/harness.py，默认使用本仓库")
        else:
            sub.add_argument("--out", type=Path, required=True, help="新的报告目录")
        if action == "prepare":
            sub.add_argument("--flow", default="collab", help="目标 Harness 的 workflows.run 正式流程，默认 collab")
            sub.add_argument("--template", type=Path, help="复用已配置 Block 的部署设置和私有 cli.yaml（兼容旧 cli.json）")
        if action == "run":
            sub.add_argument("--max-steps", type=int, default=100)
        if action in ("score", "selftest"):
            sub.add_argument("--ppt-root", type=Path, help="可选，指定 PPTBench 仓库目录以回放上游定向测试")
            sub.add_argument("--lint", action="store_true", help="另用 Verilator -Wall 做静态检查")
            sub.add_argument("--seeds", nargs="+", type=int, default=list(judge.SEEDS))
            sub.add_argument("--timeout", type=int, default=60, help="每次编译或仿真的秒数上限")
            sub.add_argument("--label", default="参考 RTL 自检" if action == "selftest" else None)
        if action == "score":
            sub.add_argument("--tb", choices=("vcs", "iverilog"), help="额外重放交付 TB 和故障变体")
        if action == "compare":
            sub.add_argument("old", type=Path)
            sub.add_argument("new", type=Path)
    args = parser.parse_args()
    if args.action != "compare":
        cases = select(judge.load_cases(args.suite), getattr(args, "only", None))
    if hasattr(args, "root"):
        args.root = args.root.resolve()
    if hasattr(args, "harness"):
        args.harness = args.harness.resolve()
        if not args.harness.is_file():
            raise ValueError("找不到目标 Harness 入口 " + str(args.harness))
    if args.action == "prepare":
        blocks.prepare(args.root, cases, args.flow, args.template, harness=args.harness)
    elif args.action == "run":
        if args.max_steps < 1:
            raise ValueError("--max-steps 至少为 1")
        return 0 if blocks.run(args.root, cases, args.max_steps, harness=args.harness) else 2
    else:
        args.out.mkdir(parents=True, exist_ok=True)
        if any(args.out.iterdir()):
            raise ValueError("报告目录非空，请使用新目录")
        if args.action == "compare":
            compare(args.old, args.new, args.out)
        else:
            if not args.label:
                args.label = args.root.name
            if not evaluate(cases, args):
                print("自检未通过，请查看", args.out / "index.html")
                return 1
        print((args.out / "index.html").resolve())
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
