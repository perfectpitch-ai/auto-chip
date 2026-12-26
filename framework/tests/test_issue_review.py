"""真实调度器与合成票。验证评审协议，不代表模型或 RTL 实测。"""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_harness as fixtures
from capabilities import artifacts as a
from capabilities.review import classic as review
from engine.controller import Controller

F = fixtures.F
POLICY = a.read_config(F/'config/workflow.yaml')


def legacy(votes):
    result = []
    for i, (verdict, check, symptom) in enumerate(votes):
        data = dict(verdict=verdict, check_ids=[check], rationale='private reasoning',
                    fact_conflict=False, evidence_refs=['evidence/log'],
                    feedback=dict(fixtures.feedback(), symptom=symptom),
                    scores=dict(traceability=2, evidence=2, reasoning=2))
        result.append(dict(packet=dict(role_id='slot-'+str(i), status='COMPLETE', review=data)))
    return result


def finding(data, cause, symptom='reset_error', column=1):
    return dict(attribution=cause, config='default', check_ids=['CHK-001'],
                location=dict(path=data['evidence_refs'][0], line=1, column=column),
                feedback=dict(fixtures.feedback(), symptom=symptom),
                rationale='private finding rationale')


def answer(question, data, position, cause='none'):
    return dict(issue_id=question['issue_id'], position=position, attribution=cause,
                rationale='verified in current material', evidence_refs=data['evidence_refs'][:1])


class IssueBallotTests(unittest.TestCase):
    def test_only_review_tasks_accept_exact_legacy_or_complete_ballots(self):
        packet = legacy([('design', 'A', 'mismatch')])[0]['packet']
        packet.update(task_id='3.5.r1', attempt=1, basis_hash='a'*64, artifacts=[], notes='')
        old = packet['review']
        check = dict(id='evidence', assessment='checked', evidence_refs=old['evidence_refs'])
        full = dict(old, common_checks=[check], specialty=check, findings=[], issue_votes=[])
        self.assertEqual((len(old), len(full)), (7, 11))
        ordinary = a.submission_schema(F, dict(kind='agent'))
        ballot = a.submission_schema(F, dict(kind='review'))
        a.validate(dict(packet, review=None), ordinary)
        for vote in (old, full):
            a.validate(dict(packet, review=vote), ballot)
            with self.assertRaises(a.HarnessError):
                a.validate(dict(packet, review=vote), ordinary)
        for vote in (None, dict(old, findings=[]), dict(full, unknown=True)):
            with self.assertRaises(a.HarnessError):
                a.validate(dict(packet, review=vote), ballot)

    def test_split_causes_do_not_combine_unrelated_checks(self):
        records = legacy([('design','A','mismatch'), ('design','B','missing_coverage'),
                          ('verification','A','mismatch')])
        result = review.tally(records,'3.5',{'passed':True},0,POLICY)
        self.assertTrue(result['recheck'])
        self.assertEqual(result['action'],'supplement')
        self.assertIsNone(result['verdict'])
        first, second = result['issue_decisions']
        self.assertEqual(first['counts'],{'design':1,'verification':1})
        self.assertEqual(second['counts'],{'design':1})
        self.assertEqual([first['status'],second['status']],['disputed','disputed'])
        self.assertEqual(review.tally(records,'3.5',{'passed':True},1,POLICY)['action'],'human')

    def test_legacy_distinct_proofs_and_disagreement_require_review(self):
        records=legacy([('design','A','mismatch'),('design','A','mismatch'),('ready','A','mismatch')])
        records[1]['packet']['review']['evidence_refs']=['evidence/other.log']
        result=review.tally(records,'3.5',{'passed':True},0,POLICY)
        self.assertTrue(result['recheck'])
        self.assertEqual(len(result['issue_decisions']),2)
        records=legacy([('design','A','mismatch'),('design','A','mismatch'),('verification','A','mismatch')])
        self.assertTrue(review.tally(records,'3.5',{'passed':True},0,POLICY)['recheck'])
        resolved=review.tally(records,'3.5',{'passed':True},1,POLICY)
        self.assertEqual((resolved['action'],resolved['verdict']),('repair','design'))

    def test_low_score_cannot_expand_feedback_or_mask_hard_failure(self):
        records = legacy([('design','A','mismatch'), ('design','A','mismatch'), ('design','B','missing_coverage')])
        records[-1]['packet']['review']['scores']['reasoning']=0
        result=review.tally(records,'3.5',{'passed':False,'failures':['A']},0,POLICY)
        self.assertEqual(result['action'],'repair')
        self.assertEqual(result['invalid_votes'],['slot-2'])
        self.assertEqual([r['target']['check_ids'] for r in result['issue_decisions']],[['A']])
        gate={'passed':False,'failures':['license'],'infra_error':True}
        self.assertEqual(review.tally(records,'3.5',gate,0,POLICY)['action'],'supplement')
        self.assertEqual(review.tally(records,'3.5',gate,1,POLICY)['action'],'human')

    def test_duplicate_problem_or_actual_model_cannot_supply_second_vote(self):
        records = legacy([('design','A','mismatch')]*3)
        for record, model in zip(records,('alpha','ALPHA','beta')):
            record['model_audit']=dict(strict=True,actual_model=model)
        with self.assertRaisesRegex(a.HarnessError,'模型'):
            review.tally(records,'3.5',{'passed':True},0,POLICY)
        records[1]['model_audit']['actual_model']='gamma'
        data=records[0]['packet']['review']
        data['findings']=[finding(data,'design')]*2
        with self.assertRaisesRegex(a.HarnessError,'重复表态'):
            review.tally(records,'3.5',{'passed':True},0,POLICY)


