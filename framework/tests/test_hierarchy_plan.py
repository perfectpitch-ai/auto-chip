"""模块计划的范围、来源隔离、可复现拆分和子线编号。"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities import artifacts as a, scope
from capabilities.verification import hierarchy_plan as hp


class ModulePlanTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name)
        self.spec = self.block/'inputs/BlockSPEC.md'
        self.cfg = dict(project=dict(inputs={'spec': 'inputs/BlockSPEC.md'}), agents={})
        self.units = [
            dict(id='counter', summary='有效握手计数。', requirements=['SPEC-001', 'SPEC-002'],
                 interface='输入 clk, rst_n, valid, ready 各 1 位，输出 count[7:0]。上升沿更新。'),
            dict(id='watchdog', summary='监控停顿。', requirements=['SPEC-001', 'SPEC-003'],
                 interface='输入 clk, rst_n, valid, ready 各 1 位，输出 stall。上升沿采样。')]
        self.plan = dict(top='stream_top', units=self.units, integration_requirements=['SPEC-004', 'SPEC-001'],
                         scenarios=['连续停顿后同拍释放，比较顶层输出的计数值及告警。'])
        self.freeze('# 原始规格\nSPEC-001 低有效同步复位。\nSPEC-002 握手计数。\n'
                    '满值后回卷。![时序](assets/spec-count.png)\n'
                    'SPEC-003 超时告警。\nSPEC-004 顶层跨模块仲裁。\n')

    def freeze(self, text):
        a.atomic_write(self.spec, text)
        self.state = dict(baseline=a.snapshot(self.block, self.cfg, flow='hierarchical'))

    def check(self, plan=None):
        hp.validate(self.block, self.state, self.plan if plan is None else plan)

    def child(self, index=0):
        return hp.unit_spec(self.block, self.state, self.plan, self.units[index])

    def test_shared_requirements_frozen_excerpts_and_isolated_scope(self):
        original = copy.deepcopy(self.plan)
        self.check()
        self.spec.write_text('SPEC-001 修改后的内容不能污染已固定的计划。')
        first, second = self.child(), self.child(1)
        self.assertIn('L4 满值后回卷。![时序](assets/spec-count.png)', first)
        self.assertIn('超时告警', second)
        self.assertNotIn('超时告警', first)
        self.assertNotIn('握手计数', second)
        for text, unit in zip((first, second), self.units):
            self.assertIn('低有效同步复位', text)
            self.assertIn(unit['interface'], text)
            self.assertIn(unit['summary'], text)
            self.assertEqual(set(scope.IDENT.findall(text)), set(unit['requirements']))
            self.assertNotIn(self.plan['scenarios'][0], text)
            self.assertNotIn('顶层跨模块仲裁', text)
        self.assertEqual(self.plan, original)
        self.assertEqual(first, self.child())
        with self.assertRaises(a.HarnessError):
            hp.unit_spec(self.block, self.state, self.plan, dict(self.units[0], id='foreign'))

    def test_complete_coverage_and_safe_unique_names(self):
        invalid = [dict(self.plan, integration_requirements=[]),
                   dict(self.plan, integration_requirements=['SPEC-004', 'SPEC-099']),
                   dict(self.plan, integration_requirements=['SPEC-004']*2),
                   dict(self.plan, units=[]), dict(self.plan, scenarios=[]),
                   dict(self.plan, scenarios=['   ']), dict(self.plan, top='COUNTER'),
                   dict(self.plan, units=self.units+[dict(self.units[0], id='Counter')])]
        for change in (dict(requirements=[]), dict(requirements=['SPEC-002']*2),
                       dict(requirements=['SPEC-002', 'SPEC-999']), dict(summary='  '),
                       dict(interface='\n  '), dict(children=['nested'])):
            invalid.append(dict(self.plan, units=[dict(self.units[0], **change), self.units[1]]))
        for name in ('../counter', 'sub/path', 'x.sv', 'top\n', '0abc', 'a'*97):
            invalid.append(dict(self.plan, top=name))
            invalid.append(dict(self.plan, units=[dict(self.units[0], id=name), self.units[1]]))
        for plan in invalid:
            with self.subTest(plan=plan), self.assertRaises(a.HarnessError):
                self.check(plan)
        self.units[1]['requirements'].append('SPEC-004')
        self.check(dict(self.plan, integration_requirements=[]))

    def test_optional_unit_flow_is_a_single_nonrecursive_delivery_workflow(self):
        for flow in ('classic', 'collab', 'infinity'):
            with self.subTest(flow=flow):
                self.check(dict(self.plan, units=[dict(self.units[0], flow=flow), self.units[1]]))
        for flow in ('hierarchical', 'dual', 'parallel', 'critic', 'test-first', 'ablation',
                     '../collab', '', 'COLLAB', None, True, [], {}):
            with self.subTest(flow=flow), self.assertRaises(a.HarnessError):
                self.check(dict(self.plan, units=[dict(self.units[0], flow=flow), self.units[1]]))

    def test_plain_markdown_does_not_require_examples_or_cited_ids(self):
        self.freeze('## SPEC-001 复位\n- **SPEC-002**：握手遵守外部约定 REF-003。\n'
                    '| 1 | \x60SPEC-003\x60 | 产生告警 |\n1. SPEC-004 仲裁\n'
                    'SPEC-005：示例文字\n> SPEC-006 引文\n~~~\nSPEC-007 示例代码\n~~~\n')
        self.check()
        self.assertIn('产生告警', self.child(1))
        for clause in ('SPEC-001', 'SPEC-002', 'SPEC-003', 'SPEC-004'):
            plan = copy.deepcopy(self.plan)
            for group in [plan['integration_requirements']] + [u['requirements'] for u in plan['units']]:
                if clause in group:
                    group.remove(clause)
            with self.subTest(clause=clause), self.assertRaisesRegex(a.HarnessError, clause):
                self.check(plan)

    def test_legacy_nonstandard_clause_in_prose(self):
        self.freeze('本模块遵守 Device-REQ-7 的计数规则。')
        self.units[0]['requirements'] = ['Device-REQ-7']
        self.plan.update(units=self.units[:1], integration_requirements=[])
        self.check()
        self.assertIn('计数规则', self.child())
        self.assertEqual(hp.unit_ids(self.units[0]), ['Device-REQ-7'])
        self.freeze('未提供任何可定位编号。')
        with self.assertRaises(a.HarnessError):
            self.check()

    def test_one_line_html_table_is_partitioned_by_clause_without_renumbering(self):
        self.freeze('<table><tbody>' + ''.join(
            f'<tr><td align="left"><b>SPEC-00{i}</b></td><td>动作{i}</td></tr>' for i in range(1, 5))
            + '</tbody></table>')
        child = self.child()
        self.assertEqual(child.count('> L1 '), 2)
        self.assertIn('动作2', child)
        self.assertNotIn('动作3', child)
        self.assertNotIn('动作4', child)
        self.plan['integration_requirements'] = []
        with self.assertRaisesRegex(a.HarnessError, 'SPEC-004'):
            self.check()

    def test_approved_lines_and_local_ids_do_not_leak_other_input_roles(self):
        text = ('SPEC-001 脉冲启动。\n有效周期为一拍。\n无握手期间保持。\n'
                'SPEC-001 此处只作交叉引用。\nSPEC-005 过时描述。\n')
        a.atomic_write(self.spec, text)
        for key, body in [('requirements', 'REQ-001 顶层其他需求'), ('design_constraints', 'DC-001 其他约束'),
                          ('verification_constraints', 'VC-001 私有验证要求')]:
            path = 'inputs/' + a.INPUTS[key]
            self.cfg['project']['inputs'][key] = path
            a.atomic_write(self.block/path, body)
        self.cfg['project']['assurance'] = dict(requirements=True)
        approved = scope.draft(self.block, self.cfg)
        approved.update(approved_by='fixture', coverage_targets=[
            dict(id='COV-'+kind, kind=kind, config='default', threshold=90, requirement_id='SPEC-001')
            for kind in ('code', 'functional')])
        for row in approved['requirements']:
            if row['id'] == 'SPEC-001':
                row.update(lines=[1, 2], checks=['CHECK-PRIVATE'])
            if row['id'] == 'SPEC-005':
                row.update(kind='excluded', reason='历史示例')
        approved['requirements'].append(dict(id='LOCAL-on-stall', source='spec', kind='required',
                                             lines=[3], reason='无编号原文', checks=[]))
        a.write_config(self.block/scope.FILE, approved)
        self.freeze(text)
        inputs = scope.view(self.state['baseline'], {'id': '2.split'})
        self.assertEqual(set(inputs), {'scope/design.json'})
        shared = json.loads(a.Store(self.block).get(inputs['scope/design.json']))['requirements']
        self.assertEqual({r['id'] for r in shared}, {'REQ-001', 'DC-001', 'SPEC-001', 'LOCAL-on-stall'})
        self.assertTrue(all(set(r) == {'id', 'lines', 'source'} for r in shared))
        self.units[0]['requirements'] = ['SPEC-001', 'LOCAL-on-stall']
        self.units[1]['requirements'] = ['LOCAL-on-stall']
        self.plan['integration_requirements'] = []
        self.check()
        child = self.child()
        for expected in ('L1 SPEC-001 脉冲启动', 'L2 有效周期为一拍', 'L3 无握手期间保持', 'LOCAL-on-stall'):
            self.assertIn(expected, child)
        for excluded in ('交叉引用', '过时描述', '私有验证要求', '其他需求', '其他约束', 'CHECK-PRIVATE'):
            self.assertNotIn(excluded, child)
        ids = hp.unit_ids(self.units[0])
        self.assertEqual(ids[0], 'SPEC-001')
        self.assertEqual(hp.unit_ids(self.units[1]), ids[1:])
        local_state = dict(baseline=dict(inputs={'spec': a.Store(self.block).put(child)}))
        self.assertEqual(a.original_requirement_ids(self.block, local_state), set(ids))
        scope.check_matrix(self.block, local_state, dict(required_tools=[], coverage_targets=[],
                           requirements=[dict(id=key, source='spec') for key in ids]))
        for clause in ('SPEC-005', 'REQ-001', 'DC-001', 'VC-001'):
            with self.subTest(clause=clause), self.assertRaisesRegex(a.HarnessError, clause):
                self.check(dict(self.plan, integration_requirements=[clause]))
        self.units[0]['requirements'] = ['LOCAL-on-stall']
        with self.assertRaisesRegex(a.HarnessError, 'SPEC-001'):
            self.check()
