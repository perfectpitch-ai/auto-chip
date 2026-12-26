"""在真实收件、汇合和交付环节注入违规的分层演示提交。"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hierarchical_demo import DemoBackend, SPEC
from test_harness import F
from capabilities import artifacts as a
from capabilities.review import collab_audit
from capabilities.verification import hierarchy_integration as integration, hierarchy_plan
from engine.controller import Controller
from engine.nodes import hierarchical


class HierarchyGuards(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name).resolve()/'demo'
        self.backend = DemoBackend()
        self.target = None
        self.c = Controller(self.block, F, self.agent, self.backend.eda)
        self.c.initialize('demo', flow='hierarchical')
        (self.block/'inputs/BlockSPEC.md').write_text(SPEC)
        project = self.block/'config/project.yaml'
        a.write_config(project, dict(a.read_config(project), max_agent_calls=100, max_storage_bytes=100_000_000))

    def agent(self, block, framework, state, task):
        packet, out = self.backend.agent(block, framework, state, task)
        if state.get('flow') == 'hierarchical' and task['id'] == self.target:
            self.mutate(packet, out)
        return packet, out

    def refused(self, task_id, reason, mutate):
        if self.c.state and self.c.state['status'] == 'NEEDS_HUMAN':
            self.c.resume('重交当前角色的结果', retry=True)
        self.target, self.mutate = task_id, mutate
        result = self.c.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN', result['wait'])
        self.assertEqual(result['wait']['task_id'], task_id, result['wait'])
        self.assertIn(reason, result['wait']['reason'])
        self.assertIsNone(self.c.state.get('approved_snapshot'))
        self.assertEqual(result['tasks']['4'], 'PENDING')

    def test_invalid_split_never_creates_children(self):
        def unknown(_, out):
            plan = a.read_json(out/hierarchy_plan.PLAN)
            plan['units'][0]['requirements'] = ['SPEC-999']
            a.write_json(out/hierarchy_plan.PLAN, plan)
        self.refused(hierarchical.SPLIT, 'SPEC-999', unknown)
        self.assertFalse((self.block/'units').exists())
        self.assertEqual(self.c.state['hierarchy']['units'], [])

    def test_unresolved_child_audit_blocks_integration_even_with_passing_sibling(self):
        def fail_counter_audit(block, framework, state, task):
            packet, out = self.backend.agent(block, framework, state, task)
            if state.get('unit_context', {}).get('id') == 'counter' and task['id'] == collab_audit.TASK:
                report = a.read_json(out/collab_audit.REPORT)
                report['verdict'] = 'FAIL'
                report['points'][0].update(verdict='FAIL', reason='缺少反压保持检查。', suggested_side='verification')
                a.write_json(out/collab_audit.REPORT, report)
            return packet, out

        self.c.agent_backend = fail_counter_audit
        result = self.c.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], hierarchical.UNITS)
        counter, mask = result['hierarchy']['units']
        self.assertEqual(counter['audit']['verdict'], 'FAIL')
        self.assertEqual(counter['issues'], 1)
        self.assertEqual(mask['verdict'], 'PASS')
        self.assertNotIn(integration.PROOFS, self.c.state['artifacts'])
        self.assertNotIn('3.1', self.backend.backend(self.block, self.c.state).agent_calls)

    def test_merge_reopens_the_locked_child_audit(self):
        export = integration.export

        def corrupt_then_export(ctx, item, children):
            child = children[0]
            self.assertEqual(child.state['acceptance']['acceptance_status'], 'PASS')
            task = child.state['tasks'][collab_audit.TASK]
            a.write_json(a.task_directory(child.block, child.state, task)/'submission.json', {})
            return export(ctx, item, children)

        with patch.object(integration, 'export', side_effect=corrupt_then_export):
            result = self.c.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], hierarchical.UNITS)
        self.assertIn('独立审查', result['wait']['reason'])
        self.assertNotIn(integration.PROOFS, self.c.state['artifacts'])
        self.assertNotIn('3.1', self.backend.backend(self.block, self.c.state).agent_calls)

    def test_parent_cannot_overwrite_redefine_or_omit_a_frozen_unit(self):
        def overwrite(packet, out):
            name = 'engineering/design/counter.sv'
            a.atomic_write(out/name, 'module counter; endmodule\n')
            packet['artifacts'].append(dict(name=name, path=name, kind='engineering'))

        def redefine(_, out):
            with (out/'engineering/design/dut.sv').open('a') as stream:
                stream.write('module counter; endmodule\n')

        def omit(_, out):
            path = out/'engineering/design/dut.sv'
            path.write_text(path.read_text().replace('counter u_counter', 'other u_counter'))

        self.refused('3.1', '禁止覆盖', overwrite)
        self.refused('3.1', '重新定义', redefine)
        self.refused('3.1', '子模块例化', omit)
        self.assertEqual(self.backend.backend(self.block, self.c.state).regressions, 0)
        self.assertNotIn('engineering/design/counter.sv', self.c.state['artifacts'])

    def test_verification_only_observes_top_ports(self):
        for access in ('initial assert (u_dut.u_counter.count == 0);', 'initial force value = 1;', 'counter illegal ();'):
            def inside(_, out):
                inputs = out.parent/'input'
                self.assertTrue((inputs/integration.SCENARIOS).is_file())
                self.assertFalse((inputs/hierarchy_plan.PLAN).exists())
                self.assertFalse((inputs/'modules').exists())
                self.assertFalse((inputs/'engineering/design').exists())
                path = out/'engineering/verification/dut.sv'
                path.write_text(path.read_text().replace('endmodule', access+'\nendmodule'))
            with self.subTest(access=access):
                self.refused('3.2', '黑盒验证', inside)
        self.assertEqual(self.backend.backend(self.block, self.c.state).regressions, 0)

    def test_missing_scenario_or_unknown_check_cannot_start_regression(self):
        for index, check in [(2, 'CHK-001'), (1, 'CHK-999')]:
            def change(_, out):
                a.write_json(out/integration.TESTS, dict(scenarios=[dict(index=index, checks=[check])]))
            with self.subTest(index=index, check=check):
                self.refused('3.2', '集成场景', change)
        self.assertEqual(self.backend.backend(self.block, self.c.state).regressions, 0)

    def test_debug_route_must_identify_actual_failure_and_permitted_owner(self):
        cases = [(dict(target='CHK-999'), '处理路径'), (dict(unit='unknown'), '清单'),
                 (dict(unit=''), '指明具体子模块'), (dict(route='integration'), '须回派')]
        for fields, reason in cases:
            def change(_, out):
                value = a.read_json(out/integration.ROUTING)
                value['routes'][0].update(fields)
                a.write_json(out/integration.ROUTING, value)
            with self.subTest(fields=fields):
                self.refused('3.5.debug', reason, change)
        self.assertEqual(self.c.state['hierarchy']['routes'], [])
        self.assertEqual([r['revision'] for r in self.c.state['hierarchy']['units']], [1, 1])
        self.assertEqual(self.backend.backend(self.block, self.c.state).regressions, 1)

    def test_audit_must_link_each_black_box_scenario_to_real_points(self):
        for rows, reason in [([], '未逐一核对'), ([dict(index=1, points=['POINT-999'])], '未关联')]:
            def change(_, out):
                value = a.read_json(out/integration.ROUTING)
                a.write_json(out/integration.ROUTING, dict(value, scenario_points=rows))
            with self.subTest(rows=rows):
                self.refused(collab_audit.TASK, reason, change)
        self.assertEqual(self.c.state['collab']['audits'], [])
        self.assertEqual(self.backend.backend(self.block, self.c.state).regressions, 2)
        self.assertEqual(len(self.c.state['hierarchy']['routes']), 1)

    def test_delivery_catches_stale_revision_and_changed_export_after_freeze(self):
        self.c.run(100, until_stage='2')
        for _ in range(60):
            if self.c.state.get('approved_snapshot'):
                break
            result = self.c.run(1)
            self.assertEqual(result['status'], 'READY', result['wait'])
        self.assertTrue(self.c.state.get('approved_snapshot'))
        self.c.state['hierarchy']['units'][0]['revision'] += 1
        name = 'modules/counter/rtl/counter.sv'
        a.artifact_path(self.c.run_dir, name).write_text('module counter; endmodule\n')
        result = self.c.run(1)
        self.assertEqual(result['status'], 'COMPLETE')
        self.assertEqual(result['acceptance']['acceptance_status'], 'FAIL')
        reasons = result['acceptance']['failures']
        self.assertTrue(any('模块审查与集成版本不符' in r for r in reasons), reasons)
        self.assertIn('current_view_mismatch:'+name, reasons)
