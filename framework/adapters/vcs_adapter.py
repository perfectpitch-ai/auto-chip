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
DESIGN_SET = "design/*.sv"
CM = ["-cm", "line+cond+branch+tgl", "-cm_dir", "simv.vdb"]
DIAGNOSTIC = re.compile(r"^\s*(?:Error[-:]|Fatal[-:]|UVM_(?:ERROR|FATAL)\b)", re.I)
LICENSE_ERROR = re.compile(
    r"(?:licen[cs]e|flex(?:lm|net)).{0,100}(?:error|fail|denied|expired|unavailable|not available|"
    r"cannot|no such|exceeded|not found|refused)|"
    r"(?:failed|unable|cannot|could not|denied|no valid|no available).{0,100}licen[cs]e|"
    r"all licen[cs]es (?:are )?in use|Error-\[(?:VCS_)?LIC(?:ENSE)?\]", re.I)
HDL_ERROR = re.compile(r"syntax error|parse error|Error-\[(?:SE|IND|URMI|ICPD|TMAFTC|ICTTFC|XMRE|"
                       r"SV-.*?)\]|Error[-:].*src_\d+\.(?:sv|v)\b", re.I)


class Failure(Exception):
    """An executed build, test or check failed."""
    def __init__(self, message, kind="BEHAVIOR_FAILURE"):
        super().__init__(message)
        self.kind = kind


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


def expand_design(config, files):
    """Resolve the one reserved source token from frozen engineering paths. No shell or glob."""
    if not isinstance(config, dict):
        raise ValueError("expected a VCS configuration object")
    names = config.get("sources", [])
    if not isinstance(names, list) or DESIGN_SET not in names:
        return config
    if (names.count(DESIGN_SET) != 1
            or any(not isinstance(n, str) or (n != DESIGN_SET and n.startswith("design/")) for n in names)):
        raise ValueError("design/*.sv cannot be repeated or mixed with explicit design sources")
    rtl = []
    for path in files:
        if not path.startswith("engineering/design/"):
            continue
        name = path[len("engineering/design/"):]
        if "/" not in name and name.endswith((".md", ".json")):
            continue
        if not re.fullmatch(MODULE + r"\.sv", name):
            raise ValueError("design/*.sv requires flat <module>.sv files: " + name)
        rtl.append("design/" + name)
    rtl.sort()
    modules = [Path(name).stem for name in rtl]
    requested = config.get("dut_modules")
    if not isinstance(requested, list) or not requested or any(m not in modules for m in requested):
        raise ValueError("design/*.sv requires dut_modules with the DUT top first and matching .sv files")
    if not isinstance(config.get("config_tops", {}), dict):
        raise ValueError("invalid config_tops")
    testbenches = {config["top"], *config.get("config_tops", {}).values()}
    if testbenches.intersection(modules):
        raise ValueError("design module conflicts with a testbench top")
    pos = names.index(DESIGN_SET)
    return dict(config, sources=names[:pos] + rtl + names[pos+1:],
                dut_modules=requested + [m for m in modules if m not in requested])


def validate_manifest(config):
    if not isinstance(config, dict) or set(config) - {"top", "sources", "config", "seed", "dut_modules", "config_tops"}:
        raise ValueError("unsupported vcs.json fields")
    if not re.fullmatch(MODULE, config["top"]):
        raise ValueError("invalid VCS top")
    modules = config.get("dut_modules", [])
    if (not isinstance(modules, list) or config["top"] in modules or len(set(modules)) != len(modules)
            or any(not re.fullmatch(MODULE, name) for name in modules)):
        raise ValueError("invalid DUT module list")
    identifier(config.get("config", "default"))
    if "config_tops" in config:
        tops = config["config_tops"]
        if (not isinstance(tops, dict) or tops.get(config.get("config", "default")) != config["top"]
                or not all(identifier(name) and isinstance(top, str) and re.fullmatch(MODULE, top)
                           and top not in modules for name, top in tops.items())
                or len(set(tops.values())) != len(tops)):
            raise ValueError("config_tops must map distinct configurations to distinct testbench tops")
    seed = config.get("seed", 1)
    if type(seed) is not int or not 0 < seed < 2**31:
        raise ValueError("seed must be a positive 31-bit integer")
    names = config["sources"]
    if not isinstance(names, list) or not names or len(set(names)) != len(names):
        raise ValueError("expected a nonempty list of unique sources")
    for name in names:
        if name == DESIGN_SET:
            continue
        if not re.fullmatch(r"(?:design|verification)/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*"
                            r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:sv|v)", name):
            raise ValueError("invalid source path or extension")


