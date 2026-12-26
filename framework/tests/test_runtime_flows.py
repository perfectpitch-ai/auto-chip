"""Synthetic four-flow replay across the actual SDK, server and process boundary."""
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
from hierarchical_demo import DemoBackend, SPEC
from capabilities.eda import execution_matrix as matrix
from capabilities import artifacts as a
from engine import driver
from engine.controller import Controller, framework_hash

# Only the external commands are replaced. The production CLI has no test switch.
ECHO = '''import json,sys
request=json.load(sys.stdin)
print(json.dumps(dict(key=request['spec']['key'],payload=request['payload'])))
'''
PROFILES = {kind+'@1': dict(capability=kind+'.run@1', command=[sys.executable, '-B', '-c', ECHO])
            for kind in ('agent', 'eda')}


class BaseFlowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        profiles = patch.object(driver, '_profiles', return_value=PROFILES)
        profiles.start()
        self.addCleanup(profiles.stop)

    def setup_block(self, block, flow):
        Controller(block, F).initialize('demo', flow=flow)
        config = block/'config/workflow.yaml'
        a.write_config(config, dict(a.read_config(config), paired_reviews=False))
        (block/'inputs/BlockSPEC.md').write_text(SPEC if flow == 'hierarchical' else 'SPEC-001 合成规格。')
        path = block/'config/project.yaml'
        a.write_config(path, dict(a.read_config(path), max_agent_calls=120, max_storage_bytes=150_000_000))

    def replay(self, flow):
        block = self.root/flow
        self.setup_block(block, flow)
        backend = DemoBackend() if flow == 'hierarchical' else SyntheticBackend()
        receipts = []

        def run_slot(b, state, item, kind, slot):
            rt = driver.current(b, state)
            payload = {'input_sha256': a.digest([item['id'], item['basis_hash'], slot])}
            record = rt.execute(item, kind, slot, payload)
            self.assertEqual(record['payload'], payload)
            key = dict(run_id=state['run_id'], epoch=state['epoch'], task_id=item['id'],
                       attempt=item['attempt'], slot=slot)
            self.assertEqual(record['key'], key)
            receipts.append(a.canonical(key))

        def agent(b, framework, state, task):
            run_slot(b, state, task, 'agent', 'agent')
            return backend.agent(b, framework, state, task)

        def eda(b, framework, state, task):
            spec = json.loads(a.Store(b).get(state['artifacts']['contracts/acceptance.json']['sha256']))
            for name, pair in matrix.jobs(task['id'], spec, state):
                run_slot(b, state, task, 'eda', matrix.job_name(name, pair))
            return backend.eda(b, framework, state, task)

        with driver.scope(block):
            first = Controller(block, F, agent, eda)
            first.run(1)
            original = first.state
            order = list(original['tasks'])
        # Simulate an interrupted legacy export. The projection has no write authority.
        a.write_json(block/'state/state.json', {'status': 'COMPLETE'})
        with driver.scope(block):
            ctl = Controller(block, F, agent, eda)
            self.assertEqual(ctl.state, original)
            self.assertEqual(list(ctl.state['tasks']), order)
            self.assertEqual(a.read_json(block/'state/state.json'), original)
            result = ctl.run(120)
            self.assertEqual(result['status'], 'COMPLETE', result['wait'])
            self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
            self.assertEqual(result['tasks']['4'], 'DONE')
            self.assertEqual(result['flow'], flow)
            replay = {n for n in ctl.state['artifacts'] if n.startswith('replay/adapters/')}
            self.assertIn('replay/adapters/vcs_adapter.py', replay)
            self.assertFalse(any(Path(n).name in ('bundle.py', 'runtime_worker.py') for n in replay))
            self.assertIn('"slot":"build"', ''.join(receipts))
            self.assertIn('"slot":"simulate', ''.join(receipts))
            self.assertEqual(len(receipts), len(set(receipts)))
            rt = driver.current(block, ctl.state)
            self.assertEqual(rt.client.load()['active'], [])
            self.assertEqual(json.loads(rt.client.get(rt.snapshot)), ctl.state)
            self.assertEqual(len({json.loads(r)['run_id'] for r in receipts}), 3 if flow == 'hierarchical' else 1)
            if flow == 'hierarchical':
                self.assertEqual([u['revision'] for u in result['hierarchy']['units']], [2, 1])
        with driver.scope(block):
            again = Controller(block, F, agent, eda)
            self.assertEqual(again.run(10)['status'], 'COMPLETE')
            self.assertEqual(again.state, ctl.state)

    def test_classic(self):
        self.replay('classic')

    def test_dual(self):
        self.replay('dual')

    def test_collab(self):
        self.replay('collab')

    def test_hierarchical(self):
        self.replay('hierarchical')

    def test_same_attempt_restart_reuses_receipt(self):
        block = self.root/'restart'
        self.setup_block(block, 'collab')
        with driver.scope(block):
            ctl = Controller(block, F)
            ctl.start()
            item = ctl.state['tasks']['1']
            ctl.begin(item)
            rt = driver.current(block, ctl.state)
            first = rt.execute(item, 'agent', 'agent', {'data': 1})
            job_id = rt.client.job(first['key'])['job_id']
        with driver.scope(block):
            ctl = Controller(block, F)
            rt = driver.current(block, ctl.state)
            item = ctl.state['tasks']['1']
            self.assertEqual(rt.execute(item, 'agent', 'agent', {'data': 1}), first)
            self.assertEqual(rt.client.job(first['key'])['job_id'], job_id)
            with self.assertRaises(a.NeedsHuman):
                rt.execute(item, 'agent', 'agent', {'data': 2})

    def test_release_and_missing_pointer_fail_closed(self):
        block = self.root/'pin'
        self.setup_block(block, 'collab')
        with driver.scope(block):
            Controller(block, F).start()
        with driver.scope(block), patch.object(driver, '_profiles', return_value={}):
            with self.assertRaises(a.HarnessError):
                Controller(block, F)
        (block/'state/base/current.json').unlink()
        with driver.scope(block), self.assertRaises(a.HarnessError):
            Controller(block, F)

    def test_external_build_switch_only_applies_to_new_runs(self):
        framework = self.root/'framework'
        shutil.copytree(F, framework, ignore=shutil.ignore_patterns('__pycache__'))
        one = self.root/'original'
        two = self.root/'new'
        for block in (one, two):
            self.setup_block(block, 'collab')
        original_hash = framework_hash(framework)
        with driver.scope(one):
            Controller(one, framework).start()
        # A different executable and build handshake with the same host files.
        # This is a protocol fixture, not a Rust implementation.
        exe = self.root/'external-base'
        exe.write_text('#!'+sys.executable+'\nimport os, sys\nsys.path.insert(0, os.getcwd())\n'
                       'import base.server as server\nserver.BUILD = "alternate-v1"\nserver.main()\n')
        exe.chmod(0o700)
        launch = framework/'base-launch.yaml'
        config = a.read_config(launch)
        config['builds']['alternate-v1'] = dict(executable=str(exe), sha256=a.digest(exe.read_bytes()))
        config['default'] = 'alternate-v1'
        a.write_config(launch, config)
        self.assertEqual(framework_hash(framework), original_hash)
        with driver.scope(one):
            old = Controller(one, framework)
            (one/'inputs/BlockSPEC.md').write_text('SPEC-001 changed')
            old.resume('更新规格', accept_changes=True)
            self.assertEqual(old.state['epoch'], 1)
            self.assertEqual(driver.current(one, old.state).binding['build_id'], 'python-base-v1')
        with driver.scope(two):
            new = Controller(two, framework)
            new.start()
            new.begin(new.state['tasks']['1'])
            rt = driver.current(two, new.state)
            self.assertEqual(rt.binding['build_id'], 'alternate-v1')
            self.assertEqual(rt.execute(new.state['tasks']['1'], 'agent', 'agent', {'n': 3})['payload'], {'n': 3})
        exe.write_text('changed')
        with driver.scope(two), self.assertRaises(a.HarnessError):
            Controller(two, framework)

    def test_unknown_job_never_advances_or_submits_again(self):
        block = self.root/'uncertain'
        self.setup_block(block, 'classic')
        with driver.scope(block):
            ctl = Controller(block, F)
            ctl.start()
            item = ctl.state['tasks']['1']
            ctl.begin(item)
            rt = driver.current(block, ctl.state)
            with patch.object(rt.client, 'job', return_value=dict(state='UNKNOWN', job_id='orphan')), \
                    patch.object(rt.client, 'submit') as submit:
                with self.assertRaises(driver.Interrupted):
                    rt.execute(item, 'agent', 'agent', {})
                submit.assert_not_called()
            self.assertEqual(len(rt.client.load()['active']), 1)
            self.assertEqual(a.read_json(block/'state/state.json')['tasks']['1']['status'], 'RUNNING')
        with driver.scope(block), patch.object(driver.BaseClient, 'job', return_value=dict(state='UNKNOWN', job_id='orphan')):
            ctl = Controller(block, F)
            self.assertEqual(ctl.run()['wait']['category'], 'job_unknown')
            with self.assertRaises(a.NeedsHuman):
                ctl.resume('仅确认')
            ctl.resume('已核对原作业终止', retry=True)
            self.assertEqual(ctl.state['tasks']['1']['attempt'], 2)
            self.assertEqual(driver.current(block, ctl.state).client.load()['active'], [])

    def test_documented_wire_messages_and_import_boundary(self):
        import ast
        from contracts import validate
        trace = validate('Example', a.read_json(F/'contracts/example.json'))['trace']
        for exchange in trace:
            for field in ('id', 'op', 'v'):
                self.assertEqual(exchange['request'][field], exchange['response'][field])
        # Upper layers can be released without importing any L1 module. The
        # backend has no access to workflow, tool or stage implementations.
        for layer in ('engine', 'capabilities', 'base', 'sdk', 'contracts'):
            forbidden = {'base'} if layer != 'base' else {'engine','capabilities','core','adapters','stages','sdk'}
            if layer == 'capabilities':
                forbidden.add('engine')
            for path in (F/layer).rglob('*.py'):
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.Import):
                        modules = [alias.name for alias in node.names]
                    elif isinstance(node, ast.ImportFrom) and not node.level:
                        modules = [node.module]
                    else:
                        continue
                    self.assertFalse({m.split('.')[0] for m in modules} & forbidden, path)
