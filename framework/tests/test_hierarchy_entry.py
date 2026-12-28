"""Exercise selection, preflight and a single parent with three different children."""
import sys
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hierarchical_demo import DemoBackend, SPEC
from infinity_demo import fixture_tools
from test_harness import F
import harness
from capabilities import artifacts as a
from capabilities.verification.hierarchy_plan import PLAN
from engine.controller import Controller
from engine.scheduler import Workflow


class ThreeUnits(DemoBackend):
    """Separate the handshake decision from the two-module fixture."""
    def agent(self, block, framework, state, task):
        key = task['id']
        if state.get('unit_context', {}).get('id') == 'handshake':
            packet, out = self.backend(block, state).agent(block, framework, state, task)
            if key == '3.1':
                name = 'engineering/design/handshake.sv'
                (out/'engineering/design/dut.sv').rename(out/name)
                (out/name).write_text('module handshake(input logic valid, ready, output logic take);\n'
                                      'assign take = valid && ready;\nendmodule\n')
                for row in packet['artifacts']:
                    if row['name'] == 'engineering/design/dut.sv':
                        row.update(name=name, path=name)
            elif key == '3.2':
                (out/'engineering/verification/dut.sv').write_text(
                    'module tb; logic valid, ready, take; handshake dut (.*);\n'
                    'initial begin valid=1; ready=0; #1; assert (!take); ready=1; #1; assert (take); end\n'
                    'endmodule\n')
            return packet, out
        packet, out = super().agent(block, framework, state, task)
        if key == '2.split':
            plan = a.read_json(out/PLAN)
            plan['units'].append(dict(id='handshake', requirements=['SPEC-001'],
                                      summary='判断有效握手', interface='组合输出 take = valid && ready'))
            a.write_json(out/PLAN, plan)
        elif state['flow'] == 'hierarchical' and key == '3.1':
            top = out/'engineering/design/dut.sv'
            top.write_text(top.read_text().replace('  counter u_counter', '  wire take; handshake u_hs (.*); counter u_counter')
                           .replace('.ready(ready)', '.ready(take)'))
        return packet, out


class HierarchyEntry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.block = Path(temp.name).resolve()/'top'
        Controller(self.block, F).initialize('top', flow='hierarchical')
        (self.block/'inputs/BlockSPEC.md').write_text(SPEC)
        fixture_tools(self.block, calls=180)
        config = self.block/'config/workflow.yaml'
        a.write_config(config, dict(a.read_config(config), unit_flows={'handshake': 'classic'}))

    def test_default_child_policy_is_limited_to_single_block_profiles(self):
        release = self.block.parent/'framework'
        shutil.copytree(F/'workflows', release/'workflows')
        shutil.copytree(F/'schemas', release/'schemas')
        source = a.read_config(release/'workflows/hierarchical.yaml')
        step = source['phases']['子模块开发与验收'][0]
        for name in ('classic', 'collab', 'infinity', 'hierarchical', 'critic', 'dual'):
            step['foreach'] = name
            a.write_config(release/'workflows/custom.yaml', source)
            if name in ('hierarchical', 'critic', 'dual'):
                with self.assertRaises(a.HarnessError):
                    Workflow('custom', framework=release)
                continue
            flow = Workflow('custom', framework=release)
            self.assertEqual(flow.subflow, name)
            flow.sequence[1]['foreach'] = 'classic' if name == 'collab' else 'collab'
            with self.assertRaisesRegex(a.HarnessError, '不得切换默认子流程'):
                Workflow('custom', flow.sequence, framework=release)

    def test_doctor_checks_pinned_child_prerequisites_without_starting(self):
        listing = harness.workflows('hierarchical')
        self.assertEqual(set(listing['unit_flows']), {'classic', 'infinity', 'collab'})
        self.assertEqual(listing['default_unit_flow'], 'collab')
        config = self.block/'config/workflow.yaml'
        a.write_config(config, dict(a.read_config(config), unit_flows={'counter': 'infinity'}))
        with patch.object(harness.agent_runner, 'preflight', return_value=[]), \
             patch.object(harness.eda_runner, 'preflight', return_value=[]):
            report = harness.doctor(self.block)
        self.assertFalse(report['ready'])
        self.assertEqual(report['unit_flows'], {'counter': 'infinity'})
        self.assertTrue(any('counter (infinity)' in msg and 'VCS' in msg for msg in report['problems']))
        self.assertFalse((self.block/'units').exists())
        self.assertFalse((self.block/'state/state.json').exists())

    def test_mixed_three_unit_integration(self):
        backend = ThreeUnits(flows={'mask': 'infinity'})
        def open_parent():
            return Controller(self.block, F, backend.agent, backend.eda)
        first = open_parent().run(2)
        self.assertEqual(first['tasks']['2.split'], 'DONE', first['wait'])
        units = first['hierarchy']['units']
        expected = {'counter': 'collab', 'mask': 'infinity', 'handshake': 'classic'}
        self.assertEqual({r['id']: r['flow'] for r in units}, expected)
        result = open_parent().run(100, until_stage='2')
        self.assertEqual(result['tasks']['2.units'], 'DONE', result['wait'])
        parent = open_parent()
        result = parent.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual({r['id']: r['revision'] for r in result['hierarchy']['units']},
                         {'counter': 2, 'mask': 1, 'handshake': 1})
        folder = self.block/'delivery'/result['run_id']
        for unit, flow in expected.items():
            proof = a.read_json(folder/'modules'/unit/'approval.json')
            self.assertEqual((proof['flow'], proof['verdict']), (flow, 'PASS'))
        sources = a.allowed_sources(parent.state, parent.state['tasks']['3.2'])
        self.assertFalse(any(p.startswith('modules/') or p == PLAN for p in sources))
