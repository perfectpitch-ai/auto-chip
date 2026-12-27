"""Generate port-only tests, run RTL in Icarus, and score whole scenario groups."""
import hashlib
import importlib.util
import re
import subprocess
from pathlib import Path

BASE = Path(__file__).resolve().parent
WEIGHTS = dict(interface=10, basic=20, edge=20, timing=20, reset=10, stress=20)
LABELS = dict(interface="接口", basic="基本功能", edge="边界", timing="时序与并发",
              reset="复位与恢复", stress="随机压力")
SEEDS = (1, 17, 20261225)
COMB_WEIGHTS = dict(interface=10, basic=20, edge=20, lanes=20, saturation=10, stress=20)
NAMES = {"rtl8": ("01_sat_alu", "02_event_csr", "03_rr_arb", "04_fifo", "05_mac",
                  "06_packet", "07_banked_mem", "08_rob"),
         "ppt5": ("09_second", "10_sequence", "12_restoring", "13_torus", "14_gshare")}
NAMES["public"] = NAMES["rtl8"] + NAMES["ppt5"]
SUITES = (*NAMES, "ppt6", "all")


def suite_names(suite):
    if suite in NAMES:
        return NAMES[suite]
    if suite not in SUITES:
        raise ValueError("未知题集 " + str(suite))
    # Keep historical 6/14 denominators. Never silently substitute the public subset.
    extra = BASE / "extra"
    local = [p for p in extra.glob("11_*") if p.is_dir()]
    if (len(local) != 1 or local[0].is_symlink() or not (local[0] / "case.py").is_file()
            or not (extra / "manifest.json").is_file()):
        raise ValueError("ppt6 / all 需要完整的本地授权题包，请使用 ppt5 或 public")
    return (NAMES["rtl8"] if suite == "all" else ()) + tuple(sorted((*NAMES["ppt5"], local[0].name)))


def load_cases(suite="rtl8"):
    cases = {}
    for name in suite_names(suite):
        path = BASE / ("cases" if name in NAMES["rtl8"] else "extra") / name / "case.py"
        spec = importlib.util.spec_from_file_location(name, path)
        case = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(case)
        case.directory = path.parent
        case.name = name
        case.golden = path.with_name(case.TOP + ".sv")
        case.spec = path.with_name("BlockSPEC.md")
        case.combo = getattr(case, "COMBINATIONAL", False)
        case.weights = COMB_WEIGHTS if case.combo else WEIGHTS
        if not case.spec.is_file() or not case.golden.is_file() or len(case.MUTATIONS) != 3:
            raise ValueError("题库不完整 " + name)
        cases[name] = case
    return cases


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def packed(ports, values):
    if len(ports) != len(values):
        raise ValueError("模型输出数量有误")
    out = 0
    for width, value in zip(ports.values(), values):
        if not 0 <= value < 1 << width:
            raise ValueError((ports, values))
        out = (out << width) + value
    return out


def unpack(ports, bits):
    values = {}
    for name, width in ports.items():
        part, bits = bits[:width], bits[width:]
        values[name] = part if set(part) - set("01") else hex(int(part, 2))
    if bits:
        raise ValueError("端口宽度有误")
    return values


def vectors(case, seeds, work):
    """Run directed groups once and a fresh stress sequence for every seed."""
    inputs = sum(case.INPUTS.values())
    outputs = sum(case.OUTPUTS.values())
    groups = []
    with (work / "vectors.hex").open("w") as stream:
        for index, seed in enumerate(seeds):
            last = None
            seen = set()
            for key, values, pre, post in case.trace(seed):
                if index and key != "stress":
                    if last:
                        break
                    continue
                if key != last:
                    if key in seen or (not case.combo and values[0] != getattr(case, "RST_ACTIVE", 0)):
                        raise ValueError("每组须从复位开始且保持连续")
                    seen.add(key)
                    last = key
                    groups.append(dict(group=key, seed=seed, cycles=0))
                    # The previous group is unrelated. Check this reset's post-edge only.
                    pre = None
                elif pre is None and not case.combo:
                    raise ValueError("模型缺沿前值")
                batch = groups[-1]
                batch["cycles"] += 1
                bits = ((len(groups) - 1) << 1) | int(pre is not None)
                bits = (bits << inputs) | packed(case.INPUTS, values)
                bits = (bits << outputs) | (0 if pre is None else packed(case.OUTPUTS, pre))
                bits = (bits << outputs) | packed(case.OUTPUTS, post)
                stream.write(f"{bits:x}\n")
            expected = {"stress"} if index else set(case.weights) - {"interface"}
            if not index and case.name.startswith("01_"):
                expected.add("exhaustive")
            if seen != expected:
                raise ValueError(f"{case.name} 场景缺失 {seen ^ expected}")
    (work / "oracle_tb.sv").write_text(testbench(case, inputs, outputs, groups))
    return groups