def validate_hdl(name, raw):
    # Restrict this initial profile to self-contained HDL. The external
    # simulator still needs the isolated EDA runtime, even with this filter.
    if not raw.strip() or re.search(
            rb'\x00|\$system\b|\$fopen\b|"DPI|\x60(?!(?:timescale|default_nettype|resetall|ifdef|ifndef|else|endif)\b)',
            raw, re.I):
        raise ValueError("empty input or unsupported HDL directive, DPI or system task: " + name)


def project(source, dest):
    """Stage plain HDL under generated names. No project shell, make, flags or filelists."""
    root = source / "engineering"
    manifest = root / "verification/vcs.json"
    if root.is_symlink() or manifest.parent.is_symlink():
        raise ValueError("invalid engineering directory")
    config = read(manifest)
    validate_manifest(config)
    names = config["sources"]
    original = config
    if DESIGN_SET in names:
        design = root / "design"
        if design.is_symlink() or not design.is_dir():
            raise ValueError("invalid design directory")
        config = expand_design(config, ("engineering/design/" + regular(p).name for p in design.iterdir()))
        names = config["sources"]
    hashes, staged = {}, []
    for index, name in enumerate(names):
        path = root / name
        if path.resolve() != path:
            raise ValueError("source path contains a link")
        raw = regular(path).read_bytes()
        validate_hdl(name, raw)
        hashes[name] = hashlib.sha256(raw).hexdigest()
        local = f"src_{index:04d}{path.suffix}"
        if dest:
            (dest / local).write_bytes(raw)
        staged.append(local)
    if {name.split("/")[0] for name in names} != {"design", "verification"}:
        raise ValueError("both design and verification sources are required")
    return config, staged, digest([original, hashes])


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
        raise Failure("missing completion marker for " + mode, "INSUFFICIENT_EVIDENCE")
    return events


def stimulus_digest(lines, config, seed):
    """Hash sampled DUT inputs only. Ignore labels, timestamps and simulator banners."""
    value = hashlib.sha256()
    bound = sampled = False
    for raw in lines:
        line = raw.strip()
        if line.startswith("HARNESS_RUN"):
            if bound or line != f"HARNESS_RUN {config} {seed}":
                raise Failure("mismatched or duplicate HARNESS_RUN", "INVALID_EVIDENCE")
            bound = True
        elif line.startswith("HARNESS_STIMULUS"):
            match = re.fullmatch(r"HARNESS_STIMULUS ([0-9a-fA-F]+)", line)
            if not match:
                raise Failure("invalid sampled DUT input", "INVALID_EVIDENCE")
            # Fixed-width packed vectors. Formatting differences cannot create a new sequence.
            value.update((match[1].lower().lstrip("0") or "0").encode() + b"\n")
            sampled = True
    if not bound or not sampled:
        raise Failure("missing HARNESS_RUN or sampled DUT inputs", "INSUFFICIENT_EVIDENCE")
    return value.hexdigest()


def check_results(log, expected, profile=None):
    return check_events(markers(log, "simulate"), expected, profile)


def check_events(events, expected, profile=None, *, partial=False):
    """同一标记协议用于完整回归与变异时由首个失败检查终止的仿真。"""
    results = {}
    witnesses = set()
    scenarios = set()
    if profile is not None:
        profile["stimulus_sha256"] = stimulus_digest(events, profile["config"], profile["seed"])
        profile["stimulus_log"] = "vcs/simulate.log"
    for line in events:
        if profile is not None and line.startswith(("HARNESS_RUN ", "HARNESS_STIMULUS ")):
            continue
        scenario = re.fullmatch(rf"HARNESS_SCENARIO (SC-[0-9]{{3,6}}) ({ID}) [1-9][0-9]{{0,18}}", line)
        if scenario:
            if scenario[2] not in expected or scenario[1] in scenarios:
                raise Failure("unknown checker or duplicate HARNESS_SCENARIO", "INVALID_EVIDENCE")
            scenarios.add(scenario[1])
            continue
        witness = re.fullmatch(rf"HARNESS_WITNESS ({ID}) ({ID}) [1-9][0-9]{{0,18}}", line)
        if witness:
            if witness[2] not in expected or witness.groups() in witnesses:
                raise Failure("unknown checker or duplicate HARNESS_WITNESS", "INVALID_EVIDENCE")
            witnesses.add(witness.groups())
            continue
        match = re.fullmatch(rf"HARNESS_CHECK ({ID}) (PASS|FAIL)", line)
        if not match or match[1] in results:
            raise Failure("unexpected or duplicate regression marker", "INVALID_EVIDENCE")
        results[match[1]] = match[2]
    if not expected or set(results) - set(expected) or (not partial and set(results) != set(expected)):
        raise Failure("regression checker IDs do not match required_checks", "INSUFFICIENT_EVIDENCE")
    return results


def dashboard(path):
    return dashboard_scores(regular(path).read_text())


