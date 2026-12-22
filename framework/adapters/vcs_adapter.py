#!/usr/bin/env python3
"""VCS/URG adapter for standalone Verilog and SystemVerilog blocks (Python 3.9+)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


TOOLS = ("build", "verification_selftest", "simulate", "coverage")
MODES = ("positive", "negative", "end_to_end")
ID = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}"
MODULE = r"[A-Za-z_][A-Za-z0-9_]*"
CM = ["-cm", "line+cond+branch+tgl", "-cm_dir", "simv.vdb"]
DIAGNOSTIC = re.compile(r"^\s*(?:Error[-:]|Fatal[-:]|UVM_(?:ERROR|FATAL)\b)", re.I)


class Failure(Exception):
    """An executed build, test or check failed."""


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def regular(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"expected a regular file: {path}")
    return path


def read(path):
    return json.loads(regular(path).read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def save(path, data):
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)


def digest(data):
    body = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(body.encode()).hexdigest()


def file_hash(path):
    value = hashlib.sha256()
    with regular(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def vdb_hash(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("missing simv.vdb")
    files = {}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("links in simv.vdb are unsupported")
        if not path.is_dir():
            files[path.relative_to(root).as_posix()] = file_hash(path)
    if not files:
        raise ValueError("empty simv.vdb")
    return digest(files)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(ID, value):
        raise ValueError("invalid identifier")
    return value


def project(source, dest):
    """Stage plain HDL under generated names. No project shell, make, flags or filelists."""
    root = source / "engineering"
    manifest = root / "verification/vcs.json"
    if root.is_symlink() or manifest.parent.is_symlink():
        raise ValueError("invalid engineering directory")
    config = read(manifest)
    if not isinstance(config, dict) or set(config) - {"top", "sources", "config", "seed", "dut_modules"}:
        raise ValueError("unsupported vcs.json fields")
    if not re.fullmatch(MODULE, config["top"]):
        raise ValueError("invalid VCS top")
    modules = config.get("dut_modules", [])
    if (not isinstance(modules, list) or config["top"] in modules or len(set(modules)) != len(modules)
            or any(not re.fullmatch(MODULE, name) for name in modules)):
        raise ValueError("invalid DUT module list")
    identifier(config.get("config", "default"))
    seed = config.get("seed", 1)
    if type(seed) is not int or not 0 < seed < 2**31:
        raise ValueError("seed must be a positive 31-bit integer")
    names = config["sources"]
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        raise ValueError("expected a nonempty list of unique sources")
    hashes, staged = {}, []
    for index, name in enumerate(names):
        if not re.fullmatch(r"(?:design|verification)/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*"
                            r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:sv|v)", name):
            raise ValueError("invalid source path or extension")
        path = root / name
        if path.resolve() != path:
            raise ValueError("source path contains a link")
        raw = regular(path).read_bytes()
        # Restrict this initial profile to self-contained HDL. The external
        # simulator still needs the isolated EDA runtime, even with this filter.
        if not raw.strip() or re.search(
                rb'\x00|\$system\b|\$fopen\b|"DPI|\x60(?!(?:timescale|default_nettype|resetall|ifdef|ifndef|else|endif)\b)',
                raw, re.I):
            raise ValueError("empty input or unsupported HDL directive, DPI or system task: " + name)
        hashes[name] = hashlib.sha256(raw).hexdigest()
        local = f"src_{index:04d}{path.suffix}"
        if dest:
            (dest / local).write_bytes(raw)
        staged.append(local)
    if {name.split("/")[0] for name in names} != {"design", "verification"}:
        raise ValueError("both design and verification sources are required")
    return config, staged, digest([config, hashes])


def markers(log, mode):
    """Only exact completion records from the current process are admissible."""
    events = []
    with regular(log).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if DIAGNOSTIC.match(line):
                raise Failure("simulator reported an error in " + log.name)
            if line.strip().startswith("HARNESS_"):
                events.append(line.strip())
    if not events or events.pop() != "HARNESS_DONE " + mode:
        raise Failure("missing completion marker for " + mode)
    return events


def check_results(log, expected):
    results = {}
    for line in markers(log, "simulate"):
        match = re.fullmatch(rf"HARNESS_CHECK ({ID}) (PASS|FAIL)", line)
        if not match or match[1] in results:
            raise Failure("unexpected or duplicate regression marker")
        results[match[1]] = match[2]
    if not expected or set(results) != set(expected):
        raise Failure("regression checker IDs do not match required_checks")
    return results


def dashboard(path):
    """Only accept the design-wide URG table. Never substitute SCORE for LINE/GROUP."""
    lines = [line.strip(" \t|").upper() for line in regular(path).read_text().splitlines()]
    lines = [line for line in lines if re.search(r"\w", line)]
    starts = [i for i, line in enumerate(lines) if line.rstrip(":") == "TOTAL COVERAGE SUMMARY"]
    if len(starts) != 1 or starts[0] + 2 >= len(lines):
        raise ValueError("missing or ambiguous URG Total Coverage Summary")
    start = starts[0]
    header, values = [re.split(r"[\s|]+", line) for line in lines[start + 1:start + 3]]
    if len(header) != len(values) or len(header) != len(set(header)):
        raise ValueError("invalid URG summary table")
    metrics = dict(zip(header, values))
    scores = {}
    for kind, column in (("code", "LINE"), ("functional", "GROUP")):
        value = metrics.get(column, "").removesuffix("%")
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) or float(value) > 100:
            raise ValueError("missing or invalid URG column " + column)
        scores[kind] = float(value)
    return scores


class Adapter:
    def __init__(self, work):
        self.run_dir = work / "vcs"
        self.result = dict(status="PASS", reason="", checks=[], coverage=[], selftests=[])
        self.commands = []
        self.evidence = ["vcs/commands.json"]

    def run(self, argv, name):
        log = self.run_dir / name
        entry = dict(argv=argv, log=name, exit_code=None)
        self.commands.append(entry)
        with log.open("xb") as out:
            self.evidence.append("vcs/" + name)
            proc = subprocess.run(argv, cwd=self.run_dir, stdin=subprocess.DEVNULL, stdout=out,
                                  stderr=subprocess.STDOUT, timeout=max(0, self.deadline - time.monotonic()))
        entry["exit_code"] = proc.returncode
        if proc.returncode != 0:
            raise Failure(f"{argv[0]} exited {proc.returncode}, see {name}")
        if log.stat().st_size == 0:
            raise ValueError("empty log: " + name)
        if argv[0] in ("vcs", "urg"):
            with log.open(errors="replace") as stream:
                if any(DIAGNOSTIC.match(line) for line in stream):
                    raise Failure("tool diagnostic in " + name)
        return log

    def compile(self):
        cmd = ["vcs", "-full64", "-sverilog", "-top", self.config["top"], "-o", "simv"]
        if self.tool == "simulate":
            cmd += CM
            if self.config.get("dut_modules"):
                hierarchy = ["-module " + self.config["top"]]
                hierarchy += ["+module " + name for name in self.config["dut_modules"]]
                (self.run_dir / "coverage.hier").write_text("\n".join(hierarchy) + "\n")
                self.evidence.append("vcs/coverage.hier")
                cmd += ["-cm_hier", "coverage.hier"]
        self.run(cmd + self.sources, "build.log")
        simv = regular(self.run_dir / "simv")
        if not simv.stat().st_size or not os.access(simv, os.X_OK):
            raise Failure("VCS did not produce an executable simv")

    def selftest(self):
        tests = self.acceptance["required_selftests"]
        if {test["mode"] for test in tests} != set(MODES):
            raise ValueError("all three selftest modes are required")
        if len({test["id"] for test in tests}) != len(tests):
            raise ValueError("duplicate selftest ID")
        for i, test in enumerate(tests):
            mode, name = test["mode"], identifier(test["id"])
            checker = identifier(test["expected_checker"])
            log = self.run(["./simv", "+HARNESS_MODE=" + mode, "+HARNESS_SELFTEST=" + name,
                            self.seed], f"selftest_{i}.log")
            events = markers(log, mode)
            injection = "HARNESS_INJECT " + name
            matches = [re.fullmatch(rf"HARNESS_DETECTED ({ID})", event) for event in events]
            detected = [match[1] for match in matches if match]
            expected = (["HARNESS_CHECK " + checker + " PASS"] if mode == "positive" else
                        [injection, "HARNESS_DETECTED " + checker])
            ok = events == expected
            self.result["selftests"].append(dict(id=name, mode=mode, injected=injection in events,
                expected_checker=checker, observed_checker=detected[0] if detected else "NONE",
                detected=bool(detected), status="PASS" if ok else "FAIL",
                evidence=["vcs/commands.json", "vcs/build.log", "vcs/" + log.name]))
            if not ok:
                raise Failure("unexpected injection/checker sequence: " + name)

    def receipt(self, folder, vdb, commands, result):
        logs = ["build.log", "simulate.log"]
        if self.config.get("dut_modules"):
            logs.append("coverage.hier")
        return dict(self.binding, vdb=vdb, files={name: file_hash(folder / name) for name in logs},
                    commands=digest(commands), result=digest(result))

    def simulate(self):
        db = self.run_dir / "simv.vdb"
        before = vdb_hash(db) if db.exists() else None
        log = self.run(["./simv", *CM, "-cm_name", "harness", "+HARNESS_MODE=simulate", self.seed], "simulate.log")
        checks = check_results(log, self.acceptance["required_checks"])
        for name, status in checks.items():
            self.result["checks"].append(dict(id=name, status=status, evidence=list(self.evidence)))
        if "FAIL" in checks.values():
            raise Failure("one or more regression checks failed")
        after = vdb_hash(db)
        if after == before:
            raise ValueError("simulation did not update simv.vdb")
        for check in self.result["checks"]:
            check["evidence"].append("vcs/completed.json")
        save(self.run_dir / "completed.json", self.receipt(self.run_dir, after, self.commands, self.result))

    def coverage(self, upstream):
        inputs = upstream / "vcs"
        if upstream.is_symlink() or inputs.is_symlink():
            raise ValueError("invalid simulation workspace")
        db = inputs / "simv.vdb"
        simulation = read(upstream / "result.json")
        commands = read(inputs / "commands.json")
        log = inputs / "simulate.log"
        expected = self.receipt(inputs, vdb_hash(db), commands, simulation)
        if (read(inputs / "completed.json") != expected or simulation["status"] != "PASS"
                or len(commands) != 2 or any(c["exit_code"] != 0 for c in commands)
                or "FAIL" in check_results(log, self.acceptance["required_checks"]).values()):
            raise ValueError("simulation evidence does not match the approved inputs")
        targets = self.acceptance["coverage_targets"]
        if (len(targets) != 2 or len({t["id"] for t in targets}) != 2
                or {t["kind"] for t in targets} != {"code", "functional"}
                or any(t["config"] != self.config.get("config", "default") for t in targets)):
            raise ValueError("require one LINE and one GROUP target for this configuration")
        save(self.run_dir / "upstream.json", expected)
        self.evidence.append("vcs/upstream.json")
        self.run(["urg", "-full64", "-dir", str(db.absolute()), "-format", "text", "-report", "urgReport"], "urg.log")
        report = self.run_dir / "urgReport/dashboard.txt"
        if report.exists():
            self.evidence.append("vcs/urgReport/dashboard.txt")
        scores = dashboard(report)
        below = []
        for target in targets:
            kind = target["kind"]
            self.result["coverage"].append(dict(id=identifier(target["id"]), kind=kind,
                config=target["config"], value=scores[kind], evidence=list(self.evidence)))
            if not 0 <= target["threshold"] <= 100:
                raise ValueError("invalid coverage threshold")
            if scores[kind] < target["threshold"]:
                below.append(target["id"])
        if below:
            self.result.update(status="FAIL", reason="below coverage target: " + ", ".join(below))

    def execute(self, job, source, upstream, requested=None):
        self.run_dir.mkdir(mode=0o700)
        try:
            self.tool = job["tool"]
            if self.tool not in TOOLS or requested and requested != self.tool:
                raise ValueError("unsupported or mismatched tool")
            if not re.fullmatch(r"[0-9a-f]{64}", job["source_fingerprint"]):
                raise ValueError("invalid source fingerprint")
            self.deadline = time.monotonic() + job["timeout_seconds"]
            self.acceptance = job["acceptance"]
            self.config, self.sources, key = project(source.resolve(), None if self.tool == "coverage" else self.run_dir)
            self.binding = dict(source_fingerprint=job["source_fingerprint"], project=key,
                                acceptance=digest(self.acceptance))
            self.seed = "+ntb_random_seed=" + str(self.config.get("seed", 1))
            if self.tool == "coverage":
                self.coverage(upstream)
            else:
                self.compile()
                if self.tool == "build":
                    self.result["checks"].append(dict(id="VCS-BUILD", status="PASS", evidence=list(self.evidence)))
                elif self.tool == "verification_selftest":
                    self.selftest()
                else:
                    self.simulate()
        except (Failure, ValueError, TypeError, KeyError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            self.result.update(status="FAIL" if isinstance(exc, Failure) else "INFRA_ERROR", reason=str(exc))
            self.result["checks"].append(dict(id="VCS-ADAPTER-ERROR", status="FAIL", evidence=list(self.evidence)))
        save(self.run_dir / "commands.json", self.commands)
        return self.result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool")
    parser.add_argument("--job", type=Path, default=os.getenv("HARNESS_JOB", "/job/job.json"))
    parser.add_argument("--result", type=Path, default=os.getenv("HARNESS_RESULT", "/work/result.json"))
    args = parser.parse_args()
    source = Path(os.getenv("HARNESS_SOURCE", "/source"))
    upstream = Path(os.getenv("HARNESS_SIMULATE_WORK", "/upstream/simulate"))
    result = Adapter(args.result.parent).execute(read(args.job), source, upstream, args.tool)
    save(args.result, result)
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
