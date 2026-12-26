"""Host-only, opt-in Feishu DM to the owner of this machine's bound CLI profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


HOME = Path.home() / '.config/auto-chip/feishu-review'
OWNER = HOME / 'owner.sha256'
RUN_ID = re.compile(r'run-[0-9a-f]{16}')


def _cli(*args):
    env = dict(os.environ, LARKSUITE_CLI_NO_UPDATE_NOTIFIER='1', LARKSUITE_CLI_NO_SKILLS_NOTIFIER='1')
    result = subprocess.run(['lark-cli', *args], stdin=subprocess.DEVNULL, capture_output=True,
                            cwd=Path.home(), env=env, timeout=10, check=True)
    return json.loads(result.stdout)


def _owner():
    profile = _cli('auth', 'status', '--json')
    identities = profile['identities']
    user_id = identities['user']['openId']
    if (profile['brand'] != 'feishu' or not identities['bot']['available']
            or not re.fullmatch(r'ou_[a-zA-Z0-9_-]+', user_id)):
        raise ValueError('需在本机配置飞书机器人并绑定本人的飞书账号')
    fingerprint = hashlib.sha256((profile['appId'] + '/' + user_id).encode()).hexdigest()
    return user_id, fingerprint


def _send(user_id, run_id, dry_run):
    # Never pass through model text, paths, project names or report contents.
    text = ('【Auto-Chip】第三轮评审仍有必修问题，已停止自动返修。\n'
            f'运行 {run_id}\n请在监控页查看「人工介入说明」。')
    result = _cli('im', '+messages-send', '--as', 'bot', '--user-id', user_id, '--text', text,
                  '--idempotency-key', 'review-limit-' + run_id, *(['--dry-run'] if dry_run else []))
    if result.get('ok') is not True or result.get('identity') != 'bot':
        return 'failed'
    if dry_run:
        request, = result['data']['api']
        if (result.get('dry_run') is not True or request['params']['receive_id_type'] != 'open_id'
                or request['body']['receive_id'] != user_id):
            return 'failed'
        return 'dry_run'
    return 'unconfirmed' if result.get('dry_run') else 'sent'


def notify(run_id, *, dry_run=False):
    """One attempt per run across repeated CLI calls and local monitor relays."""
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        return 'invalid_run'
    try:
        if not OWNER.is_file():
            return 'disabled'
        receipt = HOME / run_id
        if not dry_run and receipt.exists():
            return _previous(receipt)
        user_id, fingerprint = _owner()
        if OWNER.read_text().strip() != fingerprint:
            return 'account_changed'
        if dry_run:
            return _send(user_id, run_id, True)
        # A crash after the provider accepts a message must not trigger a resend.
        try:
            with receipt.open('x') as stream:
                stream.write('unconfirmed')
        except FileExistsError:
            return _previous(receipt)
        try:
            status = _send(user_id, run_id, False)
        except subprocess.CalledProcessError:
            status = 'failed'
        except (subprocess.TimeoutExpired, ValueError, TypeError, KeyError, AttributeError):
            status = 'unconfirmed'
        receipt.write_text(status)
        return status
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        return 'failed'


def _previous(receipt):
    status = receipt.read_text().strip()
    return {'sent': 'already_sent', 'failed': 'failed'}.get(status, 'unconfirmed')


def after_run(result, block):
    """Called after the scheduler persisted the stop. No hook in status, tests or agents."""
    wait = result.get('wait') or {}
    if (result.get('flow') == 'collab' and result.get('status') == 'NEEDS_HUMAN'
            and wait.get('category') == 'review_limit'
            and wait.get('review_round') == wait.get('review_limit') == 3
            and not (block/'DEMO_ONLY.txt').exists()):
        result['feishu_notification'] = notify(result.get('run_id'))


def main():
    parser = argparse.ArgumentParser(description='绑定本机飞书机器人，仅向当前用户私信第三轮评审停机提醒。')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--enable', action='store_true', help='预演并绑定当前账号，不发送消息')
    mode.add_argument('--disable', action='store_true', help='关闭本机提醒')
    args = parser.parse_args()
    if args.disable:
        OWNER.unlink(missing_ok=True)
        print('已关闭本机飞书评审通知')
        return
    try:
        user_id, fingerprint = _owner()
        if _send(user_id, 'run-0000000000000000', True) != 'dry_run':
            raise ValueError('飞书收件人核验失败')
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        if OWNER.exists() and OWNER.read_text().strip() != fingerprint:
            raise ValueError('已有其他账号绑定')
        OWNER.write_text(fingerprint + '\n')
        print('飞书私信预演通过，已绑定本机账号。未发送消息。')
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        parser.error('无法绑定。请检查 lark-cli 账号、机器人状态、已有绑定及本机目录权限。')


if __name__ == '__main__':
    main()
