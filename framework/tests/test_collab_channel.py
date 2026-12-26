"""只使用临时目录的双作者通道测试，不需要模型、容器或外部服务。"""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F))
from capabilities import artifacts as a
from capabilities.agents import collab_channel as channel, collab_workspace as ws
from tools import collab as client


class ChannelTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name).resolve()
        self.tasks = [dict(id=k, role=side + '-e0', attempt=1, basis_hash=a.digest(k))
                      for k, side in channel.SIDES.items()]
        self.state = dict(run_id='sample', flow='collab', epoch=0,
                          tasks={t['id']: t for t in self.tasks},
                          collab=dict(round=1, workspace=ws.initial()))
        self.ctx = SimpleNamespace(state=self.state, block=self.block)
        self.journal = self.block / 'runs/sample/collab/live.json'

    def base(self, i=0):
        return a.task_workspace(self.block, self.tasks[i])

    def prepare(self, i=0):
        for part in ('work', 'input'):
            (self.base(i) / part).mkdir(parents=True, exist_ok=True)
        channel.setup(self.base(i), F, self.state, self.tasks[i])

    def helper(self, i, *args, code=0):
        script = self.base(i) / 'input/collab.py'
        result = subprocess.run([sys.executable, '-B', str(script), *args], capture_output=True,
                                text=True, timeout=6)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def request(self, n, event, i=0, **changes):
        live = a.read_json(self.base(i) / 'input/live.json')
        payload = dict(channel=live['channel'], n=n, event=event)
        payload.update(changes)
        a.write_json(self.base(i) / 'work' / client.filename(n), payload)

    @property
    def workspace(self):
        return self.state['collab']['workspace']

    def test_two_sides_cli_exchange_board_wait_and_private_receipts(self):
        with channel.relay(self.ctx, self.tasks):
            time.sleep(client.POLL * 1.5)
            self.assertFalse((self.block / 'workspaces').exists())
            self.prepare()
            self.prepare(1)
            with ThreadPoolExecutor(2) as pool:
                waiting = pool.submit(self.helper, 1, 'wait', '--after', '0', '--timeout', '3')
                self.assertTrue(self.helper(0, 'send', '确认边沿')['ok'])
                self.assertEqual(waiting.result()['events'][0]['text'], '确认边沿')
            self.assertEqual(self.workspace['seq'], 0)
            self.assertEqual(a.read_json(self.journal)['workspace']['seq'], 1)
            self.assertEqual(a.read_json(self.base(1) / 'input/live.json')['receipts'], [])
            self.assertTrue(self.helper(0, 'put', 'clk', '上升沿', '--version', '0')['ok'])
            self.assertFalse(self.helper(1, 'put', 'clk', '下降沿', '--version', '0', code=1)['ok'])
            self.assertTrue(self.helper(1, 'confirm', 'clk', '1')['ok'])
            self.assertEqual(self.helper(0, 'show')['board']['clk']['confirmed'], ['design', 'verification'])
        self.assertEqual(self.workspace['seq'], 3)
        self.assertNotIn('receipts', self.workspace)

    def test_serial_authors_claim_release_and_resume_after_unconfirmed_send(self):
        ws.enqueue(self.workspace, dict(batch_id='b1', issues=[dict(issue_id='one')]))
        self.prepare()
        self.request(1, dict(op='send', text='定位首拍'))
        with channel.relay(self.ctx, self.tasks[:1]):
            self.assertTrue(self.helper(0, 'claim', 'one')['ok'])
            self.assertTrue(self.helper(0, 'release', 'one')['ok'])
        self.prepare(1)
        with channel.relay(self.ctx, self.tasks[1:]):
            self.assertEqual(self.helper(1, 'show')['seq'], 3)
            self.assertTrue(self.helper(1, 'claim', 'one')['ok'])
        self.assertEqual(self.workspace['pool'][0]['owners'], ['verification'])
        self.assertEqual([x['batch_id'] for x in self.workspace['events']], ['b1'] * 4)

    def test_parallel_commands_from_one_side_get_distinct_numbers(self):
        self.prepare()
        with channel.relay(self.ctx, self.tasks), ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(self.helper, 0, 'send', text) for text in ('a', 'b', 'c')]
            self.assertCountEqual([job.result()['n'] for job in jobs], [1, 2, 3])
        self.assertCountEqual([x['text'] for x in self.workspace['events']], ['a', 'b', 'c'])

    def test_timeout_preserves_pending_request_and_wait_returns_current_view(self):
        self.prepare()
        first = self.helper(0, 'send', 'pending', '--timeout', '0', code=1)
        self.assertIn('超时', first['error'])
        self.helper(0, 'send', 'later', '--timeout', '0', code=1)
        self.assertEqual(self.helper(0, 'wait', '--after', '0', '--timeout', '0')['seq'], 0)
        channel.recover(self.ctx)
        self.assertEqual([x['text'] for x in self.workspace['events']], ['pending'])

    def test_new_live_snapshot_between_open_and_fstat(self):
        self.prepare()
        path = self.base() / 'input/live.json'
        original = os.fstat
        version = a.read_json(path)
        version['workspace']['seq'] += 1
        inode = path.stat().st_ino

        def publish(fd):
            if original(fd).st_ino == inode:
                a.write_json(path, version)
            return original(fd)

        with patch.object(client.os, 'fstat', side_effect=publish):
            self.assertEqual(client.read(path), version)

    def test_workspace_symlink_never_accesses_outside_directory(self):
        self.prepare()
        outside = self.block / 'outside'
        outside.mkdir()
        work = self.base() / 'work'
        work.rmdir()
        work.symlink_to(outside)
        self.helper(0, 'send', 'no', '--timeout', '0', code=1)
        with self.assertRaises(a.HarnessError):
            channel.recover(self.ctx)
        self.assertEqual(list(outside.iterdir()), [])

    def test_drain_recover_and_deduplicate_after_lost_checkpoint(self):
        self.prepare()
        with channel.relay(self.ctx, self.tasks):
            self.request(1, dict(op='send', text='first'))
        self.state['collab']['workspace'] = ws.initial()
        self.request(1, dict(op='send', text='changed'))
        self.request(2, dict(op='send', text='late'))
        channel.recover(self.ctx)
        channel.recover(self.ctx)
        self.assertEqual([x['text'] for x in self.workspace['events']], ['first', 'late'])
        self.prepare()
        with channel.relay(self.ctx, self.tasks):
            self.assertEqual(self.helper(0, 'send', 'next')['n'], 3)
        self.assertEqual(self.workspace['seq'], 3)

    def test_other_round_cannot_replay_old_envelopes(self):
        self.prepare()
        self.request(1, dict(op='send', text='old'))
        channel.recover(self.ctx)
        old = a.read_json(self.base() / 'input/live.json')['channel']
        self.tasks[0]['attempt'] += 1
        self.state['collab']['round'] = self.workspace['round'] = 2
        self.prepare()
        self.request(1, dict(op='send', text='stale'), channel=old)
        self.request(2, dict(op='send', text='valid'))
        channel.recover(self.ctx)
        self.assertEqual([x['text'] for x in self.workspace['events']], ['old', 'valid'])
        self.assertEqual(a.read_json(self.journal)['round'], 2)

    def test_forged_file_links_nonregular_oversize_excess_and_invalid_event(self):
        self.prepare()
        work = self.base() / 'work'
        outside = self.block / 'private'
        outside.write_text('secret')
        (work / client.filename(1)).symlink_to(outside)
        os.link(outside, work / client.filename(2))
        os.mkfifo(work / client.filename(3))
        (work / client.filename(4)).write_bytes(b'x' * (client.MAX_REQUEST + 1))
        self.request(5, dict(op='send', text='fake', side='verification'))
        self.request(6, dict(op='send', text='fake'), channel='other')
        self.request(7, dict(op='send', text='accepted'))
        self.request(8, dict(op='send', text='over limit'))
        with patch.object(client, 'LIMIT', 7):
            channel.recover(self.ctx)
        self.assertEqual(self.workspace['seq'], 1)
        self.assertEqual(self.workspace['events'][0]['text'], 'accepted')
        self.assertEqual(outside.read_text(), 'secret')
        live = a.read_json(self.base() / 'input/live.json')
        self.assertEqual([r['ok'] for r in live['receipts']], [False] * 6 + [True])
        self.assertNotIn('secret', self.journal.read_text())

    def test_mismatched_or_corrupt_snapshot_is_never_loaded(self):
        self.prepare()
        self.request(1, dict(op='send', text='valid'))
        channel.recover(self.ctx)
        saved = copy.deepcopy(self.workspace)
        self.workspace['events'][0]['text'] = 'local change'
        with self.assertRaises(a.HarnessError):
            channel.recover(self.ctx)
        self.state['collab']['workspace'] = saved
        self.workspace['batch_id'] = 'unrelated'
        with self.assertRaises(a.HarnessError):
            channel.recover(self.ctx)
        self.workspace['batch_id'] = None
        self.workspace['seq'] += 1
        with self.assertRaises(a.HarnessError):
            channel.recover(self.ctx)
        self.workspace['seq'] -= 1
        record = a.read_json(self.journal)
        record['workspace']['seq'] = 99
        a.write_json(self.journal, record)
        with self.assertRaises(a.HarnessError):
            channel.recover(self.ctx)
        self.assertEqual(self.workspace['seq'], 1)

    def test_worker_failure_is_visible_and_cannot_commit(self):
        self.prepare()
        with patch.object(ws, 'apply', side_effect=RuntimeError('worker error')):
            with self.assertRaisesRegex(a.HarnessError, 'worker error'):
                with channel.relay(self.ctx, self.tasks):
                    self.request(1, dict(op='send', text='pending'))
        self.assertEqual(self.workspace['seq'], 0)
        channel.recover(self.ctx)
        self.assertEqual(self.workspace['seq'], 1)
