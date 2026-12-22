#!/usr/bin/env python3
"""在 EDA 容器内调用部署者提供的适配程序，并保留完整运行状态。

适配程序从 HARNESS_SOURCE 读工程，将规范化结果写 HARNESS_RESULT。
它必须自行解析真实工具结果；工具退出 0 而没有结果 JSON 也视为基础设施错误。
"""
import json
import os
from pathlib import Path
import subprocess
import sys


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
        value = json.loads(output.read_text()) if output.exists() else {
            'status':'INFRA_ERROR','reason':'适配程序未生成规范化结果','checks':[],'coverage':[],'selftests':[]}
        # 非零退出不能被适配输出中的 PASS 掩盖。
        if result.returncode and value.get('status') == 'PASS':
            value['status']='FAIL'; value['reason']='工具非零退出: '+str(result.returncode)
        output.write_text(json.dumps(value,ensure_ascii=False,indent=2))
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
        # Preserve an incomplete adapter result as evidence before normalizing the error.
        if output.exists():
            output.replace('/work/partial-result.json')
        output.write_text(json.dumps({'status':'INFRA_ERROR','reason':str(exc),'checks':[],'coverage':[],'selftests':[]}))


if __name__ == '__main__':
    main()
