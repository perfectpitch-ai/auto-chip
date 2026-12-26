"""离线验证各侧的底稿、可编辑副本、送审批次和会话隔离。"""
from pathlib import Path
import copy
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_harness as fixture
from capabilities.agents import agent_runner
from capabilities import artifacts as a
from capabilities.review import plan_history as history
from engine.controller import Controller, definitions
from engine.authorization import check_workspace
from engine.nodes.planning import DP, VP, ACC, OBS, REQ


class PlanHistory(unittest.TestCase):
    tearDown = fixture.HarnessTests.tearDown

    def setUp(self):
        fixture.HarnessTests.setUp(self)
        self.s.start()
        self.store = a.Store(self.block)
        self.tasks = self.s.state['tasks']

    def attach(self, name):
        t = self.tasks[name]
        history.attach(self.s, t)
        return history.sources(self.s.state, t)

    def accept(self, key, docs, outcome='COMPLETE'):
        task = self.tasks[key]
        task['outcome'] = outcome
        entries = {n: self.s.artifact(n, text, task) for n, text in docs.items()}
        history.received(self.s, task, {'artifacts': entries})

    def test_restart_uses_last_aligned_draft_not_initial_or_partial(self):
        def agent(block, framework, state, task):
            packet, out = self.backend.agent(block, framework, state, task)
            if task['id'] == '2.3.offer':
                self.assertEqual((out.parent/'work'/DP).read_bytes(), (out.parent/'input'/DP).read_bytes())
                with (out/DP).open('a') as stream:
                    stream.write('design amendment\n')
            return packet, out
        self.s.agent_backend = agent
        result = self.s.run(5)
        self.assertEqual(result['tasks']['2.3.offer'], 'DONE', result['wait'])
        latest = self.s.state['artifacts'][DP]['sha256']
        self.accept('2.1', {DP: 'partial'}, outcome='BLOCKED')
        self.s.invalidate(['2.1'])
        self.s.save('restart_after_revision')
        self.s = Controller(self.block, fixture.F)
        task = self.s.state['tasks']['2.1']
        self.s.begin(task)
        root, _ = a.prepare(self.block, fixture.F, self.s.state, task)
        previous = root/'input/previous'/DP
        self.assertEqual(a.digest(previous.read_bytes()), latest)
        self.assertIn('design amendment', previous.read_text())
        self.assertEqual(previous.stat().st_mode & 0o777, 0o400)
        self.assertTrue((root/'input/diff/last-change.patch').is_file())
        self.assertFalse((root/'input/previous'/VP).exists())
        self.assertFalse((root/'input/previous'/ACC).exists())
        self.assertEqual((root/'work'/DP).read_bytes(), previous.read_bytes())
        (root/'work'/DP).write_text('mutable copy')
        self.assertEqual(previous.read_bytes(), self.store.get(latest))
        task['plan_package']['files']['previous/' + DP] = self.store.put('changed')
        self.assertNotEqual(a.task_basis(self.s.state, task), task['basis_hash'])

    def test_review_diff_is_cumulative_side_only_and_stable_for_resubmission(self):
        self.accept('2.1', {DP: 'keep\nold design\n'})
        self.accept('2.2', {VP: 'old verification', ACC: '{"b":2,"a":[1,2]}'})
        self.accept('2.3.request', {REQ: '{"events":["open","close"]}'})
        self.accept('2.3.offer', {OBS: '{"events":["open","close"]}'})
        for key in ('2.4.r1', '2.5.r1'):
            self.assertFalse(self.attach(key))
        self.tasks['2.3.confirm']['attempt'] += 1
        self.accept('2.1', {DP: 'middle design'})
        self.assertIn('diff/design.patch', self.attach('2.4.r1'))
        self.tasks['2.3.confirm']['attempt'] += 1
        self.accept('2.1', {DP: 'new design'})
        self.accept('2.2', {VP: 'new verification', ACC: '{"a":[1,2],"b":2}'})
        self.accept('2.3.offer', {OBS: '{"events":["close","open"]}'})
        judge = self.attach('2.3.judge')
        design = self.attach('2.4.r1')
        verification = self.attach('2.5.r1')
        self.assertEqual(judge, {**design, **verification})
        self.assertEqual(judge, self.attach('2.6'))
        self.assertEqual(set(design), {'diff/design.patch'})
        self.assertEqual(set(verification), {'diff/verification.patch'})
        d = self.store.get(design['diff/design.patch']).decode()
        v = self.store.get(verification['diff/verification.patch']).decode()
        self.assertIn('-middle design', d)
        self.assertIn('+new design', d)
        self.assertNotIn('verification', d)
        self.assertIn('-old verification', v)
        self.assertIn('+new verification', v)
        self.assertNotIn('middle design', v)
        self.assertIn('仅格式或换行变化', v)
        self.assertIn('open', v)
        self.assertIn('close', v)
        self.tasks['2.5.r1']['attempt'] += 1
        self.assertEqual(verification, self.attach('2.5.r1'))
        self.assertEqual(verification, self.attach('2.5.r3'))
        self.s.artifact(VP, 'unreviewed')
        with self.assertRaisesRegex(a.HarnessError, '送审材料'):
            self.attach('2.5.r2')

    def test_both_authors_revise_after_audit_and_reviewers_get_the_whole_round(self):
        def agent(block, framework, state, task):
            packet, out = self.backend.agent(block, framework, state, task)
            key, attempt = task['id'], task['attempt']
            if key == '2.6' and attempt == 1:
                findings = [dict(side=s, path=n, line=1, symptom='reset_error',
                                 detail='复位行为漏写', requirement_id='REQ-001')
                            for s, n in [('design', DP), ('verification', VP)]]
                a.write_json(out/'contracts/plan-audit.json', dict(
                    action='revise', scope='both', reason='复位场景和判据需修订', findings=findings))
            if key in history.AUTHORS and key != '2.3.request':
                owner = history.AUTHORS[key]
                plan = DP if owner == '2.1' else VP
                draft = out.parent/'work'/plan
                text = (draft if draft.exists() else out/plan).read_text()
                if key == owner and attempt == 2:
                    self.assertIn(history.SIDE[owner] + ' aligned 1', text)
                    self.assertTrue(any(n.startswith('feedback/') for n in task['sources']))
                if key != owner:
                    self.assertIn(history.SIDE[owner] + ' drafted ' + str(attempt), text)
                label = ' drafted ' if key == owner else ' aligned '
                (out/plan).write_text(text + history.SIDE[owner] + label + str(attempt) + '\n')
            if task.get('review_group') in history.GROUPS and attempt > 1:
                side = history.SIDE[history.GROUPS[task['review_group']]]
                inputs = out.parent/'input'/'diff'
                self.assertEqual([p.name for p in inputs.iterdir()], [side + '.patch'])
                changes = (inputs/(side + '.patch')).read_text()
                self.assertIn('+' + side + ' drafted 2', changes)
                self.assertIn('+' + side + ' aligned 2', changes)
                self.assertNotIn('+' + side + ' aligned 1', changes)
                if key == '2.4.r2' and attempt == 2:
                    raise a.HarnessError('offline seat')
            return packet, out
        self.s.agent_backend = agent
        first = self.s.run(100)
        self.assertEqual(first['wait']['failed_tasks'], ['2.4.r2'])
        self.assertFalse(any(x.startswith('feedback/') for t in definitions('classic').values() for x in t['sources']))
        self.s = Controller(self.block, fixture.F, agent, self.backend.eda)
        self.s.resume('retry failed seat', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        for key in ('2.1', '2.2', '2.3.confirm', '2.3.offer', '2.6'):
            self.assertEqual(self.backend.agent_calls.count(key), 2)
        self.assertEqual(self.backend.agent_calls.count('2.4.r2'), 3)

    def test_new_input_keeps_authorized_content_only_and_no_old_votes(self):
        self.accept('2.1', {DP: 'old design'})
        self.accept('2.2', {VP: 'old verification'})
        self.attach('2.4.r1')
        self.s.state['sessions']['design-plan-e0'] = 'old-thread'
        for name, change in [('BlockSPEC.md', 'new requirement'), ('验证约束.md', 'private constraints')]:
            with (self.block/'inputs'/name).open('a') as f:
                f.write(change + '\n')
        self.s.resume('updated SPEC', accept_changes=True)
        self.tasks = self.s.state['tasks']
        self.assertFalse(self.s.state['sessions'])
        self.assertFalse(self.attach('2.4.r1'))
        for owner in ('2.1', '2.2'):
            files = self.attach(owner)
            changes = self.store.get(files['diff/inputs.patch']).decode()
            self.assertIn('new requirement', changes)
            self.assertEqual('private constraints' in changes, owner == '2.2')
            self.assertIn('previous/' + (DP if owner == '2.1' else VP), files)
        path = self.block/'config/project.yaml'
        cfg = a.read_config(path)
        cfg['inputs']['verification_constraints'] = None
        a.write_config(path, cfg)
        self.s.resume('removed source', accept_changes=True)
        self.tasks = self.s.state['tasks']
        self.assertFalse(self.attach('2.2'))

    def test_no_foreign_history_or_epoch_can_be_attached(self):
        self.accept('2.2', {VP: 'verification content'})
        self.attach('2.2')
        package = self.tasks['2.2']['plan_package']
        self.tasks['2.1']['plan_package'] = copy.deepcopy(package)
        with self.assertRaisesRegex(a.HarnessError, '历史材料'):
            history.sources(self.s.state, self.tasks['2.1'])
        package['epoch'] += 1
        with self.assertRaisesRegex(a.HarnessError, '历史材料'):
            history.sources(self.s.state, self.tasks['2.2'])

    def test_author_resume_lost_home_and_fresh_judge_jobs(self):
        calls = []
        state = self.s.state
        config = state['baseline']['configs']['agents']
        config.update(auth_mode='api_key', model='example', timeout_seconds=10)

        def prepare(block, framework, state, task):
            base = a.task_workspace(block, task)
            for p in ['work', 'input', 'outbox']:
                (base/p).mkdir(parents=True, exist_ok=True)
            a.write_json(base/'outbox/submission.json', {})
            return base, base/'outbox'

        def execute(config, path, mounts, command, timeout, env, **kwargs):
            home = next(src for src, dest, _ in mounts if dest == '/codex')
            calls.append((home, command))
            a.atomic_write(path.with_suffix('.stdout'), a.canonical({
                'type': 'thread.started', 'thread_id': 'thread-' + str(len(calls))}))
            return {'exit_code': 0}

        def dispatch(key, attempt):
            task = self.tasks[key]
            task.update(role=task['role_base'] + '-e0', attempt=attempt)
            if key in history.INDEPENDENT:
                task['role'] += '-a' + str(attempt)
            agent_runner.run(self.block, fixture.F, state, task, authorize=check_workspace)

        with patch.object(agent_runner, 'prepare', side_effect=prepare), \
             patch.object(agent_runner, '_preflight', return_value=([], 'fixture')), \
             patch.object(agent_runner, 'execute', side_effect=execute):
            dispatch('2.1', 1)
            dispatch('2.3.offer', 1)
            dispatch('2.1', 2)
            self.assertIn('thread-1', calls[1][1])
            self.assertIn('thread-2', calls[2][1])
            self.assertEqual(calls[0][0], calls[2][0])
            shutil.rmtree(calls[2][0])
            dispatch('2.1', 3)
            self.assertNotIn('resume', calls[-1][1])
            for key in sorted(history.INDEPENDENT):
                dispatch(key, 1)
                dispatch(key, 2)
            self.assertEqual(len({p for p, _ in calls[-4:]}), 4)
            self.assertTrue(all('resume' not in cmd for _, cmd in calls[-4:]))
            self.assertEqual(list(state['sessions'].values()), ['thread-4'])


if __name__ == '__main__':
    unittest.main()
