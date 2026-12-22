#!/usr/bin/env python3
"""在 EDA 容器内调用部署者提供的适配程序，并保留完整运行状态。

适配程序从 HARNESS_SOURCE 读工程，将规范化结果写 HARNESS_RESULT。
它必须自行解析真实工具结果；工具退出 0 而没有结果 JSON 也视为基础设施错误。
"""
import json
import os
from pathlib import Path
import re
import subprocess


INFRA_KINDS = frozenset({"NOT_RUN", "BLOCKED", "TIMEOUT", "TOOL_ERROR", "LICENSE_ERROR",
                         "INVALID_EVIDENCE", "INSUFFICIENT_EVIDENCE"})


def error_kind(reason, default="TOOL_ERROR"):
    """Fallback for host exceptions and adapters predating structured failures."""
    if re.search(r"\blicen[cs]e\b|flex(?:lm|net)|许可证|许可(?:失败|异常|不足|不可用)", reason, re.I):
        return "LICENSE_ERROR"
    if re.search(r"timed?\s*out|超时|超过已批准时限", reason, re.I):
        return "TIMEOUT"
    return default


def normalize(value, code):
    if not isinstance(value, dict):
        raise ValueError("适配器结果须为 JSON 对象")
    if code and value.get("status") == "PASS":
        value.update(status="INFRA_ERROR", error_kind="TOOL_ERROR",
                     reason=f"适配器非零退出 {code}，原因为 {value.get('reason', '')}")
    if value.get("status") in ("FAIL", "INFRA_ERROR"):
        kind = result_kind(value)
        if kind in INFRA_KINDS:
            value["status"] = "INFRA_ERROR"
        value["error_kind"] = kind
    return value


def result_kind(value):
    """A failing process alone is not evidence of a behavioral defect."""
    default = "TOOL_ERROR"
    if value["status"] == "FAIL":
        if any(row.get("status") == "FAIL" for key in ("checks", "selftests")
               for row in (value.get(key) or []) if isinstance(row, dict)):
            default = "BEHAVIOR_FAILURE"
        elif value.get("coverage"):
            default = "COVERAGE_FAILURE"
    return error_kind(str(value.get("reason", "")), value.get("error_kind", default))


def main():
    job = json.loads(Path('/job/job.json').read_text())
    output = Path('/work/result.json')
    command = job['command']
    if not command:
        raise SystemExit('未配置真实 EDA 适配程序')
    mapping = {'source':'/source','work':'/work','result':str(output),'job':'/job/job.json'}
    # 仅替换四个已知占位符，保留 Tcl 等工具参数本身的花括号语法。
    argv = []
    for arg in command:
        for key,value in mapping.items():
            arg = arg.replace('{'+key+'}',value)
        argv.append(arg)
    env = dict(os.environ, HARNESS_SOURCE='/source', HARNESS_RESULT=str(output), HARNESS_JOB='/job/job.json')
    try:
        with open('/work/tool.stdout.log','wb') as stdout, open('/work/tool.stderr.log','wb') as stderr:
            result = subprocess.run(argv, stdout=stdout, stderr=stderr, env=env, timeout=job['timeout_seconds'])
        if output.exists():
            value = normalize(json.loads(output.read_text()), result.returncode)
        else:
            kind = 'TOOL_ERROR' if result.returncode else 'INSUFFICIENT_EVIDENCE'
            with open('/work/tool.stderr.log', errors='replace') as stream:
                for line in stream:
                    kind = error_kind(line, kind)
                    if kind == 'LICENSE_ERROR':
                        break
            value = dict(status='INFRA_ERROR', error_kind=kind, checks=[], coverage=[], selftests=[],
                         reason=f'适配器退出 {result.returncode}，未生成规范化结果，见 tool.stderr.log')
        output.write_text(json.dumps(value,ensure_ascii=False,indent=2))
    except (OSError,ValueError,TypeError,subprocess.TimeoutExpired) as exc:
        # Preserve an incomplete adapter result as evidence before normalizing the error.
        if output.exists():
            output.replace('/work/partial-result.json')
        kind = ('TIMEOUT' if isinstance(exc, subprocess.TimeoutExpired) else
                'INVALID_EVIDENCE' if isinstance(exc, (ValueError,TypeError)) else 'TOOL_ERROR')
        output.write_text(json.dumps(dict(status='INFRA_ERROR', reason=str(exc), error_kind=kind,
                                          checks=[], coverage=[], selftests=[])))


if __name__ == '__main__':
    main()
