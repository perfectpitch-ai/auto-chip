"""远程评审提醒仅用假消息接口和模拟的监控数据。"""
from unittest import TestCase
from unittest.mock import Mock, patch

import feishu_watch as watcher


RUN = 'run-0123456789abcdef'
REVIEW = dict(round=3, limit=3, stop_id='a' * 64)
STOP = dict(flow='collab', demo=False, run_id=RUN, status='NEEDS_HUMAN',
            wait='私有材料', collab=dict(review_status=REVIEW))


class WatchTests(TestCase):
    def setUp(self):
        self.send = Mock(return_value='sent')
        delay = patch.object(watcher.time, 'sleep')
        self.addCleanup(delay.stop)
        delay.start()

    def run_watch(self, *rows, dry_run=False):
        with patch.object(watcher, 'snapshot', side_effect=rows):
            return watcher.watch(8882, RUN, self.send, dry_run=dry_run)

    def test_transient_failure_then_stop_only_passes_bound_id(self):
        active = dict(STOP, status='RUNNING', collab=dict(review_status=dict(round=3, limit=3)))
        self.assertEqual(self.run_watch(TimeoutError(), active, dict(active, status='NEEDS_HUMAN'), STOP), 'sent')
        self.send.assert_called_once_with(RUN, dry_run=False)

    def test_dry_run_and_unsuccessful_send_are_terminal(self):
        for result in ('dry_run', 'failed', 'unconfirmed', 'disabled', 'already_sent'):
            self.send.reset_mock()
            self.send.return_value = result
            self.assertEqual(self.run_watch(STOP, STOP, dry_run=True), result)
            self.send.assert_called_once_with(RUN, dry_run=True)

    def test_read_failures_bounded_and_wrong_target_rejected(self):
        with self.assertRaisesRegex(ValueError, '连续 5 次'):
            self.run_watch(*([TimeoutError()] * 5), STOP)
        for edit in (dict(demo=True), dict(demo=0), dict(status='RUNNING'), dict(flow='classic'),
                     dict(run_id=RUN+'0'), dict(collab=None), dict(collab=dict(review_status=None)),
                     *(dict(collab=dict(review_status=dict(REVIEW, **fields))) for fields in
                       [dict(stop_id='x'), dict(round=2), dict(round=3.0), dict(limit=2)])):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                self.run_watch(dict(STOP, **edit))
        self.assertEqual(self.run_watch(dict(STOP, status='COMPLETE')), 'complete')
        self.send.assert_not_called()

    @patch.object(watcher, 'HTTPConnection')
    def test_server_errors_and_truncated_body_are_transient(self, connection):
        response = connection.return_value.getresponse.return_value
        response.status = 503
        with self.assertRaises(OSError):
            watcher.snapshot(8882)
        response.status = 200
        response.read.return_value = b'{"status":"COMPLETE"}'
        response.length = 3
        with self.assertRaises(OSError):
            watcher.snapshot(8882)
        response.length = 0
        self.assertEqual(watcher.snapshot(8882), dict(status='COMPLETE'))
        response.read.return_value = b'not JSON'
        with self.assertRaises(ValueError):
            watcher.snapshot(8882)

    @patch.object(watcher, 'HTTPConnection')
    def test_local_read_only_and_no_redirect(self, connection):
        client = connection.return_value
        client.getresponse.return_value.status = 302
        with self.assertRaises(ValueError):
            watcher.watch(8882, RUN, self.send)
        connection.assert_called_once_with('127.0.0.1', 8882, timeout=10)
        client.request.assert_called_once_with('GET', '/api/status')
        client.close.assert_called_once_with()
        self.send.assert_not_called()