def dashboard_scores(text):
    """Only accept the design-wide URG table. Never substitute SCORE for LINE/GROUP."""
    lines = [line.strip(" \t|").upper() for line in text.splitlines()]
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
        diagnostic = source_error = behavior = False
        with regular(log).open(errors="replace") as stream:
            for line in stream:
                if LICENSE_ERROR.search(line):
                    raise Failure(f"license failure, exit {proc.returncode}, see {name}", "LICENSE_ERROR")
                if DIAGNOSTIC.match(line):
                    diagnostic = True
                if HDL_ERROR.search(line):
                    source_error = True
                if re.match(r"^\s*(?:HARNESS_CHECK \S+ FAIL|UVM_(?:ERROR|FATAL)\b|Fatal:)", line):
                    behavior = True
        if proc.returncode or diagnostic:
            kind = "TOOL_ERROR"
            if argv[0] == "vcs" and source_error:
                kind = "COMPILE_ERROR"
            elif argv[0] == "./simv" and behavior:
                kind = "BEHAVIOR_FAILURE"
            raise Failure(f"{argv[0]} exited {proc.returncode}, see {name}", kind)
        if log.stat().st_size == 0:
            raise ValueError("empty log: " + name)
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
            raise Failure("VCS did not produce an executable simv", "TOOL_ERROR")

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
                            *self.seed_args], f"selftest_{i}.log")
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
        log = self.run(["./simv", *CM, "-cm_name", "harness", "+HARNESS_MODE=simulate", *self.seed_args],
                       "simulate.log")
        checks = check_results(log, self.acceptance["required_checks"], self.result if self.matrix else None)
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
        profile = dict(self.profile) if self.matrix else None
        if (read(inputs / "completed.json") != expected or simulation["status"] != "PASS"
                or len(commands) != 2 or any(c["exit_code"] != 0 for c in commands)
                or "FAIL" in check_results(log, self.acceptance["required_checks"], profile).values()
                or any(simulation.get(k) != v for k, v in (profile or {}).items())):
            raise ValueError("simulation evidence does not match the approved inputs")
        targets = self.acceptance["coverage_targets"]
        if self.matrix:
            targets = [t for t in targets if t["config"] == self.profile["config"]]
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
            self.result.update(status="FAIL", error_kind="COVERAGE_FAILURE",
                               reason="below coverage target: " + ", ".join(below))

    def select_profile(self, job):
        """Select the compiled top as well as the simulator and TB seeds."""
        default = self.config.get("config", "default")
        seed = self.config.get("seed", 1)
        self.matrix = self.tool in ("simulate", "coverage") and "regression_matrix" in self.acceptance
        if self.matrix:
            config, seed = identifier(job["config"]), job["seed"]
            matrix = {row["config"]: row["seeds"] for row in self.acceptance["regression_matrix"]}
            tops = self.config.get("config_tops", {default: self.config["top"]})
            if (config not in matrix or not set(matrix).issubset(tops) or type(seed) is not int
                    or not 0 < seed < 2**31 or seed not in matrix[config] and job.get("additional_seed") is not True):
                raise ValueError("invalid or unsupported regression profile")
            # The trusted host may append a reviewed seed without changing the frozen contract.
            self.config.update(top=tops[config], config=config, seed=seed)
            self.profile = dict(config=config, seed=seed)
            self.binding.update(self.profile)
            self.result.update(self.profile)
        elif "config" in job or "seed" in job:
            raise ValueError("regression profile requires a matrix and a simulation or coverage job")
        self.seed_args = ["+ntb_random_seed=" + str(seed)]
        if "regression_matrix" in self.acceptance:
            self.seed_args += ["+HARNESS_SEED=" + str(seed), "+HARNESS_CONFIG=" + self.config.get("config", default)]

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
            self.select_profile(job)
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
            if isinstance(exc, Failure):
                kind = exc.kind
            elif isinstance(exc, subprocess.TimeoutExpired):
                kind = "TIMEOUT"
            elif isinstance(exc, OSError):
                kind = "TOOL_ERROR"
            else:
                kind = "INVALID_EVIDENCE"
            # Legacy consumers distinguish a completed tool's failing exit from failure to run.
            # The host uses error_kind to route ambiguous exits away from source-code repair.
            status = "FAIL" if isinstance(exc, Failure) and kind != "LICENSE_ERROR" else "INFRA_ERROR"
            self.result.update(status=status, reason=str(exc), error_kind=kind)
            self.result["checks"].append(dict(id="VCS-ADAPTER-ERROR", status="FAIL", evidence=list(self.evidence)))
            # A fail-fast TB does not produce completed.json. Bind the negative
            # result to the staged mutant and its logs without claiming coverage.
            if kind == "BEHAVIOR_FAILURE" and self.tool == "simulate" and job.get("mutation_id"):
                self.result["checks"][-1]["evidence"].append("vcs/mutation.json")
                save(self.run_dir / "mutation.json", self.receipt(self.run_dir, None, self.commands, self.result))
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