class IssueReviewFlow(unittest.TestCase):
    setUp = fixtures.HarnessTests.setUp
    tearDown = fixtures.HarnessTests.tearDown

    def enhanced(self, inject):
        path = self.block/'config/project.yaml'
        cfg = a.read_config(path)
        cfg['assurance'] = {'issue_review':True}
        a.write_config(path,cfg)

        def agent(block,framework,state,task):
            packet,outbox = self.backend.agent(block,framework,state,task)
            if task['kind']=='review':
                data = packet['review']
                assignment = review.assignment(state,task)
                self.assertEqual(assignment,json.loads(task['purpose'].split('逐问题评审任务 ')[1]))
                def proof(name):
                    return dict(id=name,assessment='checked '+name,evidence_refs=data['evidence_refs'][:1])
                data.update(common_checks=[proof(k) for k in assignment['common']],
                            specialty=proof(assignment['specialty']),findings=[],issue_votes=[])
                inject(task,data,assignment)
            return packet,outbox
        self.s.agent_backend=agent

    def test_single_dissent_anonymous_recheck_across_all_three_groups(self):
        observed = {}
        def inject(task,data,plan):
            group = task['review_group']
            observed.setdefault(group,set()).add(data['specialty']['id'])
            call=self.backend.agent_calls.count(task['id'])
            if call==1 and task['id'].endswith('.r3'):
                cause={'2.4':'revise_design_plan','2.5':'revise_verification_plan','3.5':'design'}[group]
                data.update(verdict=cause,findings=[finding(data,cause)])
            elif call==2:
                self.assertEqual(len(plan['questions']),1)
                q=plan['questions'][0]
                for field in ('rationale','role','verdict','counts','votes','attribution'):
                    self.assertNotIn(field,q)
                self.assertNotIn('private finding rationale',task['purpose'])
                self.assertEqual(q['feedback']['symptom'],'reset_error')
                data['issue_votes']=[answer(q,data,'reject')]
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertEqual(result['status'],'COMPLETE',result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'],'PASS')
        self.assertEqual(self.backend.regressions,1)
        self.assertEqual(len(result['issues']),3)
        for source in ('2.1','2.2','3.1','3.2'):
            self.assertEqual(self.backend.agent_calls.count(source),1)
        for group in ('2.4','2.5','3.5'):
            self.assertEqual(len(observed[group]),3)
            decisions=[d for d in self.s.state['decisions'] if d['stage']==group]
            self.assertEqual([d['action'] for d in decisions],['supplement','advance'])
            self.assertEqual(decisions[0]['snapshot'],decisions[1]['snapshot'])
            self.assertEqual(decisions[1]['issue_decisions'][0]['positions'],{'reject':3})
            task=self.s.state['tasks'][group+'.r1']
            self.assertEqual(task['basis_hash'],a.task_basis(self.s.state,task))
            self.assertEqual(len(review.assignment(self.s.state,task)['questions']),1)
        for issue in result['issues'].values():
            self.assertTrue(issue['resolved'])
            self.assertEqual([h['status'] for h in issue['history']],['disputed','rejected'])

    def test_license_after_repair_keeps_stagnation_and_repair_budget(self):
        self.backend.fail_rounds=1
        retries=[]
        def license_failure(block,framework,state,task):
            if task['id']=='3.4' and task['attempt']>1:
                retries.append(task['attempt'])
                raise a.HarnessError('License checkout failed')
            return self.backend.eda(block,framework,state,task)
        self.s.eda_backend=license_failure
        result=self.s.run(100)
        self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertIn('执行异常',result['wait']['reason'])
        self.assertEqual(retries,[2,3])
        self.assertEqual(self.backend.agent_calls.count('3.1'),2)
        issue=next(iter(result['issues'].values()))
        self.assertEqual([issue['repairs'],issue['stagnant']],[1,0])
        self.assertFalse(issue['resolved'])
        self.assertEqual(issue['history'][-1]['status'],'awaiting_evidence')
        self.assertEqual(self.s.state['tasks']['3.4']['result']['error_kind'],'LICENSE_ERROR')

    def test_changed_material_after_last_vote_rejected(self):
        workflow=self.block/'config/workflow.yaml'
        a.write_config(workflow,dict(a.read_config(workflow),max_parallel_agents=6))
        self.s.run(13)
        entry=self.s.state['artifacts']['docs/详细设计方案.md']
        entry['sha256']=a.Store(self.block).put('changed')
        result=self.s.run(1)
        self.assertEqual(result['wait']['task_id'],'2.4')
        self.assertIn('锁票',result['wait']['reason'])

    def test_strict_review_rejects_out_of_range_location(self):
        def inject(task,data,plan):
            data.update(verdict='revise_design_plan',findings=[finding(data,'revise_design_plan',column=5000)])
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertIn('定位超出',result['wait']['reason'])

    def test_unresolved_legacy_minority_survives_restart_without_rerun(self):
        def inject(block,framework,state,task):
            packet,outbox=self.backend.agent(block,framework,state,task)
            if task['id']=='3.5.r1' and task['attempt']==1:
                packet['review']['verdict']='design'
            return packet,outbox
        self.s.agent_backend=inject
        self.s.run(22)
        self.s=Controller(self.block,F,inject,self.backend.eda)
        result=self.s.run(100)
        self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'],'3.5')
        self.assertEqual(self.backend.regressions,1)
        self.assertEqual(self.backend.agent_calls.count('3.5.r1'),2)
        self.assertFalse(next(iter(result['issues'].values()))['resolved'])

    def test_same_check_two_defects_separate_votes_and_closures(self):
        def inject(task,data,plan):
            if task['review_group']!='3.5':
                return
            if task['attempt']==1:
                data.update(verdict='design',findings=[finding(data,'design',column=k) for k in (1,2)])
            else:
                for q in plan['questions']:
                    if q['location']['column']==1:
                        data['issue_votes'].append(answer(q,data,'reject'))
                    else:
                        data['issue_votes'].append(answer(q,data,'uncertain'))
                        data.update(verdict='inconclusive')
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertEqual(result['status'],'NEEDS_HUMAN',result['wait'])
        self.assertEqual(result['wait']['task_id'],'3.5')
        self.assertEqual(len(result['issues']),2)
        first,second=result['issues'].values()
        self.assertTrue(first['resolved'])
        self.assertFalse(second['resolved'])
        self.assertEqual([first['repairs'],second['repairs']],[1,1])
        self.assertEqual(self.backend.agent_calls.count('3.1'),2)
        self.assertEqual(self.backend.regressions,2)
        fb=next(k for k in self.s.state['artifacts'] if k.endswith('-repair.json'))
        value=a.read_json(self.s.run_dir/fb)
        self.assertEqual(set(value),{'recipient','issues'})
        self.assertEqual(value['recipient'],'design')
        self.assertEqual([entry['issue_id'] for entry in value['issues']],[first['id'],second['id']])
        for entry in value['issues']:
            self.assertEqual(set(entry),{'issue_id','recipient','observations','requirement_ids','symptom'})

    def test_recheck_only_dispute_preserves_locked_majority(self):
        def inject(task,data,plan):
            if task['review_group']!='2.4':
                return
            if task['attempt']==1:
                data.update(verdict='revise_design_plan',findings=[finding(data,'revise_design_plan')])
                if task['id']=='2.4.r2':
                    data['findings'].append(finding(data,'revise_interface','interface_error'))
            else:
                self.assertEqual(len(plan['questions']),1)
                q=plan['questions'][0]
                self.assertEqual(q['feedback']['symptom'],'interface_error' if task['attempt']==2 else 'reset_error')
                data['issue_votes']=[answer(q,data,'reject')]
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertEqual(result['status'],'COMPLETE',result['wait'])
        self.assertEqual(self.backend.agent_calls.count('2.1'),2)
        decisions=[d for d in self.s.state['decisions'] if d['stage']=='2.4']
        self.assertEqual([d['action'] for d in decisions],['supplement','revise','advance'])
        self.assertTrue(decisions[1]['issue_decisions'][0]['carried'])
        self.assertEqual(sum(i['repairs'] for i in result['issues'].values()),1)

    def test_retry_one_anonymous_seat_keeps_locked_scope_and_round_limit(self):
        def inject(task,data,plan):
            if task['review_group']!='3.5':
                return
            calls=self.backend.agent_calls.count(task['id'])
            if calls==1:
                data.update(verdict='design',findings=[finding(data,'design')])
                if task['id']=='3.5.r3':
                    data['findings'].append(finding(data,'verification','missing_coverage'))
                return
            self.assertEqual([q['feedback']['symptom'] for q in plan['questions']],['missing_coverage'])
            if task['id']=='3.5.r2' and calls==2:
                raise a.HarnessError('合成复核席位中断')
            data.update(verdict='inconclusive',issue_votes=[answer(plan['questions'][0],data,'uncertain')])
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertEqual(result['wait']['task_id'],'3.5.r2')
        prior=self.s.state['tasks']['3.5.r1']['submission_hash']
        self.s=Controller(self.block,F,self.s.agent_backend,self.backend.eda)
        self.s.resume('重试中断的复核位',retry=True)
        result=self.s.run(100)
        self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'],'3.5')
        self.assertEqual(self.s.state['tasks']['3.5.r1']['submission_hash'],prior)
        self.assertEqual([self.backend.agent_calls.count('3.5.r'+str(i)) for i in (1,2,3)],[2,3,2])
        self.assertEqual(self.backend.regressions,1)
        decisions=[d for d in self.s.state['decisions'] if d['stage']=='3.5']
        self.assertEqual([d['action'] for d in decisions],['supplement','human'])
        self.assertEqual(sum(bool(r.get('carried')) for r in decisions[-1]['issue_decisions']),1)

    def test_spec_reason_from_mixed_individual_findings(self):
        def inject(task,data,plan):
            if task['review_group']=='2.4':
                issue = dict(finding(data,'input','illegal_order'),rationale='写入与复位同拍时优先级待定')
                data.update(verdict='revise_design_plan',findings=[finding(data,'revise_design_plan'),issue])
        self.enhanced(inject)
        wait = self.s.run(100)['wait']
        self.assertEqual(wait['category'],'spec',wait)
        self.assertEqual(wait['reason'].count('写入与复位同拍时优先级待定'),1)
        self.s.resume('维持原文并逐项核查',route='replan-both')
        t=self.s.state['tasks']['2.1']
        self.assertEqual(len(t['issue_ids']),2)
        packet=a.read_json(self.s.run_dir/t['sources'][-1])
        self.assertEqual(len(packet['issues']),2)
        self.assertNotIn('private finding',str(packet))
        self.assertNotIn('写入与复位同拍',str(packet))
        self.assertFalse(any(x.startswith('feedback/') for x in self.s.state['tasks']['2.2']['sources']))

    def test_author_retry_charges_one_repair_with_identical_feedback(self):
        def inject(task,data,plan):
            if task['review_group']!='2.4':
                return
            if task['attempt']==1:
                data.update(verdict='revise_design_plan',findings=[finding(data,'revise_design_plan')])
            else:
                data.update(issue_votes=[answer(q,data,'reject') for q in plan['questions']])
        self.enhanced(inject)
        run=self.s.agent_backend
        def fail(block,framework,state,task):
            if task['id']=='2.1' and task['attempt']==2:
                raise a.HarnessError('合成作者中断')
            return run(block,framework,state,task)
        self.s.agent_backend=fail
        wait=self.s.run(100)['wait']
        self.assertEqual(wait['task_id'],'2.1',wait)
        before=list(self.s.state['tasks']['2.1']['sources'])
        self.s.resume('重试设计',retry=True)
        self.assertEqual(before,self.s.state['tasks']['2.1']['sources'])
        result=self.s.run(100,until_stage='2')
        self.assertEqual(result['tasks']['2.6'],'DONE',result['wait'])
        self.assertEqual([i['repairs'] for i in result['issues'].values()],[1])

    def test_simultaneous_recheck_failures_keep_majority_in_both_groups(self):
        workflow=self.block/'config/workflow.yaml'
        a.write_config(workflow,dict(a.read_config(workflow),max_parallel_agents=6))
        def inject(task,data,plan):
            if task['attempt']==1:
                cause = 'revise_design_plan' if task['review_group']=='2.4' else 'revise_verification_plan'
                data.update(verdict=cause,findings=[finding(data,cause)])
                if task['id'].endswith('r2'):
                    data['findings'].append(finding(data,cause,'illegal_order'))
            else:
                if task['attempt']==2 and task['id'].endswith('r1'):
                    raise a.HarnessError('合成双组补评失败')
                data.update(issue_votes=[answer(q,data,'reject') for q in plan['questions']])
        self.enhanced(inject)
        for steps in (13,1,1,6):
            result = self.s.run(steps)
        self.assertEqual(set(result['wait']['failed_tasks']),{'2.4.r1','2.5.r1'})
        self.s.resume('重试两席',retry=True)
        for group in ('2.4','2.5'):
            task = self.s.state['tasks'][group]
            self.assertEqual(task['challenge']['attempt'],task['attempt'])
            self.assertEqual(len(task['challenge']['locked']),1)
        result = self.s.run(100,until_stage='2')
        self.assertEqual(result['tasks']['2.6'],'DONE',result['wait'])
        for key in ('2.1','2.2'):
            self.assertEqual(self.backend.agent_calls.count(key),2)

    def test_missing_public_check_identified(self):
        def inject(task,data,plan):
            data['common_checks'].pop(0)
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertEqual(result['wait']['task_id'],'2.4.r1')
        self.assertIn('requirements',result['wait']['reason'])

    def test_finding_cannot_cite_foreign_material_through_summary(self):
        def inject(task,data,plan):
            data['evidence_refs']=['engineering/verification/tb.sv']
            data.update(verdict='revise_design_plan',findings=[finding(data,'revise_design_plan')])
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertIn('未提供或不存在',result['wait']['reason'])

    def test_specialty_cannot_cite_unavailable_material(self):
        def inject(task,data,plan):
            data['specialty']['evidence_refs']=['engineering/verification/tb.sv']
        self.enhanced(inject)
        result=self.s.run(100)
        self.assertEqual(result['wait']['task_id'],'2.4.r1')
        self.assertIn('未授权',result['wait']['reason'])


if __name__=='__main__':
    unittest.main()
