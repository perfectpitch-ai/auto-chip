"""Direct collaboration through the normal scheduler, with synthetic evidence."""
import tempfile
import unittest
from pathlib import Path
from test_harness import SyntheticBackend, F
from engine.controller import Controller
from capabilities import artifacts as a, direct


class DirectTest(unittest.TestCase):
    def run_block(self, failures=0, reject_exit=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        block = Path(tmp.name).resolve()/'block'
        backend = SyntheticBackend(fail_rounds=failures)
        ctx = Controller(block, F, backend.agent, backend.eda)
        self.assertEqual(ctx.initialize('example')['workflow_id'], direct.FLOW)
        cfg = block/"config/project.yaml"
        a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=100, max_storage_bytes=100_000_000))
        (block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        result = ctx.run(100, until_stage='2')
        self.assertEqual(result['tasks']['3.sync'], 'DONE', result['wait'])
        self.assertFalse(set(direct.REPORTS.values()) & ctx.state['artifacts'].keys())
        self.assertFalse(any('方案' in path for path in ctx.state['artifacts']))
        def agent(block, framework, state, task):
            packet, out = backend.agent(block, framework, state, task)
            if reject_exit and task['id'] == '3.exit.gpt' and task['attempt'] == 1:
                path = out/task['outputs'][0]
                report = a.read_json(path)
                report.update(verdict='FAIL', issues=[dict(
                    severity='P1', category='missing_check', scenario_id='SC-001',
                    requirement_id='SPEC-001', check_ids=['CHK-001'], suggested_side='verification',
                    problem='遗漏保持场景', action='补停顿判据',
                    evidence_refs=['sources/BlockSPEC.md#L1', 'engineering/verification/dut.sv#L4'])])
                a.write_json(path, report)
            return packet, out

        ctx = Controller(block, F, agent, backend.eda)
        result = ctx.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS', result['acceptance'])
        self.assertNotIn('3.plan', result['tasks'])
        self.assertNotIn('3.plan.gpt', result['tasks'])
        for key, name in direct.REPORTS.items():
            self.assertEqual(backend.agent_calls.count(key), 2 if reject_exit else 1)
            delivery = block/'delivery'/ctx.state['run_id']
            self.assertTrue(a.artifact_path(delivery, name).is_file())
            self.assertEqual(a.read_json(delivery/'manifest.json')['workflow_id'], direct.FLOW)
            self.assertEqual(ctx.state['artifacts'][name]['attempt'], ctx.state['tasks'][key]['attempt'])
            self.assertIn(name, ctx.state['approved_snapshot']['artifacts'])
            self.assertLess(backend.agent_calls.index(key), backend.agent_calls.index('3.5.audit'))
            if failures:
                self.assertLess(backend.agent_calls.index('3.5.debug'), backend.agent_calls.index(key))

    def test_exit_repair_regenerates_both_reports(self):
        self.run_block(reject_exit=True)

    def test_pass(self):
        self.run_block()

    def test_debug_before_reports(self):
        self.run_block(1)

    def test_strict_document_checks_follow_build(self):
        from capabilities.verification import quality
        with tempfile.TemporaryDirectory() as root:
            store = a.Store(Path(root))
            artifacts = {}
            state = dict(workflow_id=direct.FLOW, artifacts=artifacts,
                         baseline=dict(configs=dict(project=dict(assurance=dict(implementation=True)))))
            def add(name, raw):
                artifacts[name] = dict(sha256=store.put(raw))
            add('engineering/design/dut.sv', 'module dut(input logic a, output logic y); endmodule')
            add('engineering/verification/tb.sv', 'initial $display("HARNESS_CHECK C1 PASS");')
            spec = dict(required_checks=['C1'])
            add('contracts/acceptance.json', a.canonical(spec))
            result = quality.static_report(Path(root), state, spec)
            self.assertFalse(result['failures'])
            add(quality.PROOF, a.canonical(result))
            quality.check_report(Path(root), state, direct.DESIGN, '| a | 输入 | 1 |\n| y | 输出 | 1 |')
            quality.check_report(Path(root), state, direct.VERIFICATION, 'C1 通过')
            for path, body in [(direct.DESIGN, '| a | 输入 | 2 |'), (direct.VERIFICATION, 'C11')]:
                with self.assertRaises(a.HarnessError):
                    quality.check_report(Path(root), state, path, body)
