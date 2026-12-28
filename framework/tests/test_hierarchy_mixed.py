"""混合子线在真实调度、审批、回派、重新打开和交付边界的离线回归。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F
from hierarchical_demo import DemoBackend, SPEC
from infinity_demo import fixture_tools
from capabilities import artifacts as a
from capabilities.verification import hierarchy_integration as integration
from engine.controller import Controller
from engine.nodes import hierarchical
from engine.nodes.hierarchical import unit_path


class MixedHierarchy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve()/'root'
        self.backend = DemoBackend()
        self.open().initialize('root', flow='hierarchical')
        (self.block/'inputs/BlockSPEC.md').write_text(SPEC)
        fixture_tools(self.block, calls=150)
        self.configure(max_auto_steps=200, paired_reviews=False)

    def configure(self, **options):
        path = self.block/'config/workflow.yaml'
        a.write_config(path, dict(a.read_config(path), **options))

    def open(self):
        return Controller(self.block, F, self.backend.agent, self.backend.eda)

    def test_pinned_module_cannot_be_silently_omitted(self):
        self.configure(unit_flows={'counter': 'classic', 'missing': 'infinity'})
        result = self.open().run(10)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '2.split')
        self.assertIn('missing', result['wait']['reason'])
        self.assertFalse((self.block/'units').exists())

    def test_planner_cannot_downgrade_a_pinned_unit(self):
        self.configure(unit_flows={'counter': 'infinity'})
        self.backend.flows = {'counter': 'collab'}
        result = self.open().run(10)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '2.split')
        self.assertIn('冲突', result['wait']['reason'])
        self.assertFalse((self.block/'units').exists())

    def test_unit_flows_only_accept_local_modules_and_nonrecursive_delivery(self):
        for pins in (['classic'], {'counter': 'dual'}, {'counter': 'hierarchical'},
                     {'counter': 'critic'}, {'../counter': 'collab'}):
            self.configure(unit_flows=pins)
            with self.subTest(pins=pins), self.assertRaises(a.HarnessError):
                self.open().start()
        self.configure(unit_flows={'counter': 'classic'}, paired_reviews=True)
        for flow in ('classic', 'collab', 'infinity'):
            with self.subTest(flow=flow), self.assertRaisesRegex(a.HarnessError, 'unit_flows'):
                self.open().start(flow=flow)

    def check_repair(self, counter, mask):
        self.configure(unit_flows={'counter': counter})
        self.backend.flows = {'mask': mask}
        before = self.open().run(200, until_stage='2')
        self.assertEqual(before['tasks']['2.units'], 'DONE', before['wait'])
        first, sibling = before['hierarchy']['units']
        self.assertEqual((first['flow'], sibling['flow']), (counter, mask))
        self.assertEqual(before['tasks']['3.1'], 'PENDING')
        parent = self.open()
        result = parent.run(200)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS', result['acceptance'])
        repaired, unchanged = result['hierarchy']['units']
        self.assertEqual((repaired['run_id'], repaired['revision']), (first['run_id'], 2))
        self.assertEqual(unchanged, sibling)
        self.assertEqual(result['counters']['agent_calls'], sum(len(b.agent_calls) for b in self.backend.runs.values()))
        self.assertFalse(parent.program.paired_reviews)
        delivery = self.block/'delivery'/result['run_id']
        self.assertIn('valid && ready', (delivery/'engineering/design/counter.sv').read_text())
        for row in (repaired, unchanged):
            module, flow, revision = row['id'], row['flow'], row['revision']
            unit = Controller(unit_path(parent, module), F, owner=self.block)
            self.assertEqual(unit.workflow_id, flow)
            self.assertEqual(unit.program.paired_reviews, flow == 'infinity')
            self.assertNotIn('unit_flows', unit.state['baseline']['configs']['workflow'])
            run = self.backend.backend(unit.block, unit.state)
            self.assertEqual(run.regressions, revision)
            self.assertEqual(run.agent_calls.count('3.1'), revision)
            self.assertEqual(run.agent_calls.count('3.2'), revision)
            receipt = a.read_json(delivery/'modules'/module/'approval.json')
            self.assertEqual((receipt['flow'], receipt['revision'], receipt['verdict']), (flow, revision, 'PASS'))
            self.assertEqual(receipt['snapshot'], unit.state['acceptance']['approved_snapshot'])
            if flow == 'classic':
                for key in ('2.1', '2.2', '2.6', '3.5.r1', '3.5.r2', '3.5.r3'):
                    self.assertEqual(run.agent_calls.count(key), revision, key)
                self.assertEqual(receipt['result']['ready'], 3)
            else:
                self.assertEqual(flow, 'infinity')
                self.assertEqual(set(receipt['paired']), {'plan', 'exit'})
                for key in ('3.plan.gpt', '3.5.audit', '3.exit.gpt'):
                    self.assertEqual(run.agent_calls.count(key), revision, key)
                self.assertEqual(unit.state['tasks']['3.mutation']['attempt'], revision)
                self.assertTrue(run.requests)

    def test_classic_repair_reopens_planning_and_three_result_seats(self):
        self.check_repair('classic', 'infinity')

    def test_infinity_repair_requires_new_dynamic_reviews_and_measurements(self):
        self.check_repair('infinity', 'classic')

    def test_merge_reopens_classic_votes_and_infinity_exit_review(self):
        self.configure(unit_flows={'counter': 'classic', 'mask': 'infinity'})
        approve = hierarchical._approval

        def corrupt_before_merge(child):
            if child.workflow_id != target:
                return approve(child)
            task = child.state['tasks'][seat]
            submission = a.task_directory(child.block, child.state, task)/'submission.json'
            original = submission.read_bytes()
            try:
                a.write_json(submission, {})
                return approve(child)
            finally:
                a.atomic_write(submission, original)

        with patch.object(hierarchical, '_approval', side_effect=corrupt_before_merge):
            for target, seat in [('classic', '3.5.r2'), ('infinity', '3.exit.gpt')]:
                ctx = self.open()
                if ctx.state:
                    ctx.resume('重新核对审批原件', retry=True)
                result = ctx.run(200, until_stage='2')
                self.assertEqual(result['status'], 'NEEDS_HUMAN', result['wait'])
                self.assertEqual(result['wait']['task_id'], '2.units')
                self.assertIn(seat, result['wait']['reason'])
                self.assertNotIn(integration.PROOFS, ctx.state['artifacts'])
                self.assertEqual(result['tasks']['3.1'], 'PENDING')

    def test_no_direct_integration_patch_for_classic_or_infinity(self):
        self.configure(unit_flows={'counter': 'classic', 'mask': 'infinity'})
        agent = self.backend.agent

        def bypass(block, framework, state, task):
            packet, out = agent(block, framework, state, task)
            if state['flow'] == 'hierarchical' and task['id'] == '3.5.debug':
                routing = a.read_json(out/integration.ROUTING)
                routing['routes'][0].update(route='integration', unit=target, difficulty='simple')
                a.write_json(out/integration.ROUTING, routing)
            return packet, out

        self.backend.agent = bypass
        for target in ('counter', 'mask'):
            ctx = self.open()
            if ctx.state:
                ctx.resume('重新提交处理路径', retry=True)
            result = ctx.run(200)
            self.assertEqual(result['status'], 'NEEDS_HUMAN')
            self.assertEqual(result['wait']['task_id'], '3.5.debug', result['wait'])
            self.assertIn('须回派', result['wait']['reason'])
            self.assertEqual([u['revision'] for u in result['hierarchy']['units']], [1, 1])
            self.assertEqual(result['hierarchy']['routes'], [])
