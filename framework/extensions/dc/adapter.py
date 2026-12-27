"""Isolated check_synthesis adapter. No host execution or fallback metrics."""
import json
import math
import os
from pathlib import Path
import re
import subprocess

REPORTS = ('design.rpt', 'constraints.rpt', 'qor.rpt', 'timing.rpt', 'area.rpt', 'rules.rpt',
           'limits.txt', 'dc.log')
NUMBER = r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?'


def number(value):
    if not re.fullmatch(NUMBER, value) or not math.isfinite(float(value)):
        raise ValueError('invalid metric')
    return float(value)


def field(text, name):
    rows = re.findall(r'(?mi)^[ \t]*' + re.escape(name) + r'[ \t]*:[ \t]*(\S+)[ \t]*$', text)
    if len(rows) != 1:
        raise ValueError('missing or ambiguous ' + name)
    return number(rows[0])


def parse(reports):
    if any(not reports[name].strip() for name in REPORTS):
        raise ValueError('empty DC report')
    if not re.search(r'(?m)^AUTOCHIP_DC_COMPLETE\s*$', reports['dc.log']) or any(
            re.search(r'(?im)^\s*(?:fatal|error)\s*:', text) for text in reports.values()):
        raise ValueError('incomplete DC execution')
    if any(re.search(r'(?im)^\s*warning\s*:', reports[name])
           for name in ('constraints.rpt', 'design.rpt')):
        raise ValueError('check_design/check_timing requires investigation')
    if not re.search(r'(?im)^\s*Report\s*:\s*constraint\b', reports['rules.rpt']):
        raise ValueError('unrecognized report_constraint format')
    scale, budget, floor, clocks = map(number, reports['limits.txt'].split())
    area = field(reports['area.rpt'], 'Total cell area')
    if min(scale, budget, area, clocks) <= 0 or not clocks.is_integer() or floor < 0:
        raise ValueError('invalid units or site limits')
    groups = re.split(r'(?im)^\s*Timing Path Group\s+', reports['qor.rpt'])[1:]
    if not groups or len(re.findall(r'(?im)^\s*Scenario\s+', reports['qor.rpt'])) > 1:
        raise ValueError('expected single-scenario report_qor')
    slacks, losses, violations = [], [], 0
    for group in groups:
        wns = field(group, 'Critical Path Slack')
        tns = field(group, 'Total Negative Slack')
        count = field(group, 'No. of Violating Paths')
        if (count < 0 or not count.is_integer() or tns > 0 or
                (not count and (wns < 0 or tns < 0)) or (count and wns > 0)):
            raise ValueError('inconsistent group metrics')
        slacks.append(wns * scale)
        losses.append(tns * scale)
        violations += int(count)
    paths = re.findall(r'(?im)^\s*slack\s+\((MET|VIOLATED)\)\s+(\S+)\s*$', reports['timing.rpt'])
    if not paths or any((label.upper() == 'MET' and number(value) < 0)
                        or (label.upper() == 'VIOLATED' and number(value) > 0) for label, value in paths):
        raise ValueError('missing or inconsistent setup paths')
    worst = min(min(slacks), min(number(v) for _, v in paths) * scale)
    total = sum(losses)
    if not all(map(math.isfinite, [worst, total])):
        raise ValueError('metric out of range')
    return dict(wns_ns=worst, tns_ns=total, area=area, violating_paths=violations,
                groups=len(groups), clocks=int(clocks), max_area=budget, min_wns_ns=floor,
                timing_met=worst >= floor and not violations and total == 0
                and all(label.upper() == 'MET' for label, _ in paths),
                area_met=area <= budget, rules_met='VIOLATED' not in reports['rules.rpt'].upper())


def run(work):
    target = work/'dc'
    target.mkdir()  # Refuse stale output or preloaded setup files.
    (target/'worklib').mkdir()
    with (target/'dc.log').open('xb') as log:
        outcome = subprocess.run(['dc_shell', '-f', str(Path(__file__).with_name('synth.tcl'))],
                                 cwd=target, stdout=log, stderr=subprocess.STDOUT)
    log = (target/'dc.log').read_text(errors='replace')
    if re.search(r'(?i)license.*(?:fail|denied|unavailable)|cannot check out', log):
        raise RuntimeError('LICENSE_ERROR')
    if outcome.returncode:
        raise RuntimeError('TOOL_ERROR')
    metrics = parse({name: (target/name).read_text(errors='replace') for name in REPORTS})
    (target/'metrics.json').write_text(json.dumps(metrics, allow_nan=False))
    proof = ['dc/' + name for name in (*REPORTS, 'metrics.json')]
    checks = [dict(id='dc.' + key, status='PASS' if metrics[key] else 'FAIL', evidence=proof)
              for key in ('timing_met', 'area_met', 'rules_met')]
    failed = [row['id'] for row in checks if row['status'] != 'PASS']
    if failed:
        return dict(status='FAIL', checks=checks, reason=', '.join(failed), error_kind='IMPLEMENTATION_MISMATCH')
    return dict(status='PASS', checks=checks, reason='')


def main():
    output = Path(os.environ['HARNESS_RESULT'])
    try:
        result = run(output.parent)
    except (OSError, RuntimeError, ValueError) as exc:
        code = (str(exc) if isinstance(exc, RuntimeError) else
                'TOOL_ERROR' if isinstance(exc, OSError) else 'INVALID_EVIDENCE')
        # Preserve any reports from this failed job. A process exit cannot stand in for a check.
        paths = [] if isinstance(exc, FileExistsError) else [
            'dc/' + n for n in REPORTS if (output.parent/'dc'/n).is_file()]
        checks = [dict(id='dc.execution', status='FAIL', evidence=paths)] if paths else []
        result = dict(status='INFRA_ERROR', error_kind=code, reason=str(exc), checks=checks)
    output.write_text(json.dumps(dict(result, coverage=[], selftests=[]), allow_nan=False))


if __name__ == '__main__':
    main()
