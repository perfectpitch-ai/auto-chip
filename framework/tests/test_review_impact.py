"""Offline checks of evidence navigation, repair scope and the actual GPT dispatch."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F, SyntheticBackend
from capabilities import artifacts as a
from capabilities.review import collab_review, review_delta as d, review_impact as impact
from engine.controller import Controller

TB = 'engineering/verification/dut.sv'
RTL = 'engineering/design/dut.sv'
SPEC = 'sources/BlockSPEC.md'
BASE = """module tb;
  logic a, y;
  initial begin
    a = 1'b1;
    assert (y == a);
  end
endmodule
"""
CHECK = '    if (y !== 1\'b1) $fatal(1, "missing expected response");\n'
FIX = BASE.replace('  end\n', CHECK + '  end\n')


def issue():
    return dict(severity='P1', category='missing_check', suggested_side='verification',
                scenario_id='SC-001', requirement_id='SPEC-001', check_ids=['CHK-001'],
                problem='private counterexample', action='check for unknown y',
                evidence_refs=[SPEC+'#L1', TB+'#L5'])


class Impact(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = a.Store(self.root)
        self.mapping = [
            dict(id='SC-001', check_id='CHK-001', stimulus_ref=TB+'#L4', checker_ref=TB+'#L5'),
            dict(id='SC-002', check_id='CHK-002', stimulus_ref=TB+'#L4', checker_ref=TB+'#L5')]
        self.scenarios = [dict(id=row['id'], requirement_id='SPEC-00'+str(i), source_ref=SPEC+'#L'+str(i))
                          for i, row in enumerate(self.mapping, 1)]
        self.old = {TB:self.store.put(BASE), RTL:self.store.put('module dut; endmodule'),
                    SPEC:self.store.put('SPEC-001\nSPEC-002\n'),
                    impact.CRITERIA:self.put(dict(scenarios=self.scenarios)),
                    impact.MAPPING:self.put(dict(scenarios=self.mapping)),
                    impact.MATRIX:self.put(dict(requirements=[dict(id=r['requirement_id'],checks=[m['check_id']])
                                                              for r,m in zip(self.scenarios,self.mapping)]))}
        self.new = {**self.old, TB:self.store.put(FIX)}

    def put(self, data):
        return self.store.put(a.canonical(data))

    def scope(self, *, current=None, old=None, finding=None):
        current = current or self.new
        old = old or self.old
        changes = d.compare(self.store, old, current)[1]
        index = impact.index(self.store, current)
        return impact.local_repair(self.store, old, current, changes, [finding or issue()], index['scenarios'])

    def test_rechecks_shared_anchors_and_demands_current_lines(self):
        scope = self.scope()
        self.assertEqual(scope['scenarios'], ['SC-001', 'SC-002'])
        self.assertEqual(set(scope['required_refs']), {TB+'#L4', TB+'#L5', TB+'#L6', SPEC+'#L1', SPEC+'#L2'})
        source = {**self.new,d.CONTEXT:self.put(dict(mode='incremental',changes=[],impact=scope,history=[]))}
        report = dict(task_id='3.plan.gpt',issues=[],evidence_refs=scope['required_refs'])
        d.validate_context(self.store,source,report,collab_review.blocking)
        for ref in scope['required_refs']:
            with self.subTest(ref=ref), self.assertRaises(a.HarnessError):
                d.validate_context(self.store,source,dict(report,evidence_refs=[x for x in scope['required_refs']
                                                                               if x != ref]),collab_review.blocking)
        for edit in [dict(task_id='3.exit.gpt'),dict(evidence_refs=scope['required_refs']+[d.CONTEXT+'#L1'])]:
            with self.assertRaises(a.HarnessError):
                d.validate_context(self.store,source,dict(report,**edit),collab_review.blocking)

    def test_mapping_can_track_insertions_without_retargeting_other_checks(self):
        new_map = [dict(self.mapping[0],checker_ref=TB+'#L6'), self.mapping[1]]
        self.assertTrue(self.scope(current={**self.new,impact.MAPPING:self.put(dict(scenarios=new_map))}))
        for change in [dict(checker_ref=TB+'#L4'),dict(stimulus_ref=TB+'#L6'),dict(check_id='other')]:
            new_map = [dict(self.mapping[0], **change), self.mapping[1]]
            self.assertIsNone(self.scope(current={**self.new,impact.MAPPING:self.put(dict(scenarios=new_map))}))

    def test_fail_closed_on_unrelated_issues_or_nonlocal_edits(self):
        for update in [dict(suggested_side='design'),dict(category='unexecutable'),
                       dict(scenario_id=None),dict(scenario_id='SC-003'),dict(check_ids=['OTHER']),
                       dict(severity='P0', category='spec_conflict')]:
            with self.subTest(update=update):
                self.assertIsNone(self.scope(finding=dict(issue(),**update)))
        for name in (SPEC, RTL, impact.MATRIX, 'docs/验证方案.md'):
            self.assertIsNone(self.scope(current={**self.new,name:self.store.put('different')}))
        for edit in [FIX.replace("1'b1;", "1'b0;"), FIX.replace('!==', '!='), FIX.replace('y !==','next() !=='),
                     FIX.replace('y !==', 'y++ !=='), FIX.replace('$fatal', '$display'),
                     FIX.replace(CHECK, '    reset_low();\n'), FIX.replace(CHECK, '    #1;\n'),
                     BASE.replace('    assert',CHECK+'    assert'), BASE]:
            with self.subTest(edit=edit):
                self.assertIsNone(self.scope(current={**self.new,TB:self.store.put(edit)}))
        for prefix in ['task automatic common(); begin','always begin','initial begin\n  if (a) begin']:
            self.assertIsNone(self.scope(old={**self.old,TB:self.store.put(BASE.replace('initial begin',prefix))},
                                         current={**self.new,TB:self.store.put(FIX.replace('initial begin',prefix))}))

    def test_context_rejects_wrong_seat_attempt_or_snapshot(self):
        report = dict(task_id='3.plan.gpt', attempt=2, issues=[], evidence_refs=[TB+'#L5'])
        context = dict(mode='full', task_id=report['task_id'], attempt=report['attempt'],
                       sources_hash=a.digest(self.new), history=[])
        sources = {**self.new,d.CONTEXT:self.put(context)}
        d.validate_context(self.store, sources, report, collab_review.blocking)
        for stale, receipt in [(sources,dict(report,task_id='3.plan.gemini')),
                               (sources,dict(report,attempt=3)),({**sources,TB:self.old[TB]},report)]:
            with self.assertRaisesRegex(a.HarnessError, '索引'):
                d.validate_context(self.store, stale, receipt, collab_review.blocking)

    def test_nested_time_argument_is_not_a_display_precision_change(self):
        line = '$display("t=%0t",sample_and_drive(x,$time));'
        changed = line.replace('$time', '$realtime')
        self.assertEqual(d.compare(self.store, {TB:self.store.put(line)}, {TB:self.store.put(changed)})[0], 'full')

    def test_authorized_log_paths_only(self):
        path = 'evidence/raw/3.4-a1/simulate/vcs/simulate.log'
        private = 'private/peer/vcs/simulate.log'
        check = dict(id='CHK-001',evidence=['vcs/simulate.log'])
        reports = [dict(tool='simulate',result=dict(status='PASS',checks=[check]),
                        evidence_prefix=p[:-len('vcs/simulate.log')]) for p in (path,private)]
        observed = [dict(path=p,line=1,requirement='SPEC-001',check='CHK-001') for p in (path,private)]
        inputs = {**self.new, path:self.store.put('HARNESS_WITNESS SPEC-001 CHK-001 1'),
                  'feedback/gate.json':self.put(dict(witnesses=[dict(observations=observed)])),
                  'evidence/regression.json':self.put(dict(reports=reports))}
        index = impact.index(self.store,inputs)
        self.assertNotIn(private,a.canonical(index))
        self.assertEqual(index['runs'][path]['witnesses'],[['SPEC-001','CHK-001',1]])

    def test_dispatch_binds_private_index_on_first_repair_and_exit(self):
        backend = SyntheticBackend()
        contexts = {}
        def agent(block, framework, state, task):
            packet,outbox = backend.agent(block,framework,state,task)
            key = task['id']
            if key == '3.1':
                path = outbox/RTL
                path.write_text(path.read_text().replace('// attempt 2','// attempt 1'))
            if key == '3.2':
                (outbox/TB).write_text(BASE if task['attempt']==1 else FIX)
            if task['role_type'] in ('collab_plan_review','collab_exit_review'):
                inputs = outbox.parent/'input'
                context = a.read_json(inputs/d.CONTEXT)
                contexts[key,task['attempt']] = context
                contract = a.read_json(inputs/'task.json')
                self.assertEqual(a.digest((inputs/d.CONTEXT).read_bytes()),contract['input_files'][d.CONTEXT])
                self.assertEqual(context['task_id'], key)
                self.assertEqual(context['index']['scenarios']['SC-001'][2:], [SPEC+'#L1',TB+'#L4',TB+'#L5'])
                self.assertTrue((inputs/TB).is_file() and (inputs/RTL).is_file())
                file = outbox/task['outputs'][0]
                report = a.read_json(file)
                if key == '3.plan.gpt' and task['attempt']==1:
                    report.update(verdict='FAIL',issues=[issue()])
                if context['mode']=='incremental':
                    report['evidence_refs']=sorted(set(report['evidence_refs']+context['impact']['required_refs']))
                a.write_json(file, report)
            return packet,outbox

        block = self.root/'block'
        ctl = Controller(block,F,agent,backend.eda)
        ctl.initialize('demo',flow='collab')
        (block/'inputs/BlockSPEC.md').write_text('SPEC-001 synthetic.')
        cfg=block/'config/project.yaml'
        a.write_config(cfg,dict(a.read_config(cfg),max_agent_calls=60,max_storage_bytes=200_000_000))
        result=ctl.run(100)
        self.assertEqual(result['status'],'COMPLETE',result['wait'])
        self.assertCountEqual([key for key, _ in contexts], ['3.plan.gpt', '3.plan.gpt', '3.exit.gpt'])
        self.assertEqual(contexts['3.plan.gpt',1]['mode'],'full')
        repair = contexts['3.plan.gpt',2]
        self.assertEqual(repair['mode'],'incremental')
        self.assertIn('private counterexample', a.canonical(repair))
        end = next(c for (k,_),c in contexts.items() if k=='3.exit.gpt')
        self.assertEqual(end['mode'],'full')
        self.assertNotIn('private counterexample', a.canonical(end))
        self.assertTrue(end['index']['runs'])
        self.assertIn('SPEC-001', end['index']['audit'])
        self.assertIn('M001', end['index']['mutations'])