def testbench(case, ni, no, groups):
    declarations = []
    for kind, ports in (("reg", case.INPUTS), ("wire", case.OUTPUTS)):
        declarations += [f"{kind} [{width-1}:0] {name};" for name, width in ports.items()]
    clocks = [] if case.combo else ["clk"]
    connections = ", ".join(f".{n}({n})" for n in [*clocks, *case.INPUTS, *case.OUTPUTS])
    guard = getattr(case, "GUARD", "1'b1")
    sample = "#5; check_pins(1, want_post); #5;" if case.combo else """
      #3; if (check_pre) check_pins(0, want_pre);
      #2; clk = 1;
      #3; check_pins(1, want_post);
      #2; clk = 0;"""
    ins, outs = ", ".join(case.INPUTS), ", ".join(case.OUTPUTS)
    count = sum(s["cycles"] for s in groups)
    # Compare in four-state simulation. A missing final trailer is never a pass.
    return f"""
`timescale 1ns/1ps
module rtl8_oracle;
  reg clk;
  {' '.join(declarations)}
  {case.TOP} rtl8_dut ({connections});
  wire [{no-1}:0] got = {{{outs}}};
  reg [{ni-1}:0] driven;
  reg [{no-1}:0] want_pre, want_post;
  reg [{32+ni+2*no}:0] vectors [0:{count-1}];
  reg check_pre;
  integer i, g, seen, bad, failed;
  task automatic check_pins(input integer phase, input [{no-1}:0] want);
    begin
      if ({guard} && got !== want) begin
        if (bad == 0 && failed == 0)
          $display("R8_BAD %0d %0d %0d %b %b %b",g,seen+1,phase,driven,want,got);
        failed = 1;
      end
    end
  endtask
  initial begin
    $readmemh("vectors.hex", vectors);
    clk = 0; seen = 0; bad = 0;
    for (i=0; i<{count}; i=i+1) begin
      {{g,check_pre,driven,want_pre,want_post}} = vectors[i];
      {{{ins}}} = driven;
      failed = 0;
      {sample}
      bad = bad + failed;
      seen = seen + 1;
      if (i == {count-1} || vectors[i+1][{32+ni+2*no} -: 32] != g) begin
        $display("R8_RESULT %0d %0d %0d",g,seen,bad);
        seen = 0; bad = 0;
      end
    end
    $display("R8_DONE {count}");
    $finish;
  end
endmodule
"""


def check_ports(case, binary):
    """Icarus records elaborated port directions and widths in its VVP output."""
    ports = {}
    active = False
    signed = set()
    with binary.open(errors="replace") as stream:
        for line in stream:
            if ".scope " in line:
                active = f'.scope module, "rtl8_dut" "{case.TOP}"' in line
            elif active and ".port_info " in line:
                m = re.search(r'\.port_info \d+ /(\w+) (\d+) "([^"]+)"', line)
                if m:
                    direction, width, name = m.groups()
                    ports[name] = (direction, int(width))
            elif active and getattr(case, "SIGNED", None):
                m = re.search(r'\.(?:net|var)/(?:2)?s "([^"]+)"', line)
                if m:
                    signed.add(m[1])
    if not ports:
        raise RuntimeError("无法识别 Icarus 的端口元数据，请检查 Icarus 版本")
    expected = {name: ("INPUT", w) for name, w in case.INPUTS.items()}
    if not case.combo:
        expected["clk"] = ("INPUT", 1)
    expected.update({name: ("OUTPUT", w) for name, w in case.OUTPUTS.items()})
    if hasattr(case, "SIGNED") and signed.intersection(ports) != set(case.SIGNED):
        return f"signed 端口预期 {sorted(case.SIGNED)}，实际 {sorted(signed.intersection(ports))}"
    return ", ".join(f"{key} 预期 {expected.get(key)} 实际 {ports.get(key)}"
                     for key in sorted(set(ports) | set(expected)) if ports.get(key) != expected.get(key))


