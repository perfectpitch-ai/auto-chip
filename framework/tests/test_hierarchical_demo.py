"""合成的分层集成闭环，保留两条子线与顶层的真实提交及冻结记录。"""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hierarchical_demo import DemoBackend, PLAN, SCENARIO, SPEC
from test_harness import F
from capabilities import artifacts as a
from capabilities.review import collab_audit
from capabilities.verification import hierarchy_integration as integration
from engine.controller import Controller
from engine.nodes.hierarchical import unit_path


class HierarchicalDemoTest(unittest.TestCase):
    def check_audit(self, delivery, spec, statement):
        point, = a.read_json(a.artifact_path(delivery, collab_audit.REPORT))['points']

        def line(key):
            logical, number = point[key].rsplit('#L', 1)
            path = spec if logical == 'sources/BlockSPEC.md' else a.artifact_path(delivery, logical)
            return path.read_text().splitlines()[int(number) - 1]

        self.assertIn(SPEC.strip(), line('spec_ref'))
        self.assertIn(statement, line('rtl_ref'))
        self.assertIn('=', line('stimulus_ref'))
        self.assertIn('assert (', line('tb_ref'))

    def test_module_repair_then_black_box_audit_repair(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        block = Path(temp.name).resolve()/'demo'
        backend = DemoBackend()
        controller = Controller(block, F, backend.agent, backend.eda)
        controller.initialize('demo', flow='hierarchical')
        (block/'inputs/BlockSPEC.md').write_text(SPEC)
        project = block/'config/project.yaml'
        a.write_config(project, dict(a.read_config(project), max_agent_calls=100, max_storage_bytes=100_000_000))
        result = controller.run(max_steps=100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS', result['acceptance'])
        h = result['hierarchy']
        self.assertEqual(h['top'], 'dut')
        self.assertEqual([(r['target'], r['route'], r['unit']) for r in h['routes']],
                         [('CHK-001', 'module', 'counter'), ('POINT-001', 'integration', '')])
        self.assertEqual([(u['id'], u['revision'], u['verdict']) for u in h['units']],
                         [('counter', 2, 'PASS'), ('mask', 1, 'PASS')])
        self.assertEqual({b.module: b.regressions for b in backend.runs.values()}, {'dut': 3, 'counter': 2, 'mask': 1})
        root = backend.backend(block, controller.state)
        self.assertEqual([t for t in root.agent_calls if t.startswith('3.5.')], ['3.5.debug', '3.5.audit', '3.5.audit'])
        self.assertEqual([r['verdict'] for r in controller.state['collab']['audits']], ['FAIL', 'PASS'])
        self.assertEqual(len(controller.state['issues']), 2)
        self.assertTrue(all(issue['resolved'] for issue in controller.state['issues'].values()))
        delivery = block/'delivery'/result['run_id']
        self.check_audit(delivery, block/'inputs/BlockSPEC.md', 'mask u_mask')
        for row, contract in zip(h['units'], PLAN['units']):
            unit = row['id']
            exported = delivery/'modules'/unit/'rtl'/(unit+'.sv')
            self.assertEqual(exported.read_bytes(), (delivery/'engineering/design'/(unit+'.sv')).read_bytes())
            self.assertEqual(a.read_json(delivery/'modules'/unit/'acceptance.json')['acceptance_status'], 'PASS')
            child = unit_path(controller, unit)
            spec = child/'inputs/BlockSPEC.md'
            self.assertEqual(spec.read_bytes(), (delivery/'modules'/unit/'BlockSPEC.md').read_bytes())
            self.assertIn(contract['interface'], spec.read_text())
            self.assertNotIn(SCENARIO, spec.read_text())
            versions = child/'delivery'/row['run_id']
            current = versions/('r%d' % row['revision'])
            self.check_audit(current, spec, 'valid && ready' if unit == 'counter' else 'mask_en ?')
            if unit == 'counter':
                self.assertIn('if (valid)', (versions/'r1/engineering/design/counter.sv').read_text())
        self.assertIn('valid && ready', (delivery/'engineering/design/counter.sv').read_text())
        self.assertIn('#1; assert (value == 1);', (delivery/'engineering/verification/dut.sv').read_text())
        self.assertTrue((delivery/'documents/分层集成报告.md').is_file())
        self.assertTrue((delivery/integration.PROOFS).is_file())
