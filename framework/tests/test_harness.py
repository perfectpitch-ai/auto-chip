"""控制框架回归测试：合成后端只验证调度，不代表真实 RTL/EDA 通过。

测试刻意注入过期提交、跨角色引用、覆盖率不足、错误票和重复失败。
生产 CLI 不提供选择这些后端的参数。
"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

F=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(F))
from capabilities.artifacts import INPUTS, Store, clean
from capabilities.artifacts import prepare, allowed_sources
from capabilities.artifacts import HarnessError, configs, read_config, read_json, safe_file, write_config, write_json
from capabilities.review.classic import tally
from capabilities.review import evaluate_progress, stop_reason, issue_ballot
from capabilities.eda.eda_runner import acceptance_gate, source_fingerprint, collect_tool
from capabilities.review.classic import sanitize
from capabilities.agents.agent_runner import container_args
from engine.controller import Controller
from capabilities.scope import IDENT
from capabilities.artifacts import collect
from capabilities.artifacts import validate


def acceptance_spec(sources=None):
    sources=set(sources) if sources is not None else {"requirements","spec","design_constraints","verification_constraints"}
    coverage_ref="REQ-001" if "requirements" in sources else "SPEC-001"
    return {'requirements':[{'id':rid,'source':source,'checks':['CHK-001']} for rid,source in [('REQ-001','requirements'),('SPEC-001','spec'),('DC-001','design_constraints'),('VC-001','verification_constraints')] if source in sources],
            'required_checks':['CHK-001'],
            'coverage_targets':[{'id':'COV-CODE','kind':'code','config':'default','threshold':90,'requirement_id':coverage_ref},
                                {'id':'COV-FUNC','kind':'functional','config':'default','threshold':95,'requirement_id':coverage_ref}],
            'required_selftests':[{'id':kind,'mode':kind,'expected_checker':'CHK-001'} for kind in ('positive','negative','end_to_end')],
            'required_tools':['simulate','coverage']}


def observation(requirement_id='REQ-001'):
    return {'version':'v1','events':[{'id':'OBS-001','requirement_id':requirement_id,'meaning':'事务提交事件，仅用于合成控制测试','clock':'clk','edge':'rising','sample':'post_edge',
                                    'valid_field':'valid','fields':[{'name':'valid','type':'bool','width':1},{'name':'value','type':'uint','width':8}],
                                    'ordering':'spec_defined','reset':'invalid_during_reset','transaction_identity':'value','concurrency':'one event per cycle','cancellation':'no cancellation','retry':'no retry'}]}


def feedback(requirement_id='REQ-001'):
    return {'requirement_ids':[requirement_id],'symptom':'mismatch',
            'observations':[{'event_id':'OBS-001','cycle':2,'fields':[{'name':'valid','value':True},{'name':'value','value':7}]}]}


class SyntheticBackend:
    def __init__(self,fail_rounds=0,coverage=100,false_ready=False,coverage_steps=None):
        self.fail_rounds=fail_rounds;self.coverage=coverage;self.false_ready=false_ready
        self.coverage_steps=coverage_steps;self.regressions=0;self.agent_calls=[]

    @staticmethod
    def _collab_actions(base, task):
        batch = base/'input/feedback/batch.json'
        if not batch.is_file():
            return []
        side = {'3.1':'design', '3.2':'verification'}[task['id']]
        actions = []
        for issue in read_json(batch)['issues']:
            fix = issue['suggested_side'] in (side, 'both')
            actions.append(dict(issue_id=issue['issue_id'], action='fix' if fix else 'no_change',
                                reason='修正本侧首拍时序' if fix else '已核对本侧采样和时序，无需改动'))
        return actions

    @staticmethod
    def _spec_audit(inputs):
        """根据授权矩阵与当前材料生成合成审查，检查点身份跨轮保持不变。"""
        matrix = read_json(inputs/'contracts/acceptance.json')
        points = []
        log = next((inputs/'evidence/raw').glob('3.4-*/simulate/vcs/simulate.log'), None)
        for row in matrix['requirements']:
            source = 'sources/' + INPUTS[row['source']]
            lines = (inputs/source).read_text().splitlines()
            line = next((i for i, text in enumerate(lines, 1) if row['id'] in IDENT.findall(text)), None)
            if line is None:
                continue
            points.append(dict(id='POINT-%03d' % (len(points) + 1), requirement_id=row['id'],
                               behavior=row['id'] + ' 对应的输入和输出行为', check_ids=row['checks'],
                               spec_ref=source + '#L' + str(line),
                               design_ref='docs/设计报告.md#L5' if (inputs/'docs/设计报告.md').exists() else 'docs/详细设计方案.md#L5',
                               rtl_ref='engineering/design/dut.sv#L3',
                               verification_ref='docs/验证报告.md#L5' if (inputs/'docs/验证报告.md').exists() else 'docs/验证方案.md#L5',
                               stimulus_ref='engineering/verification/dut.sv#L4',
                               tb_ref='engineering/verification/dut.sv#L5',
                               evidence_ref=(str(log.relative_to(inputs))+'#L1' if log else 'evidence/regression.json#L1'), verdict='PASS',
                               reason='合成案例已关联当前两侧方案、代码和执行记录。', suggested_side='unknown'))
        return dict(verdict='PASS', points=points)

    def agent(self,block,framework,state,task):
        self.agent_calls.append(task['id'])
        reference='REQ-001' if 'requirements' in state['baseline']['inputs'] else 'SPEC-001'
        base,outbox=prepare(block,framework,state,task)
        packet={'task_id':task['id'],'role_id':task['role'],'attempt':task['attempt'],'basis_hash':task['basis_hash'],
                'status':'COMPLETE','artifacts':[],'notes':'合成调度测试数据，不是真实电路验收','review':None}
        if task['kind']=='review':
            gate=acceptance_gate(block,state)
            verdict='approve' if task['review_group']!='3.5' else ('ready' if gate['passed'] or self.false_ready else 'design')
            refs=[name for name in allowed_sources(state,task) if name.startswith('evidence/') or name in ('docs/详细设计方案.md','docs/验证方案.md')]
            packet['review']={'scores':{'traceability':2,'evidence':2,'reasoning':2},'verdict':verdict,
                              'rationale':'合成评审，仅验证流程控制','evidence_refs':refs,
                              'check_ids':['COV-CODE'] if self.coverage_steps else ['CHK-001'],
                              'fact_conflict':False,'feedback':feedback(reference)}
            return packet,outbox
        collab = state.get('flow') == 'collab'
        actions = self._collab_actions(base, task) if collab and task['id'] in ('3.1','3.2') else []
        for name in task['outputs']:
            if name.endswith('*'):
                name=name[:-1]+'dut.sv'
                if actions and all(item['action']=='no_change' for item in actions):
                    content=(base/'work'/name).read_text()
                elif collab:
                    source = ('module dut(input logic a, output logic y); assign y = a; endmodule\n'
                              if task['id']=='3.1' else
                              'module tb; logic a, y; dut u (.*);\n'
                              "  initial begin a = 1'b1; #1;\n"
                              '    assert (y == a); end\nendmodule\n')
                    content='// synthetic fixture only\n// attempt '+str(task['attempt'])+'\n'+source
                else:
                    content='// synthetic fixture only\n// task '+task['id']+' attempt '+str(task['attempt'])+'\nmodule dut; endmodule\n'
            elif collab and name in ('contracts/design-sync.json','contracts/verification-sync.json'):
                content=json.dumps(dict(ready=True, message='按 SPEC 对齐', actions=actions))
            elif name=='contracts/criteria.json':
                rows = acceptance_spec(state['baseline']['inputs'])['requirements']
                scenarios = [dict(id='SC-%03d'%i, requirement_id=row['id'], mutation=i==1,
                                  source_ref='sources/'+INPUTS[row['source']]+'#L1',
                                  stimulus='a=1 '+row['id'], expected='y=1') for i,row in enumerate(rows,1)]
                for item in scenarios:
                    source = item['source_ref'].split('#')[0]
                    lines = (base/'input'/source).read_text().splitlines()
                    item['source_ref'] = source+'#L'+str(next(i for i,line in enumerate(lines,1)
                                                              if item['requirement_id'] in IDENT.findall(line)))
                content=json.dumps(dict(task_id=task['id'],attempt=task['attempt'],basis_hash=task['basis_hash'],
                                        input_review=dict(sources=[n for n in allowed_sources(state,task)
                                                                   if n.startswith('sources/')],
                                                          conclusion='合成规格引用一致，判定依据明确'),
                                        scenarios=scenarios))
            elif name=='contracts/scenario-map.json':
                scenarios = read_json(base/'input/contracts/criteria.json')['scenarios']
                content=json.dumps(dict(scenarios=[dict(id=r['id'],check_id='CHK-001',
                    stimulus_ref='engineering/verification/dut.sv#L4',
                    checker_ref='engineering/verification/dut.sv#L5') for r in scenarios]))
            elif name=='contracts/mutants.json':
                scenario = read_json(base/'input/contracts/criteria.json')['scenarios'][0]
                rows = [dict(id='M001',scenario_id=scenario['id'],requirement_id=scenario['requirement_id'],
                             check_id='CHK-001',path='engineering/design/dut.sv',line=3,
                             before='y = a',after='y = ~a',fault='输入被反相',probe_id=None)]
                for i,probe in enumerate(read_json(base/'input/feedback/probes.json')['probes'],2):
                    rows.append(dict(rows[0],id='M%03d'%i,probe_id=probe['id'],after="y = 1'b0",fault='恒零'))
                content=json.dumps(dict(task_id=task['id'],attempt=task['attempt'],basis_hash=task['basis_hash'],
                                        mutants=rows))
            elif collab and name=='contracts/debug-batch.json':
                issue=dict(root_cause='复位后首拍输出滞后一拍', check_ids=['CHK-001'],
                           evidence_refs=['evidence/regression.json'], suggested_side='design')
                content=json.dumps(dict(issues=[issue], deferred=[]))
            elif collab and name=='contracts/spec-audit.json':
                content=json.dumps(self._spec_audit(base/'input'))
            elif task['role_type'] in ('collab_plan_review', 'collab_exit_review'):
                matrix=read_json(base/'input/contracts/acceptance.json')
                refs=['docs/详细设计方案.md#L5','docs/验证方案.md#L5',
                      'engineering/design/dut.sv#L3','engineering/verification/dut.sv#L4']
                if state.get('workflow_id') == 'collab-direct':
                    refs[:2] = ['docs/设计报告.md#L5','docs/验证报告.md#L5']
                if task['role_type']=='collab_exit_review':
                    log=next((base/'input/evidence/raw').glob('3.4-*/simulate/vcs/simulate.log'))
                    refs+=['contracts/spec-audit.json#L1',str(log.relative_to(base/'input'))+'#L1']
                content=json.dumps(dict(task_id=task['id'],attempt=task['attempt'],basis_hash=task['basis_hash'],
                                        verdict='PASS',summary='合成核查，仅测试流程',issues=[],evidence_refs=refs,
                                        coverage={r['id']:r['checks'] for r in matrix['requirements']}))
            elif name.startswith('docs/'):
                headings=read_json(F/'templates/sections.json')[Path(name).stem]
                cited = reference if collab else 'REQ-001'
                content='# '+Path(name).stem+'\n\n'+'\n'.join('## '+h+'\n\n合成测试内容，引用 '+cited+'；此文件不用于真实设计。\n' for h in headings)
            elif name.endswith('acceptance.json'):
                content=json.dumps(acceptance_spec(state['baseline']['inputs']))
            elif name.endswith(('observation-request.json','observation.json')):
                value=observation(reference)
                value['features']=[dict(id='F1',requirement_ids=[reference],behavior='按条件提交事务')]
                if name.endswith('observation.json'):
                    value['request_hash']=state['artifacts']['contracts/observation-request.json']['sha256']
                content=json.dumps(value)
            elif name.endswith('confirmation.json'):
                content=json.dumps(dict(offer_hash=state['artifacts']['contracts/observation.json']['sha256'],
                                        action='accept',issues=[]))
            elif name.endswith('plan-judge.json'):
                content=json.dumps(dict(action='review',scope='both',reason='初版或双方受影响，需并行评审',findings=[]))
            elif name.endswith('plan-audit.json'):
                matrix=json.loads(Store(block).get(state['artifacts']['contracts/acceptance.json']['sha256']))
                content=json.dumps(dict(action='approve',scope='none',reason='已核对完整输入与双方终稿无偏离',
                                        findings=[],checked_ids=[r['id'] for r in matrix['requirements']]))
            else:raise AssertionError(name)
            path=outbox/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(content)
            packet['artifacts'].append({'path':name,'name':name,'kind':'document' if name.startswith('docs') else 'engineering' if name.startswith('engineering') else 'contract'})
        return packet,outbox

    def eda(self,block,framework,state,task):
        store=Store(block)
        if task['id']=='3.mutation':
            sha=state['artifacts']['contracts/mutants.json']['sha256']
            results, entries=[], {}
            for m in json.loads(store.get(sha))['mutants']:
                log='evidence/raw/3.mutation-a%d/mutation-%s/vcs/simulate.log'%(task['attempt'],m['id'])
                entries[log]=dict(name=log,sha256=store.put('HARNESS_CHECK CHK-001 FAIL'),task_id=task['id'],attempt=task['attempt'])
                results.append(dict(id=m['id'],status='KILLED',detected_by=['CHK-001'],reason='fixture',evidence_refs=[log]))
            return dict(results=results,mutants_sha256=sha,source_fingerprint=source_fingerprint(state)),entries
        if task['id']=='3.4':self.regressions+=1
        failed=task['id']=='3.4' and self.regressions<=self.fail_rounds
        code=self.coverage_steps[min(self.regressions-1,len(self.coverage_steps)-1)] if self.coverage_steps and task['id']=='3.4' else self.coverage
        result={'status':'FAIL' if failed else 'PASS','reason':'synthetic test only',
                'checks':[{'id':'CHK-001','status':'FAIL' if failed else 'PASS','evidence':['tool.log']}],
                'coverage':[],'selftests':[]}
        if task['id']=='3.3':
            result['selftests']=[{'id':m,'mode':m,'injected':m!='positive','expected_checker':'CHK-001',
                                  'observed_checker':'CHK-001','detected':m!='positive','status':'PASS','evidence':['tool.log']}
                                 for m in ('positive','negative','end_to_end')]
            build=copy.deepcopy(result);build['selftests']=[]
            selftest=copy.deepcopy(result);selftest['checks']=[]
            reports=[{'tool':'build','result':build},{'tool':'verification_selftest','result':selftest}]
        else:
            cov=copy.deepcopy(result);cov['checks']=[]
            cov['coverage']=[{'id':'COV-CODE','kind':'code','config':'default','value':code,'evidence':['coverage.log']},
                             {'id':'COV-FUNC','kind':'functional','config':'default','value':100,'evidence':['coverage.log']}]
            reports=[{'tool':'simulate','result':result},{'tool':'coverage','result':cov}]
        for entry in reports: entry['evidence_prefix']='evidence/fixture/'
        paired_log = task['id']=='3.4' and '2.criteria' in state['tasks']
        if paired_log:
            reports[0]['evidence_prefix']='evidence/raw/3.4-a%d/simulate/'%task['attempt']
            result['checks'][0]['evidence']=['vcs/simulate.log']
        aggregate={'task_id':task['id'],'basis_hash':task['basis_hash'],'source_fingerprint':source_fingerprint(state),
                   'reports':reports,'status':'FAIL' if failed else 'PASS'}
        name='evidence/integration.json' if task['id']=='3.3' else 'evidence/regression.json'
        entries={name:{'name':name,'sha256':store.put(json.dumps(aggregate)),'task_id':task['id'],'attempt':task['attempt']}}
        for proof in ('tool.log','coverage.log'):
            key='evidence/fixture/'+proof
            entries[key]={'name':key,'sha256':store.put('synthetic evidence only'),'task_id':task['id'],'attempt':task['attempt']}
        if paired_log:
            key=reports[0]['evidence_prefix']+'vcs/simulate.log'
            job=dict(tool='simulate', source_fingerprint=source_fingerprint(state),
                     acceptance=json.loads(store.get(state['artifacts']['contracts/acceptance.json']['sha256'])))
            for filename, payload in [('job.json',job), ('result.json',result)]:
                path=reports[0]['evidence_prefix']+filename
                entries[path]=dict(name=path,sha256=store.put(json.dumps(payload)),task_id='3.4',attempt=task['attempt'])
            rows=json.loads(store.get(state['artifacts']['contracts/criteria.json']['sha256']))['scenarios']
            proof='HARNESS_CHECK CHK-001 PASS\n'+''.join('HARNESS_SCENARIO '+r['id']+' CHK-001 1\n' for r in rows)
            entries[key]=dict(name=key,sha256=store.put(proof+'HARNESS_DONE simulate\n'),task_id='3.4',attempt=task['attempt'])
        return aggregate,entries


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.block=Path(self.tmp.name)/'block'
        self.backend=SyntheticBackend()
        self.s=Controller(self.block,F,self.backend.agent,self.backend.eda)
        self.s.initialize('unit-test', flow='classic')
        for name in ('Block需求.md','设计约束.md','验证约束.md'):(self.block/'inputs'/name).touch()
        for p in (self.block/'inputs').glob('*.md'):p.write_text('# '+p.stem+'\nREQ-001 SPEC-001 DC-001 VC-001 合成控制测试，不能用作实际设计。\n')
        cfg=read_config(self.block/'config/project.yaml');cfg.update(max_agent_calls=200,max_storage_bytes=100000000)
        cfg['inputs'].update(requirements='inputs/Block需求.md', design_constraints='inputs/设计约束.md', verification_constraints='inputs/验证约束.md')
        write_config(self.block/'config/project.yaml',cfg)

    def tearDown(self):self.tmp.cleanup()

    def run_all(self):return self.s.run(100)

    def test_generated_reports_follow_templates_and_show_acceptance_rows(self):
        from capabilities.artifacts import human_report
        self.assertEqual(self.run_all()['status'],'COMPLETE')
        templates=read_json(F/'templates/sections.json')
        names=['设计方案评审报告','验证方案评审报告','验证结果评分与归因报告','验证观测接口约定','Block验收报告']
        for name in names:
            body=(self.s.run_dir/('documents/'+name+'.md')).read_text()
            self.assertEqual([line[3:] for line in body.splitlines() if line.startswith('## ')],templates[name])
        body=human_report(self.s.state,'3.5','测试停止原因')
        self.assertEqual([line[3:] for line in body.splitlines() if line.startswith('## ')],templates['人工介入说明'])
        body=(self.s.run_dir/'documents/Block验收报告.md').read_text()
        self.assertIn('REQ-001',body)
        self.assertIn('COV-CODE',body)
        self.assertIn('COV-FUNC',body)
        self.assertIn('验收结论：PASS',body)

    def test_full_flow_creates_reports_and_delivery(self):
        result=self.run_all()
        self.assertEqual(result['status'],'COMPLETE',result)
        self.assertTrue((self.s.run_dir/'documents/Block验收报告.md').is_file())
        self.assertTrue((self.block/'delivery'/self.s.state['run_id']/'replay.json').is_file())
        self.assertEqual(sum(t['kind']=='review' for t in self.s.state['tasks'].values()),9)
        self.assertEqual(len({self.s.state['tasks'][k]['role'] for k in ('2.4.r1','2.5.r1','3.5.r1')}),3)

    def test_repair_keeps_new_rtl_and_same_agent_role(self):
        self.backend.fail_rounds=1
        result=self.run_all();self.assertEqual(result['status'],'COMPLETE',result)
        state=self.s.state
        self.assertEqual(state['tasks']['3.1']['role'],state['tasks']['3.1']['role'])
        raw=Store(self.block).get(state['artifacts']['engineering/design/dut.sv']['sha256'])
        self.assertIn(b'task 3.1 attempt 2',raw)
        self.assertTrue(all(i['resolved'] for i in state['issues'].values()))
        self.assertTrue((self.s.run_dir/'documents/设计修复记录.md').is_file())

    def test_two_stagnant_repairs_wait_for_human(self):
        self.backend.fail_rounds=20
        result=self.run_all();self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertIn('连续 2 轮',result['wait']['reason'])
        issue=next(iter(result['issues'].values()));self.assertEqual(issue['repairs'],2)

    def test_three_progressing_repairs_still_stop(self):
        self.backend.coverage_steps=[10,20,30,40,50]
        result=self.run_all();self.assertEqual(result['status'],'NEEDS_HUMAN',result)
        self.assertIn('累计 3 轮',result['wait']['reason'])
        self.assertEqual(next(iter(result['issues'].values()))['stagnant'],0)

    def test_majority_cannot_override_coverage(self):
        self.backend.coverage=20;self.backend.false_ready=True
        result=self.run_all();self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertIn('硬性验收',result['wait']['reason'])
        self.assertEqual(self.backend.regressions,2)
        self.assertFalse((self.s.run_dir/'documents/Block验收报告.md').exists())

    def test_resume_preserves_completed_tasks(self):
        self.s.run(3);calls=list(self.backend.agent_calls)
        again=Controller(self.block,F,self.backend.agent,self.backend.eda)
        result=again.run(100);self.assertEqual(result['status'],'COMPLETE',result)
        self.assertEqual(self.backend.agent_calls[:3],calls)
        self.assertEqual(self.backend.agent_calls.count('1'),1)

    def test_input_change_requires_explicit_rebaseline(self):
        self.s.run(3)
        with (self.block/'inputs/BlockSPEC.md').open('a') as stream:stream.write('REQ-002 新约束\n')
        result=self.s.run(1);self.assertEqual(result['status'],'NEEDS_HUMAN')
        with self.assertRaises(HarnessError):self.s.resume('原文已修改')
        self.s.resume('原文已修改',accept_changes=True)
        self.assertEqual(self.s.state['epoch'],1)
        self.assertEqual(self.s.state['tasks']['1']['status'],'PENDING')

    def test_human_input_problem_cannot_be_resolved_by_note_only(self):
        self.s.start();self.s.wait(self.s.state['tasks']['1'],'输入缺失','input')
        with self.assertRaises(HarnessError):self.s.resume('在对话里回答了')

    def test_pause_at_task_boundary(self):
        self.s.run(1)
        write_json(self.block/'state/pause-request.json',{'at':'test'})
        result=self.s.run(2);self.assertEqual(result['status'],'PAUSED')
        self.s.resume();self.assertEqual(self.s.run(100)['status'],'COMPLETE')

    def test_implementation_input_is_only_approved_plan(self):
        self.s.run(17)
        for key,forbidden in [('3.1','verification'),('3.2','design')]:
            task=self.s.state['tasks'][key]
            files=allowed_sources(self.s.state,task)
            self.assertEqual(len(files),1)
            self.assertFalse(any(forbidden in x for x in files))

    def test_collector_rejects_stale_and_cross_role_paths(self):
        self.s.start();task=self.s.state['tasks']['1'];task.update(basis_hash='a'*64,role='input-check-e0')
        packet,outbox=self.backend.agent(self.block,F,self.s.state,task)
        packet['basis_hash']='b'*64
        with self.assertRaises(HarnessError):collect(self.block,F,self.s.state,task,packet,outbox)
        packet['basis_hash']='a'*64;packet['artifacts'][0]['path']='../other-role/private.md'
        with self.assertRaises(HarnessError):collect(self.block,F,self.s.state,task,packet,outbox)

    def test_locked_submission_cannot_be_overwritten(self):
        self.s.start();task=self.s.state['tasks']['1'];task.update(basis_hash='a'*64,role='input-check-e0')
        packet,outbox=self.backend.agent(self.block,F,self.s.state,task)
        collect(self.block,F,self.s.state,task,packet,outbox)
        packet['notes']='attempt to replace locked judgment'
        with self.assertRaises(HarnessError):collect(self.block,F,self.s.state,task,packet,outbox)

    def test_symlinks_and_hardlinks_rejected(self):
        source=self.block/'private';source.write_text('private')
        (self.block/'inputs/link').symlink_to(source)
        with self.assertRaises(HarnessError):safe_file(self.block/'inputs','link')
        import os
        os.link(source,self.block/'inputs/hard')
        with self.assertRaises(HarnessError):safe_file(self.block/'inputs','hard')

    def test_feedback_rejects_unknown_fields_and_text(self):
        good=sanitize(feedback(),{'REQ-001'},observation(),'ISSUE-1','design')
        self.assertNotIn('rationale',good)
        bad=feedback();bad['observations'][0]['fields'][0]['name']='secret_ref'
        with self.assertRaises(HarnessError):sanitize(bad,{'REQ-001'},observation(),'ISSUE-1','design')
        bad=feedback();bad['observations'][0]['fields'][1]['value']='reference source'
        with self.assertRaises(HarnessError):sanitize(bad,{'REQ-001'},observation(),'ISSUE-1','design')

    def test_low_score_votes_do_not_count_and_no_weighting(self):
        self.s.run(12)
        records=[copy.deepcopy(self.s.state['tasks'][k]['record']) for k in ('2.4.r1','2.4.r2','2.4.r3')]
        records[0]['packet']['review']['scores']={'traceability':2,'evidence':2,'reasoning':0}
        records[1]['packet']['review']['verdict']='revise_design_plan'
        decision=tally(records,'2.4',{'passed':True},0,configs(self.block)['workflow'])
        self.assertEqual(decision['action'],'supplement')
        self.assertEqual(len(decision['invalid_votes']),1)

    def test_issue_transfer_and_renaming_do_not_reset_counter(self):
        finding = dict(config='default', location=None, check_ids=['CHK-001'],
                       feedback=feedback('REQ-001'), attribution='design', rationale='first')
        key = lambda f: issue_ballot.issue_key('3.5', issue_ballot.target_for(f))
        issues = {key(finding): dict(repairs=2)}
        transferred = dict(finding, attribution='verification', rationale='reworded')
        self.assertEqual(issues[key(transferred)]['repairs'], 2)
        self.assertTrue(stop_reason(dict(issues[key(transferred)], stagnant=2)))

    def test_other_coverage_increase_not_progress(self):
        issue={'check_ids':['A'],'last_measures':{'A':10,'B':10},'awaiting_evaluation':True,'stagnant':0,'repairs':1,'history':[]}
        evaluate_progress(issue,{'measures':{'A':10,'B':100}})
        self.assertEqual(issue['stagnant'],1)

    def test_stale_engineering_invalidates_evidence(self):
        self.run_all()
        self.s.state['artifacts']['engineering/design/dut.sv']['sha256']=Store(self.block).put('changed')
        gate=acceptance_gate(self.block,self.s.state)
        self.assertFalse(gate['passed']);self.assertIn('stale_3.4',gate['failures'])

    def test_wrong_injection_checker_not_accepted(self):
        self.run_all();entry=self.s.state['artifacts']['evidence/integration.json']
        data=json.loads(Store(self.block).get(entry['sha256']))
        data['reports'][1]['result']['selftests'][1]['observed_checker']='UNRELATED-TIMEOUT'
        entry['sha256']=Store(self.block).put(json.dumps(data))
        self.assertFalse(acceptance_gate(self.block,self.s.state)['passed'])

    def test_archive_protects_active_runs_and_evidence(self):
        self.s.run(1)
        with self.assertRaises(HarnessError):clean(self.block,self.s.state,True)
        self.run_all();before=list((self.block/'history/objects').rglob('*'))
        clean(self.block,self.s.state,True)
        self.assertEqual(len(before),len(list((self.block/'history/objects').rglob('*'))))

    def test_container_flags_enforce_mount_and_privilege_boundaries(self):
        cfg={'runtime':'docker','image':'example@sha256:'+'a'*64,'network':'none','memory':'1g','cpus':'1','pids_limit':32}
        with patch('capabilities.agents.agent_runner.shutil.which',return_value='/usr/bin/docker'),patch('capabilities.agents.agent_runner.os.getuid',return_value=1000):
            args=container_args(cfg,'test',[(self.block/'inputs','/input',True)],['python3','-V'])
        self.assertIn('--read-only',args);self.assertIn('ALL',args)
        self.assertTrue(any('dst=/input,readonly' in arg for arg in args))
        self.assertNotIn('--privileged',args);self.assertFalse(any('docker.sock' in arg for arg in args))

    def test_schema_rejects_unknown_fields_and_nan(self):
        with self.assertRaises(HarnessError):validate(float('nan'),{'type':'number'})
        with self.assertRaises(HarnessError):validate({'extra':1},{'type':'object','properties':{},'additionalProperties':False})

    def test_independent_review_inputs_do_not_contain_other_votes(self):
        self.s.run(12)
        task=self.s.state['tasks']['2.4.r3']
        root=self.block/'workspaces'/task['role']/(task['id']+'-a'+str(task['attempt']))/'input'
        names=[str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()]
        self.assertFalse(any('submissions/' in p or '评审报告' in p or 'decisions/' in p for p in names))
        self.assertTrue((root/'docs/详细设计方案.md').is_file())
        self.assertFalse((root/'docs/验证方案.md').exists())

    def test_extra_round_requires_human_reason_and_keeps_counter(self):
        self.backend.fail_rounds=20;self.run_all()
        issue=next(iter(self.s.state['issues'].values()));old=issue['repairs']
        with self.assertRaises(HarnessError):self.s.resume(extra_repairs=1,issue_id=issue['id'])
        self.s.resume('新定位证据，批准追加一轮',route='repair-design',issue_id=issue['id'],extra_repairs=1)
        self.assertEqual(issue['repairs'],old)
        result=self.run_all();self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertEqual(issue['repairs'],old+1)

    def test_factual_minority_conflict_requires_evidence_round(self):
        self.s.run(12)
        records=[copy.deepcopy(self.s.state['tasks'][k]['record']) for k in ('2.4.r1','2.4.r2','2.4.r3')]
        records[2]['packet']['review']['fact_conflict']=True
        decision=tally(records,'2.4',{'passed':True},0,configs(self.block)['workflow'])
        self.assertEqual(decision['action'],'supplement')
        decision=tally(records,'2.4',{'passed':True},1,configs(self.block)['workflow'])
        self.assertEqual(decision['action'],'human')

    def test_completed_snapshot_removes_deleted_source_file(self):
        self.backend.fail_rounds=1
        original=self.backend.agent
        def with_deleted_file(block,framework,state,task):
            packet,outbox=original(block,framework,state,task)
            if task['id']=='3.1' and task.get('mode')!='repair':
                file=outbox/'obsolete.sv';file.write_text('// removed in repair')
                packet['artifacts'].append({'path':'obsolete.sv','name':'engineering/design/obsolete.sv','kind':'engineering'})
            return packet,outbox
        self.s.agent_backend=with_deleted_file
        self.assertEqual(self.run_all()['status'],'COMPLETE')
        self.assertNotIn('engineering/design/obsolete.sv',self.s.state['artifacts'])
        self.assertFalse((self.s.run_dir/'engineering/design/obsolete.sv').exists())

    def test_tool_collector_rejects_missing_proof(self):
        work=self.block/'tool-work';work.mkdir()
        write_json(work/'result.json',{'status':'PASS','reason':'claimed only','checks':[{'id':'CHK-001','status':'PASS','evidence':['missing.log']}],'coverage':[],'selftests':[]})
        for name in ('tool.stdout.log','tool.stderr.log'):(work/name).write_text('')
        with self.assertRaises(HarnessError):collect_tool(work,F,100000)

    def test_retry_refuses_live_external_job(self):
        self.s.run(1)
        from capabilities.agents.agent_runner import require_quiet_jobs
        write_json(self.block/'state/jobs/agent'/(self.s.state['run_id']+'-live.json'),{'name':'old-job','runtime':'docker','state':'CREATING'})
        with patch('capabilities.agents.agent_runner.shutil.which',return_value='/usr/bin/docker'),patch('capabilities.agents.agent_runner.inspect',return_value={'State':{'Status':'running'}}):
            with self.assertRaises(HarnessError):require_quiet_jobs(self.block,self.s.state['run_id'])

    def test_harness_lock_rejects_second_writer(self):
        from capabilities.artifacts import lock
        with lock(self.block):
            with self.assertRaises(HarnessError):
                with lock(self.block):pass

    def test_plan_blocker_stops_before_alignment(self):
        original=self.backend.agent
        def blocked(block,framework,state,task):
            packet,outbox=original(block,framework,state,task)
            if task['id']=='2.1': packet.update(status='BLOCKED',artifacts=[],notes='输入存在缺项')
            if task['kind']=='review' and task['review_group']=='2.4': packet['review']['verdict']='input'
            return packet,outbox
        self.s.agent_backend=blocked
        result=self.run_all()
        self.assertEqual(result['status'],'NEEDS_HUMAN',result)
        self.assertEqual(result['wait']['task_id'],'2.1')
        self.assertNotIn('2.3.request',self.backend.agent_calls)
        self.assertEqual(self.s.state['tasks']['2.1']['attempt'],1)

    def test_invalid_review_submission_waits_on_first_failure(self):
        original=self.backend.agent
        def invalid(block,framework,state,task):
            packet,outbox=original(block,framework,state,task)
            if task['id']=='2.4.r1': packet['basis_hash']='0'*64
            return packet,outbox
        self.s.agent_backend=invalid
        result=self.run_all()
        self.assertEqual(result['status'],'NEEDS_HUMAN',result)
        self.assertEqual(result['wait']['task_id'],'2.4.r1')
        self.assertEqual(self.backend.agent_calls.count('2.4.r1'),1)

    def test_every_normal_task_transition_has_decision_record(self):
        self.run_all()
        stages={d['stage'] for d in self.s.state['decisions']}
        self.assertTrue({'1','2.1','2.2','3.1','3.2','3.3','3.4','3.5','4'}.issubset(stages))

    def test_codex_disables_external_tools_and_explicit_resume(self):
        from capabilities.agents.agent_runner import codex_command
        args=codex_command({'model':'configured-model'},'role-specific-session')
        self.assertIn('web_search="disabled"',args)
        self.assertIn('mcp_servers={}',args)
        for name in ('apps','plugins','remote_plugin','multi_agent','browser_use'):
            index=args.index(name);self.assertEqual(args[index-1],'--disable')
        self.assertIn('role-specific-session',args);self.assertNotIn('--last',args)


    def test_implementation_blocked_goes_to_result_review(self):
        original=self.backend.agent
        def blocked(block,framework,state,task):
            packet,outbox=original(block,framework,state,task)
            if task['id']=='3.1': packet.update(status='BLOCKED',artifacts=[],notes='缺少必要 IP')
            if task['kind']=='review' and task['review_group']=='3.5': packet['review']['verdict']='human'
            return packet,outbox
        self.s.agent_backend=blocked
        result=self.run_all()
        self.assertEqual(result['wait']['task_id'],'3.5',result)
        self.assertEqual(self.s.state['tasks']['3.3']['status'],'SKIPPED')
        self.assertIn('docs/设计实现问题清单.md',self.s.state['artifacts'])
        self.assertIn('docs/设计实现问题清单.md',allowed_sources(self.s.state,self.s.state['tasks']['3.5.r1']))

    def test_eda_exception_handoff_precedes_human_review(self):
        original=self.backend.eda
        def error(block,framework,state,task):
            if task['id']=='3.4': raise HarnessError('许可证不可用')
            return original(block,framework,state,task)
        self.s.eda_backend=error
        original_agent=self.backend.agent
        def judge(block,framework,state,task):
            packet,outbox=original_agent(block,framework,state,task)
            if task['kind']=='review' and task['review_group']=='3.5':packet['review']['verdict']='human'
            return packet,outbox
        self.s.agent_backend=judge
        result=self.run_all()
        self.assertEqual(result['wait']['task_id'],'3.5',result)
        self.assertEqual(self.s.state['tasks']['3.4']['status'],'DONE')
        self.assertEqual(self.s.state['tasks']['3.4']['outcome'],'INFRA_ERROR')
        for name in ('执行结果报告','覆盖率报告'):
            self.assertTrue((self.s.run_dir/'documents'/(name+'.md')).is_file())
        self.assertTrue((self.s.run_dir/'tasks/3.4-a1/tool-result.json').is_file())

    def test_integration_failure_skips_regression_and_generates_only_two_records(self):
        original=self.backend.eda
        def fail(block,framework,state,task):
            result,entries=original(block,framework,state,task)
            if task['id']=='3.3':result['status']='FAIL'
            return result,entries
        self.s.eda_backend=fail
        while self.s.state is None or self.s.state['tasks']['3.3']['status']!='DONE':self.s.run(1)
        self.assertEqual(self.s.state['tasks']['3.4']['status'],'SKIPPED')
        docs=self.s.run_dir/'documents'
        self.assertTrue((docs/'构建与接口检查记录.md').exists())
        self.assertTrue((docs/'验证环境自检记录.md').exists())
        self.assertFalse((docs/'集成与自检问题清单.md').exists())
        self.assertEqual(self.s.ready()[0]['id'],'3.5.r1')

    def test_stage_four_mismatch_reports_fail_and_exits_normally(self):
        while self.s.state is None or self.s.state['tasks']['3.5']['status']!='DONE':self.s.run(1)
        original=(self.s.run_dir/'engineering/design/dut.sv').read_bytes()
        (self.s.run_dir/'engineering/design/dut.sv').write_text('tampered after review')
        result=self.s.run(1)
        self.assertEqual(result['status'],'COMPLETE')
        self.assertIsNone(result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'],'FAIL')
        delivery=self.block/'delivery'/self.s.state['run_id']
        self.assertEqual((delivery/'engineering/design/dut.sv').read_bytes(),original)

    def test_stage_four_missing_object_is_reported_without_loop(self):
        while self.s.state is None or self.s.state['tasks']['3.5']['status']!='DONE':self.s.run(1)
        entry=self.s.state['approved_snapshot']['artifacts']['engineering/design/dut.sv']
        store=Store(self.block);(store.base/entry['sha256'][:2]/entry['sha256']).unlink()
        result=self.s.run(1)
        self.assertEqual(result['status'],'COMPLETE',result)
        self.assertEqual(result['acceptance']['acceptance_status'],'FAIL')

    def test_blocked_repair_is_counted_without_new_code(self):
        self.backend.fail_rounds=100
        original=self.backend.agent
        def blocked(block,framework,state,task):
            packet,outbox=original(block,framework,state,task)
            if task.get('mode')=='repair':packet.update(status='BLOCKED',artifacts=[],notes='修复遇到阻塞')
            return packet,outbox
        self.s.agent_backend=blocked
        result=self.run_all()
        self.assertEqual(result['wait']['task_id'],'3.5',result)
        self.assertEqual(next(iter(result['issues'].values()))['repairs'],2)
        self.assertIn('docs/设计修复记录.md',self.s.state['artifacts'])
        self.assertNotIn('3.6',self.s.state['tasks'])

    def test_fixed_on_final_allowed_attempt_is_accepted(self):
        self.backend.coverage_steps=[20,40,60,100]
        result=self.run_all()
        self.assertEqual(result['status'],'COMPLETE',result)
        self.assertEqual(next(iter(result['issues'].values()))['repairs'],3)

    def test_review_context_cannot_change_between_votes(self):
        while self.s.state is None or self.s.state['tasks']['3.5.r1']['status']!='DONE':self.s.run(1)
        name='engineering/design/dut.sv'
        self.s.state['artifacts'][name]['sha256']=Store(self.block).put('changed during review')
        result=self.s.run(1)
        self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'],'3.5.r2')

    def test_implementation_role_is_same_but_workspace_is_per_attempt(self):
        self.backend.fail_rounds=1
        self.assertEqual(self.run_all()['status'],'COMPLETE')
        task=self.s.state['tasks']['3.1']
        root=self.block/'workspaces'/task['role']
        self.assertTrue((root/'3.1-a1/input').is_dir())
        self.assertTrue((root/'3.1-a2/input').is_dir())
        files=allowed_sources(self.s.state,task)
        self.assertTrue(any(n.startswith('engineering/design/') for n in files))
        self.assertFalse(any(n.startswith('engineering/verification/') or n=='docs/验证方案.md' for n in files))

    def test_target_directory_layout_and_locked_votes(self):
        self.assertEqual(self.run_all()['status'],'COMPLETE')
        self.assertTrue((self.block/'state/state.json').is_file())
        self.assertTrue(list((self.block/'state/checkpoints').glob('*.json')))
        self.assertTrue((self.s.run_dir/'config.snapshot.json').is_file())
        self.assertTrue((self.s.run_dir/'tasks/2.1-a1/submission.json').is_file())
        self.assertTrue((self.s.run_dir/'reviews/3.5-a1/decision.json').is_file())
        self.assertTrue((self.s.run_dir/'interface/observation.json').is_file())
        self.assertFalse((self.block/'.harness').exists())
        self.assertFalse((self.s.run_dir/'outputs').exists())

    def test_config_rejects_unknown_keys_and_schema_reference_drift(self):
        value=read_config(self.block/'config/project.yaml');value['unexpected']=True
        write_config(self.block/'config/project.yaml',value)
        with self.assertRaises(HarnessError):configs(self.block)
        sections=read_json(F/'templates/sections.json')
        self.assertEqual(len(sections),23)
        self.assertIn('验证结果评分与归因报告',sections)
        self.assertTrue(all((F/'templates'/(n+'.md')).is_file() for n in sections))
        self.assertFalse((F/'capabilities/isolation.py').exists())

    def test_interface_partial_output_cannot_launch_review(self):
        original=self.backend.agent
        def blocked(block,framework,state,task):
            if task['id']=='2.3.offer':raise HarnessError('接口事件缺失')
            packet,outbox=original(block,framework,state,task)
            if task['kind']=='review':packet['review']['verdict']='input'
            return packet,outbox
        self.s.agent_backend=blocked
        result=self.run_all()
        self.assertEqual(result['wait']['task_id'],'2.3.offer',result)
        self.assertEqual(self.s.state['tasks']['2.3.offer']['status'],'WAITING')
        self.assertNotIn('2.3.confirm',self.backend.agent_calls)
        self.assertFalse(any(t.startswith(('2.4','2.5')) for t in self.backend.agent_calls))



    def test_eda_runner_keeps_successful_tool_evidence_before_later_failure(self):
        from capabilities.eda import eda_runner
        while self.s.state is None or self.s.state['tasks']['3.2']['status']!='DONE':self.s.run(1)
        task=self.s.state['tasks']['3.3'];self.s.begin(task)
        cfg=self.s.state['baseline']['configs']['tools']
        for name in ('build','verification_selftest'):
            cfg['tools'][name].update(command=['adapter'],timeout_seconds=60,enabled=True)
        def execute(config,record_path,mounts,command,timeout,env=None):
            work=next(Path(src) for src,dst,ro in mounts if dst=='/work')
            if 'verification_selftest' in str(record_path):
                (work/'partial.log').write_text('partial selftest evidence')
                raise HarnessError('许可证中断')
            write_json(work/'result.json',{'status':'PASS','reason':'fixture build','checks':[{'id':'CHK-001','status':'PASS','evidence':['build.log']}],'coverage':[],'selftests':[]})
            for n in ('tool.stdout.log','tool.stderr.log','build.log'):(work/n).write_text('retained evidence')
            return {'exit_code':0}
        with patch.object(eda_runner,'preflight',return_value=[]),patch.object(eda_runner,'execute',side_effect=execute):
            result,entries=eda_runner.run(self.block,F,self.s.state,task)
        self.assertEqual(result['status'],'INFRA_ERROR')
        self.assertEqual(result['reports'][0]['tool'],'build')
        self.assertTrue(any(n.endswith('build.log') for n in entries))
        self.assertTrue(any(n.endswith('partial.log') for n in entries))


if __name__=='__main__':unittest.main(verbosity=2)
