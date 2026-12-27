"""Optional replay of pinned PPTBench directed fixtures from an authorized local checkout."""
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import blocks
import judge


def manifest(suite):
    name = "manifest.json" if suite in ("ppt6", "all") else "public.json"
    return judge.BASE / "extra" / name


def checked_files(root, case, entry):
    directory = root / "problems" / case.SOURCE
    sources = {}
    for name, digest in entry["sha256"].items():
        data = blocks.plain(directory, directory / name)
        if judge.sha(data) != digest:
            raise ValueError(f"{case.SOURCE}/{name} 与固定版本不同")
        sources[name] = data
    return sources


def classify(test, code, output):
    """A missing pass marker, tool failure or timeout never counts as a killed bug."""
    if code or re.search(r"(?im)^\s*(fatal|error):|\b(?:TIMEOUT|NO SAMPLES)\b", output):
        return "incomplete"
    if re.search(test.get("fail_regex", "DIRECTED FAIL"), output):
        return "fail"
    if re.search(test.get("pass_regex", r"(?m)^DIRECTED PASS\s*$"), output):
        return "pass"
    return "incomplete"


def directed(case, sources, test, files, timeout):
    result = dict(name=test["name"], status="incomplete")
    with TemporaryDirectory(prefix="rtl8-directed-") as tmp:
        work = Path(tmp).resolve()
        for name in test["files"]:
            content = sources["tb/directed/" + name]
            if case.name == "14_gshare" and name == "official.sv":
                # Icarus 13 cannot bind a forward reference inside $dumpvars.
                # Only omit the trace of tb_mismatch. Keep its declaration and all checks.
                before = b"$dumpvars(1, stim1.clk, tb_mismatch ,clk,"
                if content.count(before) != 1:
                    raise ValueError("未找到已核对的波形导出行")
                content = content.replace(before, b"$dumpvars(1, stim1.clk, clk,")
                result["adaptation"] = "仅从 $dumpvars 省略 tb_mismatch"
            (work / name).write_bytes(content)
        def run(args):
            return subprocess.run(args, cwd=work, timeout=timeout, text=True, errors="replace",
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            build = run(["iverilog", "-g2012", "-s", test["top"], "-o", "run.vvp",
                         *map(str, files), *test["files"]])
            if build.returncode:
                return dict(result, detail=build.stdout[-480:])
            sim = run(["vvp", "-N", "run.vvp"])
        except subprocess.TimeoutExpired:
            return dict(result, detail="timeout")
        result["status"] = classify(test, sim.returncode, sim.stdout)
        result["evidence"] = [line.strip()[:180] for line in sim.stdout.splitlines()
                              if re.search(r"(?i)DIRECTED (PASS|FAIL)|mismatches over|Design Passed|"
                                           r"Test completed|Benchmark complete", line)][-3:]
        if result["status"] != "pass":
            result["detail"] = sim.stdout[-480:]
        return result


def replay(case, args, groups, files, entry, sources, vectors):
    def run(paths):
        return [directed(case, sources, t, paths, args.timeout) for t in entry["tests"]]
    tests = run(files)
    result = dict(tests=tests, passed=all(t["status"] == "pass" for t in tests))
    if args.action != "selftest":
        return result
    # Use the original Golden module and the exact same independently predicted vectors.
    with TemporaryDirectory(prefix="rtl8-golden-") as tmp:
        work = Path(tmp).resolve()
        ref = SimpleNamespace(**vars(case))
        ref.TOP = entry["top"]
        gold = work / Path(entry["golden"]).name
        gold.write_bytes(sources[entry["golden"]])
        (work / "vectors.hex").write_bytes(vectors.read_bytes())
        (work / "oracle_tb.sv").write_text(judge.testbench(
            ref, sum(ref.INPUTS.values()), sum(ref.OUTPUTS.values()), groups))
        verdict = judge.simulate(ref, groups, work, [gold], args.timeout)
        result["golden"] = dict(status=verdict["status"], detail=verdict["detail"],
                                first=next((g for g in verdict["groups"] if g["first"]), None))
        if result["passed"]:
            result["mutations"] = []
            original = case.golden.read_text()
            mutant = work / case.golden.name
            for label, before, after in case.MUTATIONS:
                mutant.write_text(original.replace(before, after))
                outcomes = run([mutant])
                states = {row["status"] for row in outcomes}
                status = "incomplete" if "incomplete" in states else "killed" if "fail" in states else "survived"
                result["mutations"].append(dict(label=label, status=status, tests=outcomes))
    return result
