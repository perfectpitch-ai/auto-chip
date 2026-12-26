"""Human-editable YAML at the workflow boundary, JSON at the process boundary."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F))
from capabilities import artifacts as a
from engine.controller import Controller
from engine.scheduler import FLOWS, RECIPES


class WorkflowYaml(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.block = Path(root.name).resolve() / 'demo'
        self.controller = Controller(self.block, F)
        self.controller.initialize('demo')
        self.path = self.block / 'config/workflow.yaml'

    def test_template_and_init_use_yaml_for_every_flow(self):
        self.assertEqual(RECIPES.name, 'workflows')
        self.assertIn('sequence:\n  - input', (RECIPES/'classic.yaml').read_text())
        template = F / 'config-templates/workflow.yaml'
        self.assertIn('flow: collab', template.read_text())
        for flow in FLOWS:
            with self.subTest(flow=flow):
                block = self.block.parent / flow
                Controller(block, F).initialize(flow, flow=flow)
                path = block / 'config/workflow.yaml'
                self.assertIn('flow: ' + flow, path.read_text())
                self.assertEqual(a.read_config(path), dict(a.read_config(template), flow=flow))
                self.assertEqual(Controller(block, F).summary()['flow'], flow)

    def test_yaml_with_nested_steps_and_handoffs_keeps_json_snapshot(self):
        self.path.write_text("""# 仅此 Block 使用
flow: collab
max_auto_steps: 100
max_parallel_agents: 2
sequence:
  - input
  - loop:
      - parallel: authors
        limit: 1  # 串行
      - sync
      - eda
      - switch: {FAIL: debug, PASS: audit}
      - resolve
  - delivery
handoffs:
  - from: "3.2"
    to: "3.3"
    files:
      engineering/verification/checklist.json:
        format: json
        required_keys: [checks, coverage]
      docs/验证方案.md:
        format: markdown
        sections: [验收条件]
""")
        (self.block / 'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        self.controller.start()
        self.assertEqual(self.controller.program.limits['authors'], 1)
        data = json.loads((self.controller.run_dir / 'config.snapshot.json').read_text())
        self.assertEqual(data['workflow']['handoffs'][-1], a.configs(self.block)['workflow']['handoffs'][0])
        body = data['workflow']['sequence'][-2]['loop']
        self.assertEqual(body[body.index('sync')+1], {'parallel': 'plan_pair'})
        self.assertEqual(body[body.index('resolve')+1], {'parallel': 'exit_pair'})
        self.assertIn('# 串行', self.path.read_text())

    def test_previous_json_and_comments_leave_baseline_unchanged(self):
        (self.block / 'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        text = self.path.read_text()
        old = a.read_config(self.path)
        a.write_json(self.path, old)
        self.controller.start()
        cfg = self.controller.state['baseline']['configs']
        self.path.write_text('# 注释\n' + text)
        self.assertEqual(a.configs(self.block), cfg)
        Controller(self.block, F).check_versions()

    def test_invalid_yaml_does_not_silently_replace_or_retype_rules(self):
        for content in (
            'flow: classic\nflow: collab', 'handoffs: [', 'flow: dual\n---\nflow: classic',
            'handoffs:\n  - from: 3.2\n    to: "3.3"', 'sequence: &cycle [*cycle]',
            '1: input', 'flow: !!python/tuple [classic]', 'flow: 2026-01-01',
            'handoffs: [{files: {a: {}, a: {}}}]', 'flow: !!bool junk',
        ):
            with self.subTest(content=content), self.assertRaisesRegex(a.HarnessError, 'workflow.yaml'):
                self.path.write_text(content)
                a.read_config(self.path)
        self.path.write_text('flow: dual\nmax_auto_steps: 100\nunknown: true')
        with self.assertRaisesRegex(a.HarnessError, 'unknown'):
            a.configs(self.block)

    def test_machine_contracts_and_evidence_still_require_json(self):
        for name in ('task.json', 'acceptance.json', 'config.snapshot.json', 'state.json', 'approved-scope.json'):
            path = self.path.with_name(name)
            path.write_text('flow: collab')
            with self.subTest(name=name), self.assertRaises(a.HarnessError):
                a.read_config(path)