def fail(status, detail):
    return dict(status=status, detail=detail[:1500], score=0,
                dimensions=dict.fromkeys(WEIGHTS, 0), groups=[])


def evaluate(case, groups, log):
    results = []
    first = None
    done = False
    for line in log.splitlines():
        if not line.startswith("R8_"):
            continue
        fields = line.split()
        if line == "R8_DONE " + str(sum(g["cycles"] for g in groups)):
            done = True
        elif fields[0] == "R8_BAD":
            _, idx, cycle, phase, values, expected, actual = fields
            if int(idx) != len(results):
                raise ValueError("首错场景编号不符")
            want, got = unpack(case.OUTPUTS, expected), unpack(case.OUTPUTS, actual)
            first = dict(cycle=int(cycle), phase="组合" if case.combo else ("沿前" if phase == "0" else "沿后"),
                         inputs=unpack(case.INPUTS, values),
                         diff={k: [want[k], got[k]] for k in want if want[k] != got[k]})
        elif fields[0] == "R8_RESULT":
            idx, seen, bad = map(int, fields[1:])
            if (idx != len(results) or seen != groups[idx]["cycles"] or
                    not 0 <= bad <= seen or bool(first) != bool(bad)):
                raise ValueError("场景计数不一致")
            results.append(dict(groups[idx], failed_cycles=bad, first=first))
            first = None
    if len(results) != len(groups) or not done:
        return fail("incomplete", "仿真提前结束或缺少完整检查记录\n" + log[-500:])
    dims = dict(interface=100)
    for key in list(case.weights)[1:]:
        rows = [r for r in results if r["group"] == key or (key == "edge" and r["group"] == "exhaustive")]
        dims[key] = 100 * sum(not r["failed_cycles"] for r in rows) / len(rows)
    status = "pass" if min(dims.values()) == 100 else "mismatch"
    return dict(status=status, score=round(sum(dims[k]*w for k, w in case.weights.items()) / 100, 6),
                dimensions=dims, groups=results, detail="")


def simulate(case, groups, work, sources, timeout):
    """Compile only supplied HDL, never invoke project build scripts."""
    def command(args):
        return subprocess.run(args, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=timeout, text=True, errors="replace")
    try:
        if case.combo or getattr(case, "VERILOG_2001", False):
            syntax = command(["iverilog", "-g2001", "-s", case.TOP, "-tnull", *map(str, sources)])
            if syntax.returncode:
                return fail("compile", "Verilog-2001\n" + syntax.stdout)
        build = command(["iverilog", "-g2012", "-s", "rtl8_oracle", "-o", "sim.vvp",
                         *map(str, sources), "oracle_tb.sv"])
        if build.returncode:
            return fail("compile", build.stdout)
        error = check_ports(case, work / "sim.vvp")
        if error:
            return fail("interface", error)
        run = command(["vvp", "-n", "sim.vvp"])
        if run.returncode:
            return fail("runtime", run.stdout[-1500:])
        return evaluate(case, groups, run.stdout)
    except subprocess.TimeoutExpired as exc:
        return fail("timeout", f"{exc.cmd[0]} 超过 {timeout} 秒")
    except (IndexError, ValueError) as exc:
        return fail("incomplete", f"仿真记录异常 {exc}")


def lint(case, work, sources, timeout):
    try:
        check = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", case.TOP,
                                *map(str, sources)], cwd=work, capture_output=True,
                               text=True, errors="replace", timeout=timeout)
        detail = check.stderr
        for source in sources:
            detail = detail.replace(str(source), source.name)
        return dict(clean=check.returncode == 0, detail=detail[:1800])
    except subprocess.TimeoutExpired:
        return dict(clean=False, detail="lint 超时")


def calibrate(case, groups, work, timeout):
    result = simulate(case, groups, work, [case.golden], timeout)
    result["calibration"] = []
    original = case.golden.read_text()
    changed = work / case.golden.name
    for label, old, new in case.MUTATIONS:
        if original.count(old) != 1 or new == old:
            raise ValueError("变异定位不唯一 " + label)
        changed.write_text(original.replace(old, new))
        fault = simulate(case, groups, work, [changed], timeout)
        first = next((row for row in fault["groups"] if row["first"]), None)
        result["calibration"].append(dict(label=label, status=fault["status"],
                                          detail=fault["detail"], first=first, score=fault["score"],
                                          dimensions=fault["dimensions"]))
    return result
