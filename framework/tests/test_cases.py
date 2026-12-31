"""Offline control-flow checks. No model, RTL, license or EDA executable."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import harness
from capabilities import artifacts as a
from engine import cases, strategies

BATCHES = {
    'parallel': [['protocol', 'boundary', 'cost'], ['submit'], ['evaluate']],
    'test-first': [['oracle'], ['red'], ['submit'], ['green'], ['evaluate']],
    'critic': [['submit'], ['critique'], ['evaluate']],
    'ablation': [['control'], ['change'], ['audit'], ['sa', 'sb'], ['evaluate']],
}


class Trials(unittest.TestCase):
    def setup_case(self, flow, **targets):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.flow = flow
        self.targets = dict(required=4, **targets)
        sources = {name: name + '.txt' for name in cases.recipe(flow)['inputs']}
        for key, path in sources.items():
            (self.root / path).write_text('synthetic: ' + key)
        a.write_config(self.root/'case.yaml', dict(inputs=sources, targets=self.targets))
        self.batches = []

    def advance(self, **kwargs):
        return cases.advance(self.flow, self.root, **kwargs)

    def make_receipt(self, task, edit=None):
        step = task['step']
        evidence = 'evidence/r%d/%s.log' % (task['attempt'], step)
        data = (self.flow + ' - ' + step + str(task['attempt'])).encode()
        ref = a.digest(data)
        a.atomic_write(self.root/evidence, data)
        values = dict(uint=0, percent=97, bool=True, sha256=a.digest('frozen'))
        facts = dict(task['bindings'])
        for key, rule in task['expect'].items():
            if key not in facts:
                facts[key] = values.get(rule, rule)
        if 'artifact' in facts:
            facts['artifact'] = ref
        if step == 'evaluate':
            facts.update(passed=self.targets['required'])
        if edit:
            edit(task, facts)
        return dict(basis_hash=task['basis_hash'], evidence={evidence: ref},
                    facts=facts, usage=dict(tokens=7, seconds=.5))

    def answer(self, task, edit=None):
        a.write_json(self.root/task['receipt'], self.make_receipt(task, edit))

    def finish(self, edit=None):
        for _ in range(30):
            result = self.advance()
            pending = result['ready']
            if not pending:
                return result
            self.batches.append([r['step'] for r in pending])
            for task in pending:
                if task['step'] == 'evaluate':
                    self.assertEqual(set(task['handoffs']), {'brief', 'holdout', 'submit'})
                    self.assertIsNone(task['feedback'])
                    self.assertEqual(a.digest_file(self.root/task['handoffs']['submit']),
                                     task['bindings']['candidate'])
                else:
                    self.assertNotIn('holdout', task['inputs'])
                self.answer(task, edit)
        self.fail('did not terminate')

    def test_only_registered_workflows_are_offered(self):
        inventory = harness.workflows()
        self.assertEqual(inventory['run'], ('classic', 'collab', 'collab-direct', 'hierarchical', 'infinity'))
        self.assertEqual([row['flow'] for row in inventory['cases']], sorted(BATCHES))
        self.assertTrue(all(row['mode'] == 'trial' and not row['problems'] for row in inventory['cases']))
        for name in inventory['run']:
            self.assertEqual(harness.workflows(name)['mode'], 'run')
            with self.assertRaises(a.HarnessError):
                cases.recipe(name)
        for name in BATCHES:
            self.assertEqual(harness.workflows(name)['mode'], 'trial')
        for name in ('dual', 'debug', 'verification', 'dc-ppa', 'backend-timing',
                     'power', 'solo', 'best-of-n', 'auction'):
            with self.subTest(name=name), self.assertRaises(a.HarnessError):
                harness.workflows(name)

    def test_four_graphs_reach_independent_exit_and_replay_idempotently(self):
        for flow, batches in BATCHES.items():
            with self.subTest(flow=flow):
                self.setup_case(flow)
                result = self.finish()
                self.assertEqual(self.batches, batches)
                self.assertFalse(result['signoff'])
                self.assertEqual(result['status'], 'REVIEWED', result['trace'][-1])
                self.assertEqual(result['trace'][-1]['step'], 'evaluate')
                self.assertEqual(result, self.advance())

    def test_parallel_workers_join_only_after_all_three_results(self):
        self.setup_case('parallel')
        barrier = threading.Barrier(3, timeout=5)
        def executor(task):
            if task['step'] in BATCHES['parallel'][0]:
                self.assertEqual(set(task['inputs']), {'brief'})
                barrier.wait()
            elif task['step'] == 'submit':
                self.assertEqual(set(task['inputs']), {'brief', 'protocol', 'boundary', 'cost'})
            return self.make_receipt(task)
        result = cases.drive(self.flow, self.root, executor, workers=3)
        self.assertEqual(result['status'], 'REVIEWED')
        self.assertEqual(cases.drive(self.flow, self.root, self.fail), result)

    def test_critic_requires_review_before_holdout(self):
        self.setup_case('critic')
        decision = self.finish(lambda t, f: f.update(accepted=t['attempt'] == 2)
                               if t['step'] == 'critique' else None)
        self.assertEqual(decision['status'], 'REVIEWED')
        self.assertEqual(self.batches, [['submit'], ['critique'], ['submit'], ['critique'], ['evaluate']])
        self.setup_case('critic')
        rejected = self.finish(lambda t, f: f.update(accepted=False) if t['step']=='critique' else None)
        self.assertEqual((rejected['status'], rejected['blocked']), ('NEEDS_HUMAN', 'critique'))
        self.assertNotIn(['evaluate'], self.batches)

    def test_test_first_red_and_green_repair_only_their_own_author(self):
        for fail, retry in [('red', 'oracle'), ('green', 'submit')]:
            with self.subTest(fail=fail):
                self.setup_case('test-first')
                def edit(task, facts):
                    if task['step'] == fail and task['attempt'] == 1:
                        facts['accepted'] = False
                    if task['step'] == retry and task['attempt'] == 2:
                        self.assertEqual(task['feedback']['failed'], fail)
                    if task['step'] == 'submit':
                        self.assertEqual(set(task['inputs']), {'brief', 'red'})
                report = self.finish(edit)
                self.assertEqual(report['status'], 'REVIEWED')
                self.assertEqual(self.batches.count([retry]), 2)
                self.assertEqual(self.batches.count(['oracle']), 2 if fail == 'red' else 1)
                self.assertEqual(self.batches.count(['submit']), 2 if fail == 'green' else 1)

    def test_test_first_shares_a_single_repair_budget(self):
        self.setup_case('test-first')
        def edit(task, facts):
            if (task['step'], task['attempt']) in (('red', 1), ('green', 2)):
                facts['accepted'] = False
        report = self.finish(edit)
        self.assertEqual((report['status'], report['blocked']), ('NEEDS_HUMAN', 'green'))
        self.assertNotIn(['evaluate'], self.batches)

    def test_holdout_blocks_missing_checks_and_regressions(self):
        for edit, reason in [(dict(passed=3), 'holdout_misses'), (dict(regressions=1), 'regressions'),
                             (dict(independent=False), 'independent')]:
            self.setup_case('parallel')
            result = self.finish(lambda t, f: f.update(edit) if t['step']=='evaluate' else None)
            self.assertEqual((result['status'], result['reasons']), ('NEEDS_HUMAN', [reason]))
        self.setup_case('parallel')
        with self.assertRaisesRegex(a.HarnessError, '超过保留集'):
            self.finish(lambda t, f: f.update(passed=5) if t['step']=='evaluate' else None)

    def test_rejects_stale_callback_before_persisting(self):
        self.setup_case('critic')
        with self.assertRaisesRegex(a.HarnessError, '过期'):
            cases.drive(self.flow, self.root, lambda task: dict(self.make_receipt(task), basis_hash='x'))
        self.assertFalse((self.root/'receipts/r1/submit.json').exists())

    def test_case_plugins_are_optional_pinned_guidance(self):
        from plugins import catalog
        self.setup_case('critic')
        baseline = self.advance()
        path = self.root/'case.yaml'
        cfg = a.read_config(path)
        for invalid in (['dc', 'dc'], ['not-installed'], 'dc', '../bad'):
            a.write_config(path, dict(cfg, plugins=invalid))
            with self.subTest(plugins=invalid), self.assertRaises(a.HarnessError):
                self.advance()
        for name in set(catalog.names(ROOT)).intersection({'dc', 'power', 'sta'}):
            a.write_config(path, dict(cfg, plugins=[name]))
            trial = self.advance()
            self.assertEqual(trial['plugins'], {name: catalog.load(name, ROOT).digest})
            self.assertNotEqual(trial['cohort'], baseline['cohort'])
            if name == 'dc':
                self.assertIn('dc_shell', trial['ready'][0]['guidance'])
            with self.assertRaises(a.HarnessError):
                strategies.compare([baseline, trial])
            self.answer(trial['ready'][0])
            a.write_config(path, cfg)
            with self.assertRaisesRegex(a.HarnessError, '过期'):
                self.advance()
            (self.root/'receipts/r1/submit.json').unlink()

    def test_stale_evidence_cannot_be_reused(self):
        self.setup_case('parallel')
        self.finish()
        (self.root/'brief.txt').write_text('different')
        with self.assertRaisesRegex(a.HarnessError, '过期'):
            self.advance()
        (self.root/'brief.txt').write_text('synthetic: brief')
        path = self.root/'evidence/r1/submit.log'
        path.write_text('different')
        with self.assertRaisesRegex(a.HarnessError, '摘要'):
            self.advance()
        path.unlink()
        path.symlink_to(self.root/'holdout.txt')
        with self.assertRaisesRegex(a.HarnessError, '符号链接'):
            self.advance()

    def test_missing_candidate_manifest_and_incorrect_upstream_version(self):
        self.setup_case('critic')
        with self.assertRaisesRegex(a.HarnessError, '产物摘要'):
            self.finish(lambda t,f: f.update(artifact='0'*64) if t['step']=='submit' else None)
        self.setup_case('ablation')
        with self.assertRaisesRegex(a.HarnessError, '版本或工况'):
            self.finish(lambda t,f: f.update(candidate='0'*64) if t['step']=='sb' else None)

    def test_ablation_controls_comparability_and_selection(self):
        self.setup_case('ablation')
        with self.assertRaisesRegex(a.HarnessError, '同一公开基准'):
            self.finish(lambda t, f: f.update(public_suite='0'*64) if t['step']=='sb' else None)
        self.setup_case('ablation')
        declined = self.finish(lambda t, f: f.update(accepted=False) if t['step']=='audit' else None)
        self.assertEqual(declined['blocked'], 'audit')
        self.assertNotIn(['sa', 'sb'], self.batches)
        self.setup_case('ablation')
        self.assertEqual(self.finish()['trace'][-2]['result']['selected'], 'control')
        self.setup_case('ablation')
        reviewed = self.finish(lambda t, f: f.update(score=99) if t['step']=='sb' else None)
        self.assertEqual(reviewed['trace'][-2]['result']['selected'], 'change')
        self.setup_case('ablation')
        stopped = self.finish(lambda t, f: f.update(eligible=False) if 'eligible' in f else None)
        self.assertEqual(stopped['reasons'], ['no_eligible_candidate'])
        self.assertNotIn(['evaluate'], self.batches)

    def test_cohort_cost_comparison_and_missing_usage(self):
        self.setup_case('parallel')
        self.finish()
        path = self.root/'receipts/r1/evaluate.json'
        data = a.read_json(path)
        data.pop('usage')
        a.write_json(path, data)
        one = self.advance()
        first = str(self.root)
        self.setup_case('critic')
        two = self.finish()
        rows = strategies.compare([one, two])['trials']
        self.assertFalse(strategies.compare([one, two])['cost_frontier'])
        self.assertIsNone(rows[0]['tokens'])
        self.assertEqual(rows[1]['tokens'], 21)
        capture = io.StringIO()
        with redirect_stdout(capture):
            self.assertEqual(harness.main(['compare', '--trial', 'parallel='+first,
                                           '--trial', 'critic='+str(self.root)]), 0)
        self.assertEqual(json.loads(capture.getvalue())['trials'], rows)
        with self.assertRaisesRegex(a.HarnessError, '同输入'):
            strategies.compare([one, dict(two, cohort='changed')])
        self.setup_case('test-first')
        three = self.finish()
        self.assertEqual(strategies.compare([one, two, three])['cost_frontier'],
                         [dict(flow='critic', trial=2)])

    def test_block_handoffs_require_a_published_checkpoint_and_untouched_data(self):
        from engine.controller import Controller
        self.setup_case('critic')
        block = self.root/'block'
        ctl = Controller(block, ROOT)
        ctl.initialize('source', flow='classic')
        (block/'inputs/BlockSPEC.md').write_text('SPEC-001 synthetic')
        ctl.start()
        ctl.artifact('engineering/design/top.sv', 'synthetic')
        ctl.save('paused')
        cfg = a.read_config(self.root/'case.yaml')
        cfg['inputs'].update(brief='block:rtl')
        a.write_config(self.root/'case.yaml', cfg)
        before = (block/'state/state.json').read_bytes()
        record = self.advance(block=block)
        self.assertEqual(record['block']['run_id'], ctl.state['run_id'])
        self.assertEqual(len(record['ready'][0]['handoffs']['brief']['files']), 1)
        self.assertEqual((block/'state/state.json').read_bytes(), before)
        a.write_json(block/'state/state.json', dict(ctl.state, epoch=99))
        with self.assertRaisesRegex(a.HarnessError, '检查点'):
            self.advance(block=block)
