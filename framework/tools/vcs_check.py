"""作者容器内的单侧编译客户端。仅传本侧文本，不接受路径或命令参数。"""
import json
import os
from pathlib import Path
import tempfile
import time


def check(root):
    task = json.loads((root / 'input/task.json').read_text())
    side, = [s for s in ('design', 'verification') if 'engineering/' + s + '/*' in task['outputs']]
    folder = root / 'outbox/engineering' / side
    files = {p.relative_to(folder).as_posix(): p.read_bytes().decode('utf-8')
             for p in folder.rglob('*') if p.is_file() and
             (p.suffix in ('.v', '.sv') or (side == 'verification' and p.name == 'vcs.json'))}
    if not files:
        raise ValueError('先把本侧完整源码写入 ' + str(folder))
    work = root / 'work'
    for number in (1, 2):
        request = work / f'.vcs-{number}.json'
        reply = work / f'.vcs-{number}.reply'
        if request.exists():
            if json.loads(request.read_bytes()) != files:
                continue
        else:
            with tempfile.NamedTemporaryFile(dir=work, delete=False) as out:
                out.write(json.dumps(files, ensure_ascii=False).encode())
            os.replace(out.name, request)
        # 由运行本次任务的 Agent 容器时限和独立 EDA 时限约束。
        while not reply.exists():
            time.sleep(0.2)
        return json.loads(reply.read_bytes())
    raise ValueError('本次两次编译额度已用完，请报告阻塞')


if __name__ == '__main__':
    result = check(Path(__file__).resolve().parents[1])
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result['passed'] else 1)
