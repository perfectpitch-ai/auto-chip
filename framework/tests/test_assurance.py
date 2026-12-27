"""Regression tests for checked scope, RTL evidence and isolated quality experiments."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

F=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(F),str(F/'tests')]
import benchmark
import test_harness
import test_optional_inputs
from capabilities import artifacts as a, scope
from capabilities.verification import quality
from capabilities.review import classic as review
from capabilities.eda import eda_runner
from engine.controller import Controller
from capabilities.eda.seed_extension import schedule

PLAN="## 外部接口与时序\n|名称|方向|位宽|\n|clk|输入|1|\n|data|输出|8|\n"
DUT="module dut #(parameter W=8) (input wire clk, output logic [W-1:0] data); endmodule"
TB='module tb; initial $display("HARNESS_CHECK CHK-001 PASS"); endmodule'


class ScopeTests(unittest.TestCase):
    setUp=test_optional_inputs.OptionalInputTests.setUp
    configure=test_optional_inputs.OptionalInputTests.configure
    tearDown=test_optional_inputs.OptionalInputTests.tearDown

    def enable(self, text='SPEC-001 复位清零。', **flags):
        project=self.block/'config/project.yaml'
        cfg=a.read_config(project)
        cfg['assurance']=dict(requirements=True,**flags)
        a.write_config(project,cfg)
        (self.block/'inputs/BlockSPEC.md').write_text(text)
        data=scope.draft(self.block,a.configs(self.block))
        data.update(approved_by='unit-test',coverage_targets=self.spec()['coverage_targets'])
        a.write_config(self.block/scope.FILE,data)
        return data

    def spec(self):
        return test_harness.acceptance_spec({'spec'})

    def check(self,matrix):
        a.check_contract('contracts/acceptance.json',matrix,F,self.block,self.controller.state)

    def test_legacy_declared_missing_and_lower_threshold(self):
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 代码覆盖率至少90%。\nSPEC-002 保持。\n')
        self.controller.start()
        mat=self.spec()
        with self.assertRaisesRegex(a.HarnessError,'SPEC-002'): self.check(mat)
        mat['requirements'].append(dict(source='spec',id='SPEC-002',checks=['CHK-001']))
        self.check(mat)
        mat['coverage_targets'][0]['threshold']=80
        with self.assertRaisesRegex(a.HarnessError,'门槛'): self.check(mat)

    def test_scope_approval_missing_and_changed(self):
        data=self.enable()
        data['approved_by']=' '
        a.write_config(self.block/scope.FILE,data)
        with self.assertRaises(a.NeedsHuman): self.controller.start()
        self.enable()
        self.controller.start()
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 复位变更')
        with self.assertRaises(a.NeedsHuman):self.controller.check_versions()

    def test_example_thresholds_do_not_override_old_specs(self):
        (self.block/'inputs/BlockSPEC.md').write_text(
            'SPEC-001 复位\n~~~\nSPEC-002 代码覆盖率至少99%\n~~~\n示例：功能覆盖率至少99%\n')
        self.controller.start()
        self.check(self.spec())

    def test_local_requirement_and_interface_confirmation(self):
        data=self.enable()
        data['requirements'].append(dict(source='spec',id='LOCAL-data-stall',kind='required',
                                         lines=[1],checks=[],reason='无编号条款'))
        a.write_config(self.block/scope.FILE,data)
        self.controller.start()
        state=self.controller.state
        scope.check_plan(self.block,state,'docs/验证方案.md','SPEC-001 LOCAL-data-stall')
        with self.assertRaisesRegex(a.HarnessError,'LOCAL-data-stall'):
            scope.check_plan(self.block,state,'docs/验证方案.md','SPEC-001 LOCAL-data-stall-2')
        mat=self.spec()
        mat['requirements'].append(dict(source='spec',id='LOCAL-data-stall',checks=['CHK-001','CHK-002']))
        mat['required_checks'].append('CHK-002')
        self.check(mat)
        state['tasks']['2.2']['output_map']={'contracts/acceptance.json':dict(sha256=a.Store(self.block).put(a.canonical(mat)))}
        mat['requirements'][-1]['checks'].pop()
        with self.assertRaisesRegex(a.HarnessError,'CHK-002'):
            self.check(mat)

    def test_build_and_post_completion_output_cannot_supply_witness(self):
        store=a.Store(self.block)
        record='HARNESS_WITNESS SPEC-001 CHK-001 3\n'
        files={'vcs/build.log':dict(sha256=store.put(record)),
               'vcs/simulate.log':dict(sha256=store.put('HARNESS_DONE simulate\n'+record))}
        result=dict(status='PASS',checks=[dict(id='CHK-001',evidence=list(files))])
        for log in (None,'vcs/simulate.log','vcs/build.log'):
            result['stimulus_log']=log
            _,errors=quality.witnesses(store,files,self.spec(),dict(reports=[dict(tool='simulate',result=result)]))
            self.assertEqual(errors,['no_witness:SPEC-001:CHK-001'])

    def test_exclusion_requires_reason_and_unknown_candidates_block(self):
        data=self.enable("SPEC-001 复位。\nSPEC-002 示例。\n")
        data['requirements'][1].update(kind='example')
        a.write_config(self.block/scope.FILE,data)
        with self.assertRaises(a.HarnessError):self.controller.start()
        data['requirements'][1]['reason']='示例，无独立行为'
        a.write_config(self.block/scope.FILE,data)
        self.controller.start()
        self.check(self.spec())
        data['requirements'].pop()
        a.write_config(self.block/scope.FILE,data)
        with self.assertRaises(a.NeedsHuman):a.snapshot(self.block,a.configs(self.block))

    def test_missing_row_changed_limit_or_removed_check(self):
        data=self.enable("SPEC-001 清零\nSPEC-002 保持")
        data['requirements'][1]['checks']=['CHK-002']
        a.write_config(self.block/scope.FILE,data)
        self.controller.start()
        mat=self.spec()
        with self.assertRaisesRegex(a.HarnessError,'SPEC-002'): self.check(mat)
        mat['requirements'].append(dict(source='spec',id='SPEC-002',checks=['CHK-001']))
        with self.assertRaisesRegex(a.HarnessError,'CHK-002'): self.check(mat)
        mat['requirements'][1]['checks']=['CHK-002']
        mat['required_checks'].append('CHK-002')
        self.check(mat)
        mat['coverage_targets'][0]['threshold']=80
        with self.assertRaisesRegex(a.HarnessError,'门槛'): self.check(mat)
        with self.assertRaisesRegex(a.HarnessError,'SPEC-002'):
            scope.check_plan(self.block,self.controller.state,'docs/详细设计方案.md','SPEC-001')

    def test_design_never_reads_verification_scope(self):
        self.enable()
        self.configure({'spec','verification_constraints'})
        data=scope.draft(self.block,a.configs(self.block))
        data.update(approved_by='unit-test',coverage_targets=self.spec()['coverage_targets'])
        a.write_config(self.block/scope.FILE,data)
        self.controller.start()
        state=self.controller.state
        for name in ('2.1','2.3.offer','2.4.r2'):
            raw=a.Store(self.block).get(scope.view(state['baseline'],state['tasks'][name])['scope/design.json'])
            for key in (b'VC-001',b'verification_constraints',b'coverage_targets',b'checks'):
                self.assertNotIn(key,raw)
        for name in ('3.1','3.2'):
            self.assertEqual(scope.view(state['baseline'],state['tasks'][name]),{})

    def test_project_rtl_tool_cannot_be_omitted_or_empty(self):
        self.enable(rtl_checks=['check_rdc'])
        self.controller.start()
        mat=self.spec()
        with self.assertRaisesRegex(a.HarnessError,'check_rdc'):self.check(mat)
        mat['required_tools'].append('check_rdc')
        self.check(mat)
        gate={'failures':[]}
        quality.extend_gate(self.block,self.controller.state,mat,{},dict(reports=[
            dict(tool='check_rdc',result={'status':'PASS','checks':[]})]),gate)
        self.assertIn('rtl_evidence:check_rdc',gate['failures'])

    def test_name_collision(self):
        self.controller.start()
        mat=self.spec()
        mat['coverage_targets'][0]['id']='CHK-001'
        with self.assertRaisesRegex(a.HarnessError,'重名'):self.check(mat)

    def test_assured_requires_three_models_before_first_task(self):
        c=Controller(self.block.parent/'assured',F)
        c.initialize('assured',assured=True)
        with self.assertRaisesRegex(a.NeedsHuman,'reviewer_models'):c.start()

    def test_complete_scope_review_and_frozen_recheck(self):
        self.enable(issue_review=True,implementation=True)
        def role(block,framework,state,task):
            packet,box=self.backend.agent(block,framework,state,task)
            if task['kind']=='review':
                vote=packet['review']
                plan=review.assignment(state,task)
                def proof(k):
                    return dict(id=k,assessment='checked',evidence_refs=vote['evidence_refs'][:1])
                vote.update(common_checks=[proof(k) for k in plan['common']],specialty=proof(plan['specialty']),
                            findings=[],issue_votes=[])
            for item in packet['artifacts']:
                path=box/item['path']
                if item['name'].endswith('方案.md'):
                    text=path.read_text()
                    if '详细设计' in path.name:
                        text=text.replace('## 外部接口与时序',PLAN)
                    path.write_text(text+'\nSPEC-001 CHK-001\n')
                if item['name'].startswith('engineering/'):
                    path.write_text(DUT if task['id']=='3.1' else TB)
            return packet,box
        def tools(block,framework,state,task):
            result,entries=self.backend.eda(block,framework,state,task)
            if task['id']=='3.3':
                return eda_runner.save_result(block,state,task,result,entries)
            entries['evidence/fixture/tool.log']['sha256']=a.Store(block).put('HARNESS_WITNESS SPEC-001 CHK-001 12\n')
            return result,entries
        ctl=Controller(self.block,F,role,tools)
        outcome=ctl.run(100)
        self.assertEqual(outcome['status'],'COMPLETE',outcome.get('wait'))
        self.assertEqual(outcome['acceptance']['acceptance_status'],'PASS')
        delivery=self.block/'delivery'/outcome['run_id']
        self.assertEqual(a.read_json(delivery/'witnesses.json')[0]['observations'][0]['count'],12)
        self.assertEqual(a.read_json(delivery/quality.PROOF)['actual_ports'],2)
        self.assertTrue((delivery/'interface/approved-scope.json').exists())
        ctl.state['artifacts']['evidence/fixture/tool.log']['sha256']=a.Store(self.block).put('HARNESS_CHECK CHK-001 PASS\n')
        self.assertIn('no_witness:SPEC-001:CHK-001',eda_runner.acceptance_gate(self.block,ctl.state)['failures'])

    def test_add_seeds_only_at_verified_milestone(self):
        c=self.controller
        c.start()
        with self.assertRaises(a.HarnessError):schedule(c,'default',[7])
        c.run(20)
        state=c.state
        self.assertEqual(state['tasks']['3.4']['status'],'DONE')
        with self.assertRaises(a.HarnessError):schedule(c,'default',[7])
        matrix=self.spec()
        matrix['regression_matrix']=[dict(config='default',seeds=[1])]
        c.artifact('contracts/acceptance.json',a.canonical(matrix))
        # Stub only the acceptance gate. A separate VCS adapter test re-opens the old and new evidence.
        with patch.object(eda_runner,'acceptance_gate',return_value={'passed':True}):
            with self.assertRaises(a.HarnessError):schedule(c,'default',[1])
            with self.assertRaises(a.HarnessError):schedule(c,'new',[2])
            result=schedule(c,'default',[2])
        self.assertEqual(result['additional_seeds'],{'default':[2]})
        self.assertEqual(c.ready()[0]['id'],'3.4')
        for task in ('2.4','2.5','3.1','3.2','3.3'):
            self.assertEqual(state['tasks'][task]['status'],'DONE')
        c.invalidate(['3.3'])
        self.assertNotIn('seed_extension',state)

    def test_new_baseline_does_not_restore_old_repair_instructions(self):
        c=self.controller
        c.start()
        c.artifact('feedback/old.json','old')
        task=c.state['tasks']['3.1']
        task.update(mode='repair',issue_id='old')
        task['sources'].append('feedback/old.json')
        c.state['review_cycles']['3.5']=1
        c.state['additional_seeds']={'default':[9]}
        with (self.block/'inputs/BlockSPEC.md').open('a') as f:
            f.write('\nSPEC-002 hold\n')
        c.resume('changed input',accept_changes=True)
        fresh=c.state['tasks']['3.1']
        self.assertEqual(fresh['sources'],['docs/详细设计方案.md'])
        self.assertNotIn('issue_id',fresh)
        self.assertNotIn('feedback/old.json',c.state['artifacts'])
        self.assertEqual(c.state['review_cycles'],{})
        self.assertEqual(c.state['additional_seeds'],{'default':[9]})


class StaticAndBenchmarkTests(unittest.TestCase):
    def test_collab_single_assessment_never_infers_sampling_for_cross_pairs(self):
        with tempfile.TemporaryDirectory() as folder:
            block = Path(folder).resolve() / 'block'
            backend = test_harness.SyntheticBackend()
            ctl = test_harness.Controller(block,F,backend.agent,backend.eda)
            ctl.initialize('test', flow='collab')
            (block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成场景。')
            cfg = block/'config/project.yaml'
            a.write_config(cfg, dict(a.read_config(cfg), max_agent_calls=100, max_storage_bytes=100_000_000))
            self.assertEqual(ctl.run(100)['acceptance']['acceptance_status'], 'PASS')
            snap = benchmark.frozen(block)
            self.assertIsNone(snap['semantics'])
            self.assertIn('engineering/design/dut.sv', benchmark.pair(snap, snap))
            with self.assertRaisesRegex(a.HarnessError, '采样协议'):
                benchmark.pair(snap, dict(snap, run='other'))
            pointer = block/'state/base/current.json'
            a.write_json(pointer, dict(run_id='stale', epoch=0))
            with self.assertRaisesRegex(a.HarnessError, 'Base'):
                benchmark.frozen(block)

    def test_assessment_uses_current_vcs_marker_protocol(self):
        compile(benchmark._WORKER, 'worker', 'exec')
        profile = dict(config='default', seed=7)
        log = ('HARNESS_RUN default 7\nHARNESS_STIMULUS 2\nHARNESS_SCENARIO SC-001 A 1\n'
               'HARNESS_WITNESS SPEC-001 A 1\nHARNESS_CHECK A FAIL\nHARNESS_DONE simulate\n')
        self.assertEqual(benchmark.classify(log, ['A'], 'A', profile)[0], 'DETECTED')
        self.assertIn('stimulus_sha256', profile)
        for bad in (log.replace('default 7', 'default 8'), log.replace('SC-001 A', 'SC-001 B'),
                    log.replace('HARNESS_CHECK', 'HARNESS_SCENARIO SC-001 A 2\nHARNESS_CHECK'),
                    log+'UVM_ERROR: bad\n', log+'HARNESS_UNKNOWN after\n'):
            self.assertEqual(benchmark.classify(bad, ['A'], 'A', profile)[0], 'INCONCLUSIVE')

    def test_design_set_used_for_static_check_and_child_mutation(self):
        spec=test_harness.acceptance_spec({'spec'})
        files={'contracts/acceptance.json':json.dumps(spec).encode(),
               'docs/详细设计方案.md':PLAN.encode(), 'docs/验证方案.md':b'CHK-001',
               'engineering/design/dut.sv':DUT.encode(),
               'engineering/design/accum.sv':b'module accum; wire active = 1\'b0; endmodule',
               'engineering/verification/tb.sv':TB.encode(),
               'engineering/verification/vcs.json':json.dumps(dict(
                   top='tb',dut_modules=['dut'],sources=['design/*.sv','verification/tb.sv'])).encode()}
        snap=dict(run='first',inputs={},images={},digest='sha',tools={},semantics='events',scope=None,files=files)
        case=dict(id='child',file='accum.sv',checker='CHK-001',requirement_id='SPEC-001',
                  before="1'b0",after="1'b1")
        def execute(cfg, record, mounts, command, timeout):
            job, work = mounts[0][0], mounts[1][0]
            self.assertIn('/job/src_0000.sv', command)
            changed = "1'b1" in (job/'src_0000.sv').read_text()
            status = 'FAIL' if changed else 'PASS'
            (work/'simulate.log').write_text('HARNESS_CHECK CHK-001 '+status+'\nHARNESS_DONE simulate\n')
            return {'exit_code':0}
        with tempfile.TemporaryDirectory() as directory, patch.object(eda_runner,'preflight',return_value=[]), \
                patch.object(eda_runner,'execute',side_effect=execute):
            root=Path(directory).resolve()
            store=a.Store(root)
            state={'artifacts':{name:dict(sha256=store.put(raw)) for name,raw in files.items()}}
            report=quality.static_report(root,state,spec)
            self.assertEqual((report['top'],report['actual_ports'],report['failures']),('dut',2,[]))
            result=benchmark.run([snap],[case],root)
            self.assertEqual(result['detected'],1)

    def test_equivalent_and_duplicate_mutants_cannot_inflate_score(self):
        spec=test_harness.acceptance_spec({'spec'})
        files={'contracts/acceptance.json':json.dumps(spec).encode(),
               'engineering/design/dut.sv':DUT.encode(),
               'engineering/verification/vcs.json':b'{"sources":["design/dut.sv"]}'}
        snap=dict(run='first',inputs={},images={},digest='sha',tools={},semantics='events',scope=None,files=files)
        case=dict(id='equal',file='dut.sv',checker='CHK-001',requirement_id='SPEC-001',
                  before='W=8',after='W=08',equivalent_reason='same decimal value')
        with tempfile.TemporaryDirectory() as root, patch.object(benchmark,'trial',return_value={'status':'PASS'}) as trial, \
                patch.object(eda_runner,'preflight',return_value=[]):
            report=benchmark.run([snap],[case],Path(root))
            self.assertEqual(report['mutations'][0]['design'],report['mutations'][0]['verification'])
            self.assertEqual((report['equivalent'],report['evaluable'],trial.call_count),(1,0,1))
            with self.assertRaisesRegex(a.HarnessError,'同一个变异'):
                benchmark.run([snap],[case,dict(case,id='another')],Path(root))

    def test_static_interface_and_checker_ids(self):
        mat={'required_checks':['CHK-001']}
        self.assertFalse(quality.compare(PLAN,DUT,TB,'dut',mat)['failures'])
        result=quality.compare(PLAN,DUT.replace('W=8','W=9'),'// '+TB,'dut',mat)
        self.assertEqual(result['failures'],['port:data','checker:CHK-001'])

    def test_mutants_use_exact_isolated_replacements(self):
        files={'engineering/design/dut.sv':DUT.encode()}
        change=dict(file='dut.sv',checker='CHK-001',requirement_id='SPEC-001',before='W=8',after='W=9')
        updated=benchmark.mutate(files,test_harness.acceptance_spec({'spec'}),change)
        self.assertNotEqual(updated,files)
        self.assertEqual(files['engineering/design/dut.sv'],DUT.encode())
        with self.assertRaises(a.HarnessError):
            benchmark.mutate(files,test_harness.acceptance_spec({'spec'}),dict(change,before='nonexistent'))
        log='HARNESS_CHECK A FAIL\nHARNESS_CHECK B PASS\nHARNESS_DONE simulate\n'
        self.assertEqual(benchmark.classify(log,['A','B'],'A')[0],'DETECTED')
        self.assertEqual(benchmark.classify(log,['A','B'],'B')[0],'WRONG_CHECKER')
        self.assertEqual(benchmark.classify(log+'Fatal: timeout\n',['A','B'],'A')[0],'INCONCLUSIVE')
        self.assertEqual(benchmark.classify('', ['A'],'A')[0],'INCONCLUSIVE')

    def test_nine_way_pairing_requires_independent_runs(self):
        base=dict(inputs={'spec':'abc'},images={},tools={},semantics='events',scope=None)
        snapshots=[dict(base,run=str(i),digest='sha'+str(i),files={'engineering/design/dut.sv':str(i).encode(),
                        'engineering/verification/tb.sv':str(i).encode()}) for i in range(3)]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            with self.assertRaises(a.HarnessError):benchmark.run([snapshots[0]]*3,[],path)
            with self.assertRaises(a.HarnessError):benchmark.pair(snapshots[0],dict(snapshots[1],inputs={}))
            with self.assertRaises(a.HarnessError):benchmark.pair(snapshots[0],dict(snapshots[1],semantics='pre_edge'))
            def trial(folder,d,v):
                actual=benchmark.pair(d,v)
                self.assertEqual(actual['engineering/design/dut.sv'].decode(),d['run'])
                self.assertEqual(actual['engineering/verification/tb.sv'].decode(),v['run'])
                return dict(status='PASS',pair=d['run']+v['run'])
            with patch.object(benchmark,'trial',side_effect=trial),patch.object(eda_runner,'preflight',return_value=[]):
                result=benchmark.run(snapshots,[],path)
            self.assertEqual(len({v['pair'] for v in result['pairs']}),9)
