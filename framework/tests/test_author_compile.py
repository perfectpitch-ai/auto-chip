"""Exercise author-side delivery with an isolated runner stub. No VCS or model required."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F))
from adapters import vcs_adapter
from capabilities import artifacts as a
from capabilities.agents import agent_runner
from capabilities.eda import author_compile as gate, eda_runner
from engine.controller import Controller
from plugins import runtime_worker
from test_harness import SyntheticBackend


class AuthorCompileTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'block'
        self.ctl = Controller(self.block, F)
        self.ctl.initialize('author-compile', flow='classic')
        (self.block / 'inputs/BlockSPEC.md').write_text('SPEC-001 compile')
        path = self.block / 'config/tools.yaml'
        tools = a.read_config(path)
        for name in vcs_adapter.TOOLS:
            tools['tools'][name].update(enabled=True, command=['python3', '/adapters/vcs_adapter.py'],
                                        timeout_seconds=15)
        a.write_config(path, tools)
        self.ctl.start()
        self.ctl.artifact('docs/详细设计方案.md', 'design only')
        self.ctl.artifact('docs/验证方案.md', 'verification only')
        self.state = self.ctl.state
        self.calls = []
        self.output = 'Parsing design file'
        self.code = 0
        for name, options in [('preflight', dict(return_value=[])), ('execute', dict(side_effect=self.execute))]:
            fake = patch.object(eda_runner, name, **options)
            fake.start()
            self.addCleanup(fake.stop)

    def execute(self, config, record, mounts, command, timeout, env):
        self.assertEqual(command[:3], ['vlogan', '-full64', '-sverilog'])
        self.assertEqual([(dst, ro) for _, dst, ro in mounts], [('/job', True), ('/work', False)])
        self.assertEqual(timeout, 15)
        self.calls.append([(mounts[0][0] / Path(name).name).read_text() for name in command[3:]])
        a.atomic_write(record.with_suffix('.stdout'), self.output)
        a.atomic_write(record.with_suffix('.stderr'), '')
        return {'exit_code': self.code}

    def author(self, name='3.1'):
        task = self.state['tasks'][name]
        task.update(role=task['role_base'] + '-e' + str(self.state['epoch']), status='RUNNING')
        task['basis_hash'] = a.task_basis(self.state, task)
        packet, outbox = SyntheticBackend().agent(self.block, F, self.state, task)
        self.assertIn('/input/vcs_check.py', (outbox.parent/'input/AGENTS.md').read_text())
        return task, packet, outbox

    def test_fix_inside_one_session_and_only_publish_checked_bytes(self):
        task, packet, outbox = self.author()
        src = outbox/'engineering/design/dut.sv'
        src.write_text('module broken;')
        def client():
            run = subprocess.run([sys.executable, str(outbox.parent/'input/vcs_check.py')],
                                 capture_output=True, text=True, timeout=8)
            return json.loads(run.stdout)
        with gate.relay(self.block, self.state, task):
            self.output = 'Error-[SE] Syntax error\n"/job/src_0000.sv", 3\nprivate-server'
            failure = client()
            self.assertFalse(failure['passed'])
            self.assertIn('dut.sv:3', failure['reason'])
            self.assertNotIn('private-server', failure['reason'])
            self.output = 'Parsing design file'
            src.write_text('module dut; endmodule')
            self.assertTrue(client()['passed'])
        src.write_text('module unchecked; endmodule')
        with self.assertRaisesRegex(a.HarnessError, '额度'):
            agent_runner._collect(self.ctl, task, packet, outbox)
        self.assertFalse((a.task_directory(self.block, self.state, task)/'submission.json').exists())
        self.assertNotIn('engineering/design/dut.sv', self.state['artifacts'])
        src.write_text('module dut; endmodule')
        agent_runner._collect(self.ctl, task, packet, outbox)
        self.assertEqual(len(self.calls), 2)
        self.assertIn('engineering/design/dut.sv', self.state['artifacts'])

    def test_missing_check_fails_before_publication_even_with_forged_reply(self):
        task, packet, outbox = self.author()
        a.write_json(outbox.parent/'work/.vcs-1.reply', {'passed': True})
        self.output = 'License checkout failed'
        with self.assertRaisesRegex(a.HarnessError, '许可证'):
            agent_runner._collect(self.ctl, task, packet, outbox)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn('engineering/design/dut.sv', self.state['artifacts'])
        packet.update(status='BLOCKED', notes='license')
        agent_runner._collect(self.ctl, task, packet, outbox)
        self.assertEqual(len(self.calls), 1)
        self.assertNotIn('engineering/design/dut.sv', self.state['artifacts'])

    def test_worker_checks_tb_in_manifest_order_without_design_files(self):
        task, packet, outbox = self.author('3.2')
        name = 'engineering/verification/'
        manifest = dict(top='tb', sources=['design/*.sv', 'verification/z.sv', 'verification/dut.sv'],
                        dut_modules=['dut'])
        for n, value in [('vcs.json', json.dumps(manifest)), ('z.sv', 'package z; endpackage')]:
            (outbox/name/n).write_text(value)
            packet['artifacts'].append({'name': name+n, 'path': name+n, 'kind': 'engineering'})
        a.write_json(self.block/'state/state.json', self.state)
        def dispatch(task, kind, slot, payload, files):
            rows = [dict(area=k, name=n, ref=a.digest(data)) for k, n, data in files]
            key = dict(run_id=self.state['run_id'], epoch=self.state['epoch'], task_id=task['id'],
                       attempt=task['attempt'], slot=slot)
            spec = dict(key=key, capability='eda.run@1', profile='eda@1', basis_hash=task['basis_hash'])
            request = dict(spec=spec, payload=payload, bundle=dict(files=rows))
            with patch.dict(os.environ, HARNESS_BASE_BLOCK=str(self.block)):
                return runtime_worker.dispatch(kind, request)
        with patch('capabilities.runtime.current') as current:
            current.return_value.execute.side_effect = dispatch
            agent_runner._collect(self.ctl, task, packet, outbox)
        self.assertEqual(self.calls, [['package z; endpackage', (outbox/name/'dut.sv').read_text()]])

    def test_bad_manifest_or_unsafe_hdl_never_launch(self):
        for side, files in [('design', {'../x.sv': 'bad'}), ('design', {'dut.sv': '$system("bad")'}),
                            ('verification', {'tb.sv': 'x', 'vcs.json': '{"top":"tb","sources":["design/*.sv"]}'})]:
            with self.assertRaises(ValueError):
                gate._sources(side, files)
        self.assertFalse(self.calls)

    def test_discussion_and_other_backends_skip_gate(self):
        task, _, _ = self.author()
        task['role_type'] = 'collab_design'
        sync = {'contracts/design-sync.json': {'sha256': a.Store(self.block).put('{"ready":false}')}}
        gate.require(self.block, self.state, task, sync)
        self.assertIsNone(gate.side_for(self.state, self.state['tasks']['2.1']))
        self.state['baseline']['configs']['tools']['tools']['build']['command'] = ['custom']
        gate.require(self.block, self.state, task, {})
        self.assertFalse(self.calls)

    def test_collab_ready_requires_pass_on_each_repair(self):
        task, _, _ = self.author()
        task.update(role_type='collab_design', mode='repair')
        store = a.Store(self.block)
        entries = {'contracts/design-sync.json': {'sha256': store.put('{"ready":true}')},
                   'engineering/design/a.sv': {'sha256': store.put('module a; endmodule')}}
        gate.require(self.block, self.state, task, entries)
        task.update(attempt=task['attempt'] + 1, basis_hash='b'*64)
        self.output = 'Error-[SE] Syntax error'
        with self.assertRaisesRegex(a.HarnessError, '编译失败'):
            gate.require(self.block, self.state, task, entries)
        self.assertEqual(len(self.calls), 2)

    def test_empty_log_or_nonzero_exit_block(self):
        task, packet, outbox = self.author()
        for i, (self.output, self.code) in enumerate([('', 0), ('Compilation', 1)]):
            (outbox/'engineering/design/dut.sv').write_text('module dut; endmodule //' + str(i))
            with self.assertRaisesRegex(a.HarnessError, '编译失败'):
                agent_runner._collect(self.ctl, task, packet, outbox)
        self.assertEqual(len(self.calls), 2)
