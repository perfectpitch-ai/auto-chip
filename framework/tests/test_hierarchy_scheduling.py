"""分层调度的真实任务边界、子线恢复、并发预算及集成直修。"""
import sys
from pathlib import Path
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hierarchical_demo import DemoBackend, SPEC, rtl
from test_harness import F
from engine.scheduler import Workflow
from capabilities import artifacts as a
from capabilities.verification import hierarchy_integration as integration
from engine.controller import Controller
from engine.nodes.hierarchical import unit_path


class Scheduling(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve()/'root'
        self.demo = DemoBackend()
        self.edit = None
        self.ctx = self.open()
        self.ctx.initialize('root', flow='hierarchical')
        (self.block/'inputs/BlockSPEC.md').write_text(SPEC)
        self.configure('project', max_agent_calls=50, max_storage_bytes=300_000_000)

    def open(self):
        return Controller(self.block, F, self.agent, self.demo.eda)

    def configure(self, name, **cfg):
        file = self.block/'config'/(name+'.yaml')
        a.write_config(file, dict(a.read_config(file), **cfg))

    def agent(self, block, framework, state, task):
        packet, out = self.demo.agent(block, framework, state, task)
        if self.edit:
            self.edit(state, task, packet, out)
        return packet, out

    def test_legacy_parent_without_pinned_workflows_requires_original_release(self):
        result = self.ctx.run(2)
        self.assertEqual(result['tasks']['2.split'], 'DONE', result['wait'])
        self.assertNotIn('unit_flows', self.ctx.state['baseline']['configs']['workflow'])
        self.assertTrue(all('flow' not in u for u in integration.plan(self.block, self.ctx.state)['units']))
        old = self.ctx.state['hierarchy']
        old.pop('default_flow')
        for row in old['units']:
            row.pop('flow')
        a.write_json(self.ctx.state_path, self.ctx.state)
        before = self.ctx.state_path.read_bytes()
        with self.assertRaisesRegex(a.HarnessError, '原发布版本'):
            self.open()
        self.assertEqual(self.ctx.state_path.read_bytes(), before)
        self.assertFalse((self.block/'units').exists())

    def test_cannot_change_unit_workflow_after_split(self):
        self.ctx.run(2)
        self.ctx.state['hierarchy']['units'][0]['flow'] = 'infinity'
        result = self.ctx.run(5)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '2.units')
        self.assertEqual(result['tasks']['3.1'], 'PENDING')
        self.assertNotIn(integration.PROOFS, self.ctx.state['artifacts'])

    def test_two_units_execute_in_parallel_and_pause_before_integration(self):
        gate = threading.Barrier(2, timeout=5)
        started = set()

        def checkpoint(state, task, packet, out):
            if task['id']=='1' and state.get('unit_context'):
                started.add(threading.get_ident())
                gate.wait()

        self.edit = checkpoint
        self.configure('workflow', max_parallel_agents=2)
        self.ctx.run(2)
        result = self.open().run(2)
        self.assertEqual(len(started), 2)
        self.assertEqual(result['counters']['steps'], 4)
        self.assertEqual(result['counters']['agent_calls'], 4)
        self.assertEqual(result['tasks']['2.units'], 'RUNNING')
        c = self.open()
        result = c.run(100, until_stage='2')
        self.assertEqual(result['tasks']['2.units'], 'DONE', result['wait'])
        self.assertEqual([u['flow'] for u in result['hierarchy']['units']], ['collab', 'collab'])
        self.assertEqual(result['tasks']['3.1'], 'PENDING')
        self.assertEqual(result['counters']['agent_calls'], 10)
        self.assertFalse(any(k.startswith('engineering/') for k in c.state['artifacts']))
        design = a.allowed_sources(c.state, c.state['tasks']['3.1'])
        black_box = a.allowed_sources(c.state, c.state['tasks']['3.2'])
        self.assertIn('modules/counter/rtl/counter.sv', design)
        self.assertIn(integration.SCENARIOS, black_box)
        self.assertNotIn('contracts/module-plan.json', black_box)
        self.assertFalse(any(k.startswith('modules/') for k in black_box))
        for name in ('counter','mask'):
            child = unit_path(c, name)
            self.assertFalse((child/'config/cli.yaml').exists())
            self.assertFalse((child/'config/cli.json').exists())
            with self.assertRaisesRegex(a.HarnessError, '父 Block'):
                Controller(child, F)
            with self.assertRaises(a.HarnessError):
                Controller(child, F, owner=self.block.parent)

    def test_child_uses_its_own_sequence(self):
        child = Workflow('collab').sequence
        child.remove('criteria')
        body = child[1]['loop']
        body.remove('mutants')
        body.remove('mutation')
        body.remove('plan_pair')
        body.remove('exit_pair')
        child[1]['loop'][0] = 'authors'
        parent = Workflow('hierarchical').sequence
        parent[1]['sequence'] = child
        self.configure('workflow', sequence=parent)
        self.ctx.run(4)
        self.assertGreater(self.ctx.program.limits['authors'], 1)
        for name in ('counter', 'mask'):
            sub = Controller(unit_path(self.ctx, name), F, owner=self.block)
            self.assertIn('flow: collab', (sub.block/'config/workflow.yaml').read_text())
            self.assertEqual(sub.program.sequence, child)
            self.assertEqual(sub.program.limits['authors'], 1)
            self.assertIsNone(sub.program.subflow)

    def test_root_agent_budget_shared_across_all_lines(self):
        self.configure('project', max_agent_calls=5)
        result = self.ctx.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('预算',result['wait']['reason'])
        self.assertEqual(result['counters']['agent_calls'],5)
        self.assertEqual(sum(len(r.agent_calls) for r in self.demo.runs.values()),5)
        self.assertEqual(result['tasks']['3.1'],'PENDING')

    def test_blocked_unit_only_retries_failed_task_after_sibling_finishes(self):
        def interrupt(state, task, packet, out):
            if state.get('unit_context',{}).get('id')=='mask' and task['id']=='3.5.audit':
                packet.update(status='BLOCKED',artifacts=[],notes='审查临时不可用')

        self.edit = interrupt
        result = self.ctx.run(100)
        self.assertEqual(result['wait']['task_id'], '2.units')
        first, second = result['hierarchy']['units']
        self.assertEqual(first['verdict'],'PASS')
        self.assertEqual(second['status'],'NEEDS_HUMAN')
        with self.assertRaises(a.HarnessError):
            self.ctx.resume('错误目标', unit='counter',retry=True)
        with self.assertRaisesRegex(a.HarnessError, '尚未通过'):
            self.ctx.resume('不能跳过尚未通过的子线', route='replan-both')
        self.edit = None
        c = self.open()
        c.resume('审查服务已恢复', unit='mask', retry=True)
        result = c.run(100, until_stage='2')
        self.assertEqual(result['tasks']['2.units'],'DONE', result['wait'])
        self.assertEqual(result['hierarchy']['units'][0],first)
        self.assertEqual(result['hierarchy']['units'][1]['agent_calls'],5)
        self.assertEqual(sum(r.regressions for r in self.demo.runs.values()),2)

    def direct_patch(self, source):
        def patch(state, task, packet, out):
            if state.get('flow')!='hierarchical':
                return
            if task['id']=='3.5.debug':
                routing = a.read_json(out/integration.ROUTING)
                routing['routes'][0].update(route='integration',difficulty='simple')
                a.write_json(out/integration.ROUTING, routing)
            if 'patches/counter/*' in task['outputs']:
                name = 'patches/counter/counter.sv'
                a.atomic_write(out/name, source)
                packet['artifacts'].append(dict(path=name,name=name,kind='engineering'))

        self.edit = patch
        return self.ctx.run(100)

    def test_direct_patch_cannot_redefine_ports(self):
        result = self.direct_patch(rtl('counter', True).replace('[7:0]', '[8:0]'))
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('不能修改模块接口', result['wait']['reason'])
        self.assertEqual(result['hierarchy']['units'][0]['revision'], 1)

    def test_simple_local_patch_requires_fresh_module_regression_and_audit(self):
        result = self.direct_patch(rtl('counter',True))
        self.assertEqual(result['status'],'COMPLETE',result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'],'PASS')
        first, second = result['hierarchy']['units']
        self.assertEqual((first['revision'],second['revision']),(2,1))
        module = next(r for r in self.demo.runs.values() if r.module=='counter')
        self.assertEqual(module.agent_calls.count('3.1'), 1)
        self.assertEqual(module.agent_calls.count('3.5.audit'), 2)
        self.assertEqual(module.regressions, 2)
        directory = unit_path(self.ctx, 'counter')/'delivery'/first['run_id']/'r2'
        self.assertTrue((directory/'integration/applied-patch.json').exists())
        self.assertEqual((directory/'engineering/design/counter.sv').read_text(),rtl('counter',True))
        self.assertTrue(all(i['repairs']==1 for i in result['issues'].values()))
