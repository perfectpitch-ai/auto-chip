"""Precision-only reviews, finding updates and independent history."""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities.review import review_delta as d, collab_review
from capabilities import artifacts as a
from contracts import loads

TB = 'engineering/verification/tb.sv'
DOC = 'docs/验证方案.md'
LINE = '  if(log) $display("t=%0t data=%0d",$time,foo());\n'


def finding(severity='P2', sid='SC-001', **fields):
    return dict(requirement_id='REQ', scenario_id=sid, severity=severity,
                category='enhancement' if severity == 'P2' else 'missing_check', suggested_side='verification',
                problem='early release', action='check output', evidence_refs=[TB+'#L1'], **fields)


def result(n, issues, peer=None):
    status = 'FAIL' if any(map(collab_review.blocking, issues)) else 'PASS'
    return dict(stage='plan', round=n, verdict=status, reports={
        'gpt': dict(verdict=status, issues=issues),
        'gemini': dict(verdict='PASS', issues=peer or [])})


class ReviewDelta(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name)
        self.store = a.Store(self.block)
        self.old = {TB: self.store.put(LINE), DOC: self.store.put('header\n')}
        self.new = {TB: self.store.put(LINE.replace('$time', '$realtime')),
                    DOC: self.store.put('header\n时间证据复核 $realtime %0t\n')}

    def test_scope(self):
        for inputs in (self.old, self.new):
            mode, rows = d.compare(self.store, self.old, inputs)
            self.assertEqual(mode, 'incremental')
        self.assertEqual({r['path']: r['time_lines'] for r in rows}, {DOC: [2], TB: [1]})
        for inputs in ({TB:self.old[TB]}, {**self.old, DOC:self.new[DOC]},
                       {**self.new, DOC:self.store.put('改要求')}, {**self.new, 'engineering/design/d.sv':self.old[TB]},
                       {**self.new, TB:self.store.put(LINE.replace('foo', 'bar'))},
                       {**self.old, TB:self.store.put(LINE+'rst_n=1;')},
                       {**self.old, TB:self.store.put(LINE.replace('$time', '$realtime+1'))}):
            self.assertEqual(d.compare(self.store, self.old, inputs)[0], 'full')

    def test_both_changed_lines_required_and_upgrades_explained(self):
        context=dict(mode='incremental',changes=d.compare(self.store,self.old,self.new)[1],
                     history=d.ledger([result(1,[finding()])],'plan','gpt'))
        sources={d.CONTEXT:self.store.put(a.canonical(context))}
        report=dict(issues=[],evidence_refs=[TB+'#L1'])
        def validate():
            d.validate_context(self.store,sources,report,collab_review.blocking)
        with self.assertRaisesRegex(a.HarnessError, '变更行'):
            validate()
        report['evidence_refs'].append(DOC+'#L2')
        report['issues']=[finding('P1')]
        with self.assertRaisesRegex(a.HarnessError, '反例'):
            validate()
        report['issues'][0]['change_reason']='new counterexample'
        validate()

    def test_history_is_seat_private_and_pinned_in_basis(self):
        seats = {key:dict(id=key, kind='agent',sources=[TB, DOC],attempt=2, deps=[],status='PENDING')
                 for key in ('3.plan.gpt','3.plan.gemini')}
        history = [result(1,[finding()],[finding(sid='SC-002')])]
        state = dict(tasks=seats,baseline=dict(hash='base'),epoch=0,collab=dict(reviews=history),
                     artifacts={p:dict(sha256=h) for p,h in self.old.items()})
        ctx = SimpleNamespace(block=self.block,state=state)
        d.remember(ctx,history[0])
        state['artifacts']={p:dict(sha256=h) for p,h in self.new.items()}
        for index, task in enumerate(seats.values(), 1):
            before=a.task_basis(state,task)
            d.attach(ctx,task)
            self.assertNotEqual(before,a.task_basis(state,task))
            data=loads(self.store.get(a.allowed_sources(state,task)[d.CONTEXT]))
            self.assertEqual(data['mode'],'incremental')
            self.assertEqual([f['scenario_id'] for f in data['history']],['SC-00'+str(index)])
        history.append(result(2,[finding('P1')]))
        d.remember(ctx,history[-1])
        seat=seats['3.plan.gemini']
        seat['attempt']+=1
        d.attach(ctx,seat)
        self.assertEqual(loads(self.store.get(a.allowed_sources(state,seat)[d.CONTEXT]))['mode'],'full')

    def test_shared_repair_preserves_distinct_issues_and_lifecycle(self):
        one=finding('P1',mechanism_id='reset')
        two=finding('P1',sid='SC-002',mechanism_id='reset')
        alt=finding(mechanism_id='log')
        self.assertEqual([b['issue_indexes'] for b in d.batches([one,two,alt])],[[0,1],[2]])
        rows=d.ledger([result(1,[finding()]),result(2,[one,two]),result(3,[])],'plan','gpt')
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]['changes'],[[1,'P2'],[2,'P1']])
        self.assertTrue(all(row['status']=='closed' for row in rows))
