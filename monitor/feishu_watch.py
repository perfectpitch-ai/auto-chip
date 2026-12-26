"""在本机通过 SSH 转发的只读监控端口观察一个 Fastone 运行。"""
import argparse
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
import re
import sys
import time


def snapshot(port):
    # 仅直连回环地址。HTTPConnection 不读代理设置，也不会自动跟随重定向。
    conn = HTTPConnection('127.0.0.1', port, timeout=10)
    try:
        conn.request('GET', '/api/status')
        response = conn.getresponse()
        if response.status == 503:
            raise OSError('监控暂不可用')
        if response.status != 200:
            raise ValueError('监控请求未通过')
        limit = 16 * 1024 * 1024
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError('监控状态文件过大')
        if response.length:
            raise OSError('未读完监控响应')
        try:
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError('监控状态格式无效') from None
    finally:
        conn.close()


def watch(port, run_id, notify, *, dry_run=False):
    if not 1 <= port <= 65535 or not re.fullmatch(r'run-[0-9a-f]{16}', run_id):
        raise ValueError('请检查本地端口和运行编号')
    failures = 0
    while True:
        try:
            data = snapshot(port)
        except (HTTPException, OSError):
            failures += 1
            if failures >= 5:
                raise ValueError('连续 5 次无法连接监控，请检查 SSH 转发') from None
        else:
            failures = 0
            if (not isinstance(data, dict) or data.get('run_id') != run_id
                    or data.get('flow') != 'collab' or data.get('demo') is not False):
                raise ValueError('监控与指定运行不符，或该运行是演示')
            if data.get('status') == 'COMPLETE':
                return 'complete'
            book = data.get('collab')
            review = book.get('review_status') if isinstance(book, dict) else None
            if not isinstance(review, dict) or type(review.get('limit')) is not int or review['limit'] != 3:
                raise ValueError('监控未提供三轮评审状态')
            if 'stop_id' in review:
                stop = review['stop_id']
                if (data.get('status') != 'NEEDS_HUMAN' or type(review.get('round')) is not int
                        or review['round'] != 3 or not isinstance(stop, str) or not re.fullmatch('[0-9a-f]{64}', stop)):
                    raise ValueError('评审停点无效')
                return notify(run_id, dry_run=dry_run)
        time.sleep(10)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, required=True, help='本机 SSH 转发端口')
    parser.add_argument('--run-id', required=True, help='监控页显示的运行编号')
    parser.add_argument('--dry-run', action='store_true', help='达到上限时仅预览请求')
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'framework'))
    from feishu_review import notify
    try:
        result = watch(args.port, args.run_id, notify, dry_run=args.dry_run)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(result)
    if result == 'disabled':
        print('请先在本机执行 python3 -B framework/feishu_review.py --enable', file=sys.stderr)
    return 0 if result in ('complete', 'sent', 'already_sent', 'dry_run') else 1


if __name__ == '__main__':
    sys.exit(main())
