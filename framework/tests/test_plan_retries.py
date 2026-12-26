"""阶段二对齐回路、旧票失效和技术重试。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_harness as fixtures
from capabilities import artifacts as a
from capabilities.review import plan_history
from engine.nodes import plan_checks as checks, planning as plan


class PlanRetries(unittest.TestCase):
    setUp = fixtures.HarnessTests.setUp
    tearDown = fixtures.HarnessTests.tearDown

    def test_mapping_feedback_reaches_offer_even_without_session(self):
        issue=dict(id='OBS-001',field='meaning',problem='missing_binding',signals=['valid','value'])
        def run(block,framework,state,task):
            packet,outbox=self.backend.agent(block,framework,state,task)
            if task['id']=='2.3.confirm' and task['attempt']==1:
                ack=a.read_json(outbox/plan.ACK)
                ack.update(action='revise_design',issues=[issue])
                a.write_json(outbox/plan.ACK,ack)
            if task['id']=='2.3.offer' and task['attempt']==2:
                sha=a.allowed_sources(state,task)['feedback/alignment-issues.json']
                self.assertEqual(a.Store(block).get(sha).decode(),
                                 a.canonical(dict(recipient='design',alignment_issues=[issue])))
            return packet,outbox
        self.s.agent_backend=run
        result=self.s.run(100,until_stage='2')
        self.assertEqual(result['tasks']['2.6'],'DONE',result['wait'])
        self.assertEqual(self.backend.agent_calls.count('2.3.offer'),2)
        self.assertNotIn('alignment_feedback',self.s.state['tasks']['2.1']['plan_history'])

    def test_mapping_feedback_rejects_unknown_or_unidentified_signals(self):
        self.s.run(5)
        state=self.s.state
        ack=dict(action='revise_design',offer_hash=state['artifacts'][plan.OBS]['sha256'])
        issue=dict(id='OBS-001',field='meaning',problem='missing_binding')
        for bad in [dict(id='OBS-001',field='meaning'),issue,dict(issue,signals=['undisclosed']),
                    dict(issue,signals=['value','value']),dict(issue,signals=['value'],notes='private')]:
            with self.subTest(bad=bad),self.assertRaises(a.HarnessError):
                a.check_contract(plan.ACK,dict(ack,issues=[bad]),fixtures.F,self.block,state)
        a.check_contract(plan.ACK,dict(ack,issues=[dict(issue,signals=['value'])]),fixtures.F,self.block,state)

    def test_relocate_preserves_original_proof_and_issue_id(self):
        self.s.start()
        store=a.Store(self.block)
        old={plan.DP:store.put('开头\n同步复位\n尾行\n')}
        new={plan.DP:store.put('开头\n尾行\n同步复位\n')}
        target=dict(location=dict(path=plan.DP,line=2,column=1))
        item=dict(group='2.4',resolved=False,target=target,history=[dict(target=target)])
        self.s.state['issues']['ISSUE-same']=item
        plan_history._relocate(self.s,'2.1',old,new)
        self.assertEqual(item['target']['location']['line'],3)
        self.assertEqual(item['history'][0]['target']['location']['line'],2)
        plan_history._relocate(self.s,'2.1',new,{plan.DP:store.put('同步复位\n同步复位\n')})
        self.assertIsNone(item['target']['location'])
        self.assertEqual(list(self.s.state['issues']),['ISSUE-same'])

    def test_confirmation_returns_to_verification_before_judgement(self):
        def agent(block,framework,state,task):
            packet,outbox = self.backend.agent(block,framework,state,task)
            if task['id']=='2.3.confirm' and task['attempt']==1:
                ack = a.read_json(outbox/plan.ACK)
                ack.update(action='revise_verification',issues=[dict(id='OBS-001',field='sample')])
                a.write_json(outbox/plan.ACK,ack)
            return packet,outbox
        self.s.agent_backend=agent
        result=self.s.run(100,until_stage='2')
        self.assertEqual(result['tasks']['2.6'],'DONE',result['wait'])
        calls=self.backend.agent_calls
        self.assertEqual(calls.count('2.1'),1)
        self.assertEqual(calls.count('2.2'),2)
        second=calls.index('2.3.confirm')+1
        self.assertEqual(calls[second:second+5],['2.2','2.3.request','2.3.offer','2.3.confirm',checks.JUDGE])

    def test_same_alignment_disagreement_stops_with_field_and_no_votes(self):
        def agent(block,framework,state,task):
            packet,outbox = self.backend.agent(block,framework,state,task)
            if task['id']=='2.3.confirm':
                ack=a.read_json(outbox/plan.ACK)
                ack.update(action='revise_design',issues=[dict(id='OBS-001',field='reset')])
                a.write_json(outbox/plan.ACK,ack)
            return packet,outbox
        self.s.agent_backend=agent
        wait=self.s.run(100)['wait']
        self.assertEqual(wait['category'],'iteration',wait)
        self.assertIn('OBS-001',wait['reason'])
        self.assertIn('reset',wait['reason'])
        self.assertNotIn(checks.JUDGE,self.backend.agent_calls)
        self.assertNotIn('2.4.r1',self.backend.agent_calls)

    def test_legacy_task_set_restarts_without_old_approvals(self):
        self.s.start()
        del self.s.state['tasks'][checks.AUDIT]
        del self.s.state['tasks'][checks.JUDGE]
        self.s.state['baseline']['framework_hash']='0'*64
        self.assertEqual(self.s.run(1,until_stage='2')['wait']['category'],'changed')
        self.s.resume('接受框架改动，重新执行',accept_changes=True)
        for key in (checks.JUDGE,checks.AUDIT):
            self.assertEqual(self.s.state['tasks'][key]['status'],'PENDING')

    def test_retry_preserves_feedback_and_revokes_affected_approval(self):
        def agent(block,framework,state,task):
            if task['id']=='2.1' and task['attempt']==2:
                raise a.HarnessError('合成作者故障')
            packet,outbox=self.backend.agent(block,framework,state,task)
            if task['id']==checks.AUDIT and task['attempt']==1:
                finding=dict(side='design',requirement_id='SPEC-001',symptom='reset_error',
                             path=plan.DP,line=1,detail='复位清零')
                a.write_json(outbox/checks.OUTPUTS[checks.AUDIT],
                             dict(action='revise',scope='design',findings=[finding],reason='复位'))
            if task['id']==checks.JUDGE and task['attempt']>1:
                self.assertIn('feedback/design-last.json',a.allowed_sources(state,task))
                a.write_json(outbox/checks.OUTPUTS[checks.JUDGE],
                             dict(action='review',scope='verification',findings=[],reason='尝试跳过设计复评'))
            return packet,outbox
        self.s.agent_backend=agent
        result=self.s.run(100,until_stage='2')
        self.assertEqual(result['wait']['task_id'],'2.1',result['wait'])
        inputs=list(self.s.state['tasks']['2.1']['sources'])
        self.assertTrue(any(n.startswith('feedback/') for n in inputs))
        self.s.resume('重试作者',retry=True)
        self.assertEqual(self.s.state['tasks']['2.1']['sources'],inputs)
        self.assertEqual(self.s.state['review_cycles'][checks.AUDIT],1)
        result=self.s.run(100,until_stage='2')
        self.assertEqual(result['tasks']['2.6'],'DONE',result['wait'])
        self.assertEqual(self.backend.agent_calls.count('2.4.r1'),2)
