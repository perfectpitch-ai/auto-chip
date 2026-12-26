"""Feishu tests never read a real profile or send a message."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import feishu_review as dm
import harness

RUN = 'run-0123456789abcdef'
WAIT = dict(category='review_limit', review_round=3, review_limit=3, reason='private source text')
STOP = dict(flow='collab', run_id=RUN, status='NEEDS_HUMAN', wait=WAIT)


class ReviewAlerts(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.block = Path(directory.name)
        home = self.block/'local'
        self.uid = 'ou_test_self'
        self.calls = []
        self.outcome = dict(ok=True, identity='bot')
        for p in (patch.object(dm, 'HOME', home), patch.object(dm, 'OWNER', home/'owner.sha256'),
                  patch.object(dm, '_cli', self.cli)):
            p.start()
            self.addCleanup(p.stop)

    def cli(self, *args):
        if args == ('auth', 'status', '--json'):
            return dict(appId='app', brand='feishu',
                        identities=dict(bot=dict(available=True), user=dict(openId=self.uid)))
        self.calls.append(args)
        if '--dry-run' in args:
            return dict(ok=True, identity='bot', dry_run=True,
                        data=dict(api=[dict(params=dict(receive_id_type='open_id'),
                                            body=dict(receive_id=self.uid))]))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def enable(self):
        with patch.object(sys, 'argv', ['feishu_review.py', '--enable']), redirect_stdout(io.StringIO()):
            dm.main()
        self.assertNotIn(self.uid, dm.OWNER.read_text())
        self.assertIn('--dry-run', self.calls.pop())

    def test_opt_in_and_account_binding(self):
        self.assertEqual(dm.notify(RUN), 'disabled')
        self.enable()
        self.uid = 'ou_someone_else'
        self.assertEqual(dm.notify(RUN), 'account_changed')
        self.assertEqual(dm.notify(RUN + '\nhello'), 'invalid_run')
        self.assertEqual(self.calls, [])

    def test_exact_stop_only(self):
        self.enable()
        for state in (dict(STOP, flow='classic'), dict(STOP, status='COMPLETE'),
                      dict(STOP, wait=None), dict(STOP, wait=dict(WAIT, category='execution')),
                      dict(STOP, wait=dict(WAIT, review_limit=2, review_round=2)),
                      dict(STOP, wait=dict(WAIT, review_round=2))):
            dm.after_run(state, self.block)
            self.assertNotIn('feishu_notification', state)
        (self.block/'DEMO_ONLY.txt').touch()
        dm.after_run(dict(STOP), self.block)
        self.assertEqual(self.calls, [])

    def test_direct_and_relay_share_receipt_but_dry_run_does_not_consume_it(self):
        self.enable()
        self.assertEqual(dm.notify(RUN, dry_run=True), 'dry_run')
        self.assertIn('--dry-run', self.calls.pop())
        result = dict(STOP)
        dm.after_run(result, self.block)
        self.assertEqual(result['feishu_notification'], 'sent')
        self.assertEqual(dm.notify(RUN), 'already_sent')
        request, = self.calls
        self.assertEqual(request[:6], ('im', '+messages-send', '--as', 'bot', '--user-id', self.uid))
        self.assertNotIn('--chat-id', request)
        self.assertNotIn('private source text', str(request))
        self.assertIn('第三轮', request[request.index('--text') + 1])
        self.assertEqual(request[request.index('--idempotency-key') + 1], 'review-limit-' + RUN)

    def test_failure_does_not_change_stop_or_retry(self):
        self.enable()
        for i, (expected, outcome) in enumerate([
                ('failed', dict(ok=False)), ('failed', subprocess.CalledProcessError(10, 'lark-cli')),
                ('unconfirmed', subprocess.TimeoutExpired('lark-cli', 10))]):
            self.outcome = outcome
            run_id = 'run-%016x' % i
            result = dict(STOP, run_id=run_id)
            dm.after_run(result, self.block)
            self.assertEqual(result, dict(STOP, run_id=run_id, feishu_notification=expected))
            self.assertEqual(dm.notify(run_id), expected)
            self.assertEqual(len(self.calls), i+1)

    def test_cli_run_calls_after_stop_and_status_is_read_only(self):
        self.enable()
        with patch.object(harness, 'Controller') as controller:
            instance = controller.return_value
            instance.agent_backend = instance.eda_backend = None
            instance.run.return_value = dict(STOP)
            instance.summary.return_value = dict(STOP)
            for cmd in ('status', 'run', 'status', 'run'):
                output = io.StringIO()
                with redirect_stdout(output):
                    code = harness.main([cmd, '--block', str(self.block)])
                self.assertEqual(code, 2)
                body = json.loads(output.getvalue())
                self.assertEqual(body['status'], 'NEEDS_HUMAN')
                if cmd == 'status':
                    self.assertNotIn('feishu_notification', body)
        self.assertEqual(len(self.calls), 1)
