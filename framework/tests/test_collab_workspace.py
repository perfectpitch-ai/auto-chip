"""运行中的真实文件中继、共享约定、作者认领和批次复验。"""
import copy
import json
from pathlib import Path
import subprocess
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_collab_flow as fixture
from capabilities import artifacts as a
from capabilities.agents import collab_workspace as space
from engine.nodes.collaboration import AUTHORS, SYNC


def cli(out, *args, ok=True):
    command = [sys.executable, '-B', str(out.parent/'input/collab.py'), *map(str, args)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    if ok != (result.returncode == 0):
        raise AssertionError((args, result.stdout, result.stderr))
    return json.loads(result.stdout)


def sync(out, side, **changes):
    name = out/'contracts'/(side + '-sync.json')
    a.write_json(name, dict(a.read_json(name), **changes))


class Collaboration(unittest.TestCase):
    setUp = fixture.CollabFlow.setUp
    controller = fixture.CollabFlow.controller
    agent = fixture.CollabFlow.agent
    passed = fixture.CollabFlow.passed

    @property
    def work(self):
        return self.s.state['collab']['workspace']

    def test_bidirectional_exchange_while_both_tasks_running(self):
        both = threading.Barrier(2, timeout=12)

        def edit(task, packet, out):
            side = AUTHORS.get(task['id'])
            if not side:
                self.assertFalse((out.parent/'input/collab.py').exists())
                return
            self.assertEqual(task['attempt'], 1)
            both.wait()
            if side == 'design':
                cli(out, 'put', '读时序', '上升沿后两拍', '--version', 0)
                receipt = cli(out, 'send', '请确认返回时序')
                self.assertEqual(receipt['seq'], 2)
                view = cli(out, 'wait', '--after', 3, '--timeout', 6)
                self.assertEqual(view['events'][-1]['text'], '同意，按握手采样')
            else:
                view = cli(out, 'wait', '--after', 1, '--timeout', 6)
                self.assertEqual(view['events'][-1]['text'], '请确认返回时序')
                self.assertEqual(view['board']['读时序']['confirmed'], ['design'])
                self.assertFalse(cli(out, 'put', '读时序', '旧提案', '--version', 0, ok=False)['ok'])
                cli(out, 'confirm', '读时序', 1)
                cli(out, 'send', '同意，按握手采样')
            # 此时两位作者都还未向调度器提交任务，更新已可供页面读取。
            self.assertEqual(a.read_json(self.s.run_dir/'collab/live.json')['workspace']['seq'], 4)
            self.assertEqual(a.read_json(self.s.state_path)['tasks']['3.1']['status'], 'RUNNING')
            both.wait()
            sync(out, side, seen_seq=cli(out, 'show')['seq'])
        self.edit = edit
        self.passed()
        self.assertEqual([x['op'] for x in self.work['events']], ['put', 'send', 'confirm', 'send'])
        self.assertEqual(len(self.s.state['collab']['messages']), 1)
        self.assertEqual(self.backend.regressions, 1)
        self.assertIn('feedback/workspace.json', self.s.state['approved_snapshot']['artifacts'])

    def test_late_message_stops_ready_in_serial_mode_and_survives_restart(self):
        def edit(task, packet, out):
            side = AUTHORS.get(task['id'])
            if not side:
                return
            if task['attempt'] == 1 and side == 'verification':
                cli(out, 'send', '复位后首拍需有效')
            view = cli(out, 'show')
            if task['attempt'] > 1:
                self.assertIn('首拍', view['events'][0]['text'])
                self.assertTrue(view['blocked'])
            sync(out, side, seen_seq=view['seq'])
        self.edit = edit
        for _ in range(4):
            self.s.run(1)
            self.s = self.controller()
        self.assertEqual(self.backend.regressions, 0)
        self.assertIn('seen_seq', self.work['blocked'][0])
        self.passed()
        self.assertEqual(self.work['round'], 2)
        self.assertFalse(self.work['blocked'])
        self.assertEqual(len(self.work['events']), 1)

    def test_changed_agreement_needs_peer_confirmation(self):
        def edit(task, packet, out):
            if task['id'] == '3.1' and task['attempt'] == 1:
                cli(out, 'put', '握手', '上升沿', '--version', 0)
            if task['id'] == '3.2' and task['attempt'] == 1:
                cli(out, 'confirm', '握手', 1)
                cli(out, 'put', '握手', '上升沿采样 valid', '--version', 1)
            if task['id'] == '3.1' and task['attempt'] == 2:
                self.assertFalse(cli(out, 'confirm', '握手', 1, ok=False)['ok'])
                cli(out, 'confirm', '握手', 2)
        self.edit = edit
        for _ in range(4):
            self.s.run(1)
        self.assertEqual(self.work['board']['握手']['confirmed'], ['verification'])
        self.assertIn('白板', self.work['blocked'][0])
        self.assertEqual(self.backend.regressions, 0)
        self.passed()
        self.assertCountEqual(self.work['board']['握手']['confirmed'], space.SIDES)

    def test_pool_claim_release_and_override_suggested_owner(self):
        self.backend.fail_rounds = 1
        self.s.run(8)
        issue, = self.work['pool']
        self.assertEqual(issue['suggested_side'], 'design')
        self.assertEqual(issue['owners'], [])
        self.assertEqual(issue['status'], 'open')
        key = issue['issue_id']
        self.assertEqual(self.s.state['issues'][key]['repairs'], 0)

        def edit(task, packet, out):
            side = AUTHORS.get(task['id'])
            if not side:
                return
            cli(out, 'claim', key)
            if side == 'design':
                cli(out, 'release', key)
                (out/'engineering/design/dut.sv').write_bytes((out.parent/'work/engineering/design/dut.sv').read_bytes())
            else:
                with (out/'engineering/verification/dut.sv').open('a') as f:
                    f.write('// 修正 TB 采样\n')
            sync(out, side, actions=[dict(issue_id=key, action='fix' if side == 'verification' else 'no_change',
                                         reason='核对实际时序')])
        self.edit = edit
        self.s.run(2)
        self.assertEqual(self.work['pool'][0]['owners'], ['verification'])
        self.assertEqual(self.work['pool'][0]['status'], 'claimed')
        self.assertEqual(self.s.state['issues'][key]['repairs'], 0)
        self.s = self.controller()
        self.s.run(1)
        self.assertEqual(self.work['pool'][0]['status'], 'pending_verification')
        self.assertEqual(self.s.state['tasks']['3.1']['issue_ids'], [])
        self.assertEqual(self.s.state['tasks']['3.2']['issue_ids'], [key])
        self.passed()
        self.assertEqual(self.work['pool'][0]['status'], 'verified')
        self.assertEqual(self.s.state['issues'][key]['repairs'], 1)
        self.assertEqual(self.backend.regressions, 2)

    def test_no_claim_no_retest_then_shared_fix_charged_once(self):
        self.backend.fail_rounds = 1
        def edit(task, packet, out):
            side = AUTHORS.get(task['id'])
            if not side or task['attempt'] == 1:
                return
            key = cli(out, 'show')['pool'][0]['issue_id']
            path = Path('engineering')/side/'dut.sv'
            if task['attempt'] == 2:
                (out/path).write_bytes((out.parent/'work'/path).read_bytes())
                action = 'no_change'
            else:
                cli(out, 'claim', key)
                with (out/path).open('a') as f:
                    f.write('// joint repair\n')
                action = 'fix'
            sync(out, side, actions=[dict(issue_id=key, action=action, reason='独立判断')])
        self.edit = edit
        self.s.run(11)
        issue, = self.work['pool']
        self.assertEqual(issue['status'], 'open')
        self.assertIn('待认领', self.work['blocked'][0])
        self.assertEqual(self.backend.regressions, 1)
        self.assertEqual(self.s.state['issues'][issue['issue_id']]['repairs'], 0)
        self.passed()
        self.assertCountEqual(self.work['pool'][0]['owners'], space.SIDES)
        self.assertEqual(self.s.state['issues'][issue['issue_id']]['repairs'], 1)
        self.assertEqual(self.backend.regressions, 2)

    def test_reopened_item_keeps_previous_owners_and_needs_new_claim(self):
        self.backend.fail_rounds = 2
        self.s.run(15)
        old, new = self.work['pool']
        self.assertEqual(old['issue_id'], new['issue_id'])
        self.assertNotEqual(old['batch_id'], new['batch_id'])
        self.assertEqual(old['owners'], ['design'])
        self.assertEqual(old['status'], 'reopened')
        self.assertEqual(new['status'], 'open')
        self.assertEqual(new['owners'], [])
        with self.assertRaises(a.HarnessError):
            space.apply(self.work, 'verification', dict(op='claim', batch_id=old['batch_id'], issue_id=old['issue_id']))
        self.passed()
        self.assertEqual([i['status'] for i in self.work['pool']], ['reopened', 'verified'])

    def test_untrusted_event_cannot_impersonate_or_close(self):
        work = space.initial()
        space.enqueue(work, dict(batch_id='B1', issues=[dict(issue_id='I1')]))
        space.apply(work, 'design', dict(op='claim', issue_id='I1', batch_id='B1'))
        before = copy.deepcopy(work)
        for command in (dict(op='send', side='design', text='代发'), dict(op='verify', issue_id='I1'),
                        dict(op='put', key='K', text='X', version=True), dict(op='send', text=' '),
                        dict(op='release', issue_id='I1', batch_id='B1'), dict(op='send', text='a'*2001)):
            with self.assertRaises(a.HarnessError):
                space.apply(work, 'verification', command)
            self.assertEqual(work, before)
