"""Infinity routes must survive retries and never exchange evidence across attempts."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

import infinity
import portfolio
import server

FRAMEWORK = Path(__file__).resolve().parents[1] / 'framework'
sys.path[:0] = [str(FRAMEWORK), str(FRAMEWORK / 'tests')]
from engine.controller import Controller
from capabilities import artifacts as a
from infinity_demo import Backend, configure, proposal


def records(block, state=None):
    status = server.snapshot(block)
    view = server.BlockView(block)
    state = state or server.load_state(block)
    atlas = portfolio.Portfolio({'bus':block}, server.open_file, server.TASK_STEP).collect()
    return (status, atlas['flows'][0], view.metrics.collect(state),
            view.interactions.collect(state, status['files']))


class InfinityMonitorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'block'
        self.backend = Backend()
        self.session = Controller(self.block, FRAMEWORK, self.backend.agent, self.backend.eda)
        configure(self.session)

    def test_initial_selection_has_no_invented_stages_and_locks_at_start(self):
        panel = portfolio.Portfolio({'bus':self.block}, server.open_file, server.TASK_STEP)
        status = server.snapshot(self.block)
        row, = panel.collect()['flows']
        for snapshot in (row, status):
            self.assertEqual(snapshot['workflow_id'], 'infinity')
            self.assertEqual(snapshot['status'], 'NOT_STARTED')
            self.assertFalse(snapshot['phases'])
            self.assertFalse(snapshot.get('infinity'))
        self.session.run(1)
        (self.block/'config/workflow.yaml').write_text('flow: classic\n')
        for snapshot in (server.snapshot(self.block), panel.collect()['flows'][0]):
            self.assertEqual(snapshot['workflow_id'], 'infinity')
            self.assertEqual([g['action'] for g in snapshot['infinity']['stages']], ['input'])

    def test_adaptive_stages_only_and_fork_join_without_disclosing_notes(self):
        self.backend.plans = [proposal('consult', ('risk','architecture'), title='检查峰值带宽',
                                       outlook=['候选额外回归'])]
        self.session.run(2)
        status, row, _, _ = records(self.block)
        graph = status['infinity']
        self.assertEqual(row['workflow_id'], 'infinity')
        self.assertFalse(row['phases'])
        self.assertEqual([s['name'] for s in graph['stages']], ['固定原始输入','检查峰值带宽'])
        self.assertEqual(graph['stages'][-1]['outlook'], ['候选额外回归'])
        self.assertNotIn('outlook', row['infinity']['stages'][-1])
        self.assertNotIn('reason', row['infinity']['stages'][-1])
        self.assertNotIn('候选额外回归', json.dumps(graph['nodes'], ensure_ascii=False))
        self.assertEqual(len(graph['nodes']), 4)
        self.assertTrue(any(n['id']=='4' for n in status['task_graph']))
        self.assertFalse(any(n['task']=='4' for n in graph['nodes']))
        self.session.run(3)
        status, row, meter, log = records(self.block)
        nodes = status['infinity']['nodes']
        self.assertEqual(nodes[2]['deps'],nodes[3]['deps'])
        self.assertEqual(nodes[2]['deps'],[nodes[1]['id']])
        self.assertEqual(nodes[4]['deps'],[nodes[2]['id'],nodes[3]['id']])
        self.assertEqual(nodes[2]['risk'], 'medium')
        self.assertEqual(nodes[3]['count'], 1)
        self.assertNotIn('分别核对两种输入', json.dumps([status['infinity'],row,log], ensure_ascii=False))
        self.assertFalse(any(f['path'].startswith('infinity/') for f in status['files']))
        self.assertEqual(meter['usage']['jobs'], self.session.state['counters']['agent_calls'])
        self.assertIsNone(meter['usage']['total'])
        self.assertEqual(log['unavailable'], 0)

    def test_repair_keeps_both_measured_results_and_approvals(self):
        self.backend.functional = [99.61,100]
        result = self.session.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        status, row, meter, log = records(self.block)
        graph = status['infinity']
        self.assertEqual(status['acceptance'], 'PASS')
        self.assertEqual([s['evidence'] for s in graph['stages']],
                         [s['evidence'] for s in row['infinity']['stages']])
        gates = [s for s in graph['stages'] if s['action']=='verify']
        self.assertEqual([g['round'] for g in gates], [1,2])
        self.assertEqual([g['evidence']['gate'] for g in gates], ['FAIL','PASS'])
        self.assertEqual([g['evidence']['functional'] for g in gates], [99.61,100])
        self.assertEqual(gates[0]['evidence']['declared_functional'], [95])
        self.assertEqual(gates[-1]['evidence']['scenarios'], 'PASS')
        view = server.BlockView(self.block)
        spec = server.acceptance_matrix(self.session.state, view.read)
        quality = server.quality.collect(self.session.state, spec, view.read)
        self.assertEqual([r['threshold'] for r in quality['coverage']], [100,100])
        self.assertEqual([r['declared_threshold'] for r in quality['coverage']], [90,95])
        self.assertEqual(graph['stages'][-1]['evidence']['acceptance'], 'PASS')
        runs = [n for n in graph['nodes'] if n['task']=='3.4']
        self.assertEqual([n['status'] for n in runs],['FAIL','DONE'])
        self.assertEqual([n['latest'] for n in runs],[False,True])
        self.assertEqual([r['status'] for r in log['items'] if r['task']=='3.4'],['FAIL','PASS'])
        self.assertEqual(len([r for r in log['items'] if r['task']=='3.plan']),2)
        self.assertEqual(len([r for r in log['items'] if r['task']=='3.exit']),1)
        self.assertEqual(len(status['loops']),1)
        self.assertEqual(log['unavailable'],0)
        recorded = [t for stage in meter['stages'] for step in stage['steps'] for t in step['tasks']]
        self.assertEqual(len(recorded),len([n for n in graph['nodes'] if n['start']]))
        self.assertEqual({(t['task'],t['started_at']) for t in recorded},
                         {(n['task'],n['start']) for n in graph['nodes'] if n['start']})

    def test_rejected_exit_does_not_create_a_phantom_delivery_or_break_the_route(self):
        def reject_once(block, framework, state, task):
            packet, out = self.backend.agent(block, framework, state, task)
            if (task['id'], state['collab']['round']) in {('3.plan.gpt', 1), ('3.exit.gpt', 2)}:
                report = out / task['outputs'][0]
                issue = dict(requirement_id='SPEC-001', check_ids=['CHK-001'], suggested_side='both',
                             severity='P1', category='missing_check', scenario_id='SC-001',
                             problem='缺少保持场景', action='补充断言',
                             evidence_refs=['sources/BlockSPEC.md#L1', 'engineering/verification/dut.sv#L4'])
                a.write_json(report, dict(a.read_json(report), summary='私有意见', verdict='FAIL', issues=[issue]))
            return packet, out

        self.session.agent_backend = reject_once
        result = self.session.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertNotIn('私有意见', a.canonical(self.backend.requests))
        status, row, _, log = records(self.block)
        graph = status['infinity']
        self.assertEqual(len(status['loops']), 2)
        self.assertEqual(row['total'], len(log['items']))
        self.assertEqual(row['done'], row['total'])
        self.assertEqual(len(graph['nodes']), row['total'])
        self.assertEqual(sum(n['task']=='4' for n in graph['nodes']), 1)
        returned, = [s for s in graph['stages'] if s['action']=='release' and s['status']=='RETURNED']
        self.assertEqual(returned['not_started'], ['4'])
        last = returned['tasks'][-1]
        index = next(i for i,n in enumerate(graph['nodes']) if n['id']==last)
        self.assertEqual(graph['nodes'][index+1]['deps'], [last])

    def test_planner_and_expert_gateway_usage_and_partial_tokens_not_double_counted(self):
        self.backend.plans = [proposal('consult',('interface','analysis'))]
        self.session.run(4)
        state = deepcopy(self.session.state)
        planned = [k for k in state['tasks'] if infinity.actor(k)]
        for i, key in enumerate(planned):
            receipt = dict(source='gateway_https_responses', requests=1, completed=1,
                           actual_model='example', expected_model='example', input_tokens=20, output_tokens=7)
            state['tasks'][key]['model_audit'] = receipt
            state['tasks'][key]['record']['model_audit'] = receipt
        meter = records(self.block, state)[2]
        self.assertEqual(meter['usage']['total'],81)
        actors = {row['actor']:row for row in meter['actors']}
        self.assertEqual(actors['planner']['usage']['total'],27)
        self.assertEqual(actors['expert']['usage']['total'],54)
        state['tasks'][planned[-1]]['model_audit'].pop('output_tokens')
        meter = records(self.block, state)[2]
        self.assertTrue(meter['usage']['partial'])
        self.assertEqual(meter['usage']['total'],74)
        self.assertEqual(meter['usage']['reported'],2)

    def test_rebase_keeps_history_out_of_current_dependencies_and_metrics_match(self):
        self.backend.plans = [proposal('consult',('risk',))]
        self.session.run(3)
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 新的输入版本。\n')
        self.session.resume('固定第二版输入',accept_changes=True)
        self.session.run(3)
        status, row, meter, log = records(self.block)
        nodes = status['infinity']['nodes']
        self.assertEqual([n['prior'] for n in nodes],[True]*3+[False]*3)
        self.assertFalse(any(n['latest'] for n in nodes[:3]))
        self.assertEqual(nodes[3]['deps'],[])
        self.assertEqual(len(nodes),len(row['infinity']['nodes']))
        self.assertEqual(meter['usage']['jobs'],4)
        self.assertEqual([r.get('prior_baseline',False) for r in log['items']], [True]*3+[False]*3)
        self.assertEqual(log['unavailable'],0)

    def test_bad_stage_does_not_become_an_authorized_task(self):
        self.session.run(2)
        state = deepcopy(self.session.state)
        state['infinity']['stages'][1]['members'][0]['task']='2.inf.e0.s001.w1'
        with self.assertRaises(ValueError):
            infinity.project(state, [], server.TASK_STEP, detail=True)
        state['workflow_id']='collab'
        self.assertIsNone(infinity.project(state, [], server.TASK_STEP, detail=True))
        self.assertEqual(infinity.steps(state, {}), {})
