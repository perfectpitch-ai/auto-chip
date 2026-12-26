"""合成后端验证双作者流程、实际 CLI 选择、工作区与断点恢复。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_issue_review as issues
from test_harness import F, SyntheticBackend
import harness
from capabilities.agents import agent_runner
from capabilities import artifacts as a
from engine.controller import Controller, definitions
from engine.authorization import check_workspace
from engine.nodes import planning as plan


class DualFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve() / 'block'
        self.backend = SyntheticBackend()
        self.s = self.controller()
        self.s.initialize('paired', flow='dual')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 合成规格。')
        cfg = a.read_config(self.block/'config/project.yaml')
        cfg.update(max_agent_calls=100, max_storage_bytes=100_000_000)
        a.write_config(self.block/'config/project.yaml', cfg)

    def controller(self):
        return Controller(self.block, F, self.backend.agent, self.backend.eda)

    def test_cli_first_run_selects_and_pins_classic(self):
        def invoke(command, *args, code=0):
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                result = harness.main([command, '--block', str(self.block), *args])
            self.assertEqual(result, code, out.getvalue())
            return json.loads(out.getvalue())

        self.assertEqual(invoke('status')['flow'], 'dual')
        def synthetic(block, framework, state, task, *, authorize, owner):
            authorize(block, state, task, framework=framework)
            return self.backend.agent(block, framework, state, task)
        with patch.object(agent_runner, 'run', side_effect=synthetic):
            result = invoke('run', '--flow', 'classic')
            self.assertIn('2.6', result['tasks'])
            self.assertEqual(invoke('run')['flow'], 'classic')
            self.assertEqual(invoke('status')['flow'], 'classic')
            self.assertIn('固定', invoke('run', '--flow', 'dual', code=1)['error'])
        ctl = self.controller()
        self.assertEqual(ctl.state['baseline']['flow'], 'classic')
        self.assertEqual(a.read_json(ctl.run_dir/'config.snapshot.json')['workflow']['flow'], 'classic')
        self.assertEqual(a.configs(self.block)['workflow']['flow'], 'dual')
        self.assertEqual(ctl.run(100)['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(len([k for k in ctl.state['tasks'] if '.r' in k and k[-1].isdigit()]), 9)

    def test_old_state_remains_classic_after_rebaseline(self):
        config = self.block/'config/workflow.yaml'
        policy = a.read_config(config)
        policy.pop('flow')
        a.write_config(config, policy)
        self.assertEqual(self.s.selected_flow(), 'collab')
        self.s.start(flow='classic')
        state = self.s.state
        state.pop('flow')
        state['baseline'] = dict(a.snapshot(self.block, a.configs(self.block)), framework_hash='0'*64)
        a.write_json(self.s.state_path, state)
        ctl = self.controller()
        self.assertEqual(ctl.summary()['flow'], 'classic')
        self.assertEqual(ctl.run()['wait']['category'], 'changed')
        ctl.resume('更新框架', accept_changes=True)
        self.assertEqual(set(ctl.state['tasks']), set(definitions('classic')))
        self.assertEqual(ctl.run(1)['flow'], 'classic')

    def test_assured_cannot_drop_required_reviews_or_switch_on_resume(self):
        other = Controller(self.block.parent/'strict', F)
        with self.assertRaisesRegex(a.HarnessError, '三模型'):
            other.initialize('strict', assured=True, flow='dual')
        self.assertEqual(other.initialize('strict', assured=True)['flow'], 'classic')
        with self.assertRaisesRegex(a.HarnessError, '三模型'):
            other.run(flow='dual')
        self.s.run(1)
        path = self.block/'config/workflow.yaml'
        a.write_config(path, dict(a.read_config(path), flow='classic'))
        self.assertEqual(self.s.run(1)['wait']['category'], 'changed')
        with self.assertRaisesRegex(a.HarnessError, 'workflow.flow'):
            self.s.resume('切换', accept_changes=True)
        a.write_config(path, dict(a.read_config(path), flow='dual'))
        self.s.resume('恢复原配置')
        self.assertEqual(self.s.run(1)['tasks']['2.1'], 'DONE')
        self.assertEqual(self.backend.agent_calls.count('1'), 1)

    def test_dual_drafts_alignment_recovery_and_repeated_design_repair(self):
        self.backend.fail_rounds = 2
        obsolete = 'engineering/design/obsolete.sv'
        rtl = 'engineering/design/dut.sv'
        def agent(block, framework, state, task):
            check_workspace(block, state, task)
            packet, box = self.backend.agent(block, framework, state, task)
            if task['id']=='2.1':
                (box/obsolete).write_text('// draft only')
                packet['artifacts'].append(dict(name=obsolete, path=obsolete, kind='engineering'))
                packet['notes'] = 'design-private'
            if task['id']=='3.1':
                packet['notes'] = 'design-private'
            return packet, box
        self.s.agent_backend = agent
        result = self.s.run(100, until_stage='2')
        self.assertEqual(result['flow'], 'dual')
        self.assertEqual(result['tasks']['2.3.confirm'], 'DONE', result['wait'])
        self.assertEqual(result['tasks']['3.1'], 'PENDING')
        self.assertIn(obsolete, self.s.state['artifacts'])
        self.assertEqual(self.backend.regressions, 0)
        self.assertEqual(set(result['tasks']), {'1','2.1','2.2','2.3.request','2.3.offer','2.3.confirm',
                                               '3.1','3.2','3.3','3.4','3.5.check','3.5','4'})
        self.s = self.controller()
        self.s.agent_backend = agent
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
        self.assertEqual(self.backend.regressions, 3)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 1)
        self.assertEqual(self.backend.agent_calls.count('2.3.confirm'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.5.check'), 3)
        self.assertEqual({item['role'] for key,item in self.s.state['tasks'].items()
                          if item['kind'] in ('agent','review') and key!='1'}, {'design-e0','verification-e0'})
        self.assertNotIn(obsolete, self.s.state['artifacts'])
        for attempt in (2,3):
            work = self.block/f'workspaces/design-e0/3.1-a{attempt}/work'
            self.assertIn('task 3.1 attempt '+str(attempt-1), (work/rtl).read_text())
            self.assertFalse((work/obsolete).exists())
        for root in (self.block/'workspaces').glob('*-e0/*/input'):
            inputs = a.read_json(root/'task.json')['input_files']
            if root.parents[1].name == 'design-e0':
                self.assertTrue({plan.VP,plan.ACC,'sources/验证约束.md'}.isdisjoint(inputs))
                self.assertFalse(any(n.startswith('engineering/verification/') for n in inputs))
            if root.parents[1].name == 'verification-e0':
                self.assertNotIn(plan.DP, inputs)
                self.assertFalse(any(n.startswith('engineering/design/') for n in inputs))
                self.assertNotIn('issues/design-impl.json', inputs)
        delivery = self.block/'delivery'/result['run_id']
        self.assertEqual(a.read_json(delivery/'manifest.json')['flow'], 'dual')
        self.assertIn('未进行三席独立评审', (delivery/'documents/验证结果归因报告.md').read_text())
        self.assertIn('task 3.1 attempt 3', (delivery/rtl).read_text())

    def test_alignment_revises_one_author_and_detects_stale_confirmation(self):
        def agent(block, framework, state, task):
            packet, box = self.backend.agent(block, framework, state, task)
            if task['id']=='2.3.confirm' and task['attempt']==1:
                ack = a.read_json(box/plan.ACK)
                ack.update(action='revise_verification', issues=[dict(id='OBS-001',field='sample')])
                a.write_json(box/plan.ACK, ack)
            if task['id']=='2.2' and task['attempt']==2:
                self.assertTrue((box.parent/'work/engineering/verification/dut.sv').exists())
            return packet, box
        self.s.agent_backend = agent
        result = self.s.run(100, until_stage='2')
        self.assertEqual(result['tasks']['2.3.confirm'], 'DONE', result['wait'])
        self.assertEqual(self.backend.agent_calls.count('2.1'), 1)
        self.assertEqual(self.backend.agent_calls.count('2.2'), 2)
        a.artifact_path(self.s.run_dir, plan.OBS).write_text('changed')
        self.assertEqual(self.s.run(2)['wait']['task_id'], '2.3.confirm')
        self.s.resume('重做双方对齐', route='replan-interface')
        self.assertEqual(self.s.run(100)['status'], 'COMPLETE')

    def test_eda_failure_archive_never_becomes_verification_input(self):
        self.s.run(10)
        prefix = 'evidence/raw/3.4-a1/simulate/'
        private = ['evidence/partial/3.4-a1/simulate/work/vcs/src_0000.sv',
                   'evidence/partial/3.4-a1/simulate/work/vcs/simulate.log',
                   prefix+'vcs/src_0000.sv', prefix+'job.json', prefix+'vcs/commands.json']
        public = [prefix+'vcs/simulate.log',prefix+'result.json']
        for path in private + public:
            self.s.artifact(path, 'fixture')
        state = self.s.state
        files = a.allowed_sources(state,state['tasks']['3.5.check'])
        self.assertTrue(set(public+['evidence/regression.json']) <= files.keys())
        self.assertTrue(set(private).isdisjoint(files))
        self.assertTrue(set(private) <= state['artifacts'].keys())

    def test_design_spec_block_stops_before_diagnosis_and_replans(self):
        def agent(block, framework, state, task):
            packet, box = self.backend.agent(block, framework, state, task)
            if task['id']=='3.1' and task['attempt']==1:
                packet.update(status='BLOCKED', artifacts=[], notes='SPEC-001 复位行为待决定')
            return packet, box
        self.s.agent_backend = agent
        result = self.s.run(100)
        self.assertEqual(result['wait']['category'], 'spec')
        self.assertIn('复位行为', result['wait']['reason'])
        self.assertNotIn('3.5.check', self.backend.agent_calls)
        self.assertFalse(result['issues'])
        self.assertEqual(self.backend.regressions, 0)
        self.s.resume('维持原要求', route='replan-design')
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.regressions, 1)
        self.assertEqual(self.backend.agent_calls.count('2.2'), 1)

    def test_verification_fix_and_recheck_uses_same_author(self):
        self.backend.fail_rounds = 1
        def agent(block, framework, state, task):
            packet, box = self.backend.agent(block, framework, state, task)
            if task['id']=='3.5.check':
                if task['attempt']==1:
                    raise a.HarnessError('验证作者执行中断')
                if task['attempt']==2:
                    packet['review']['verdict'] = 'verification'
            return packet, box
        self.s.agent_backend = agent
        result = self.s.run(100)
        self.assertEqual(result['wait']['task_id'], '3.5.check')
        self.s.resume('重试验证作者', retry=True)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(self.backend.agent_calls.count('3.1'), 1)
        self.assertEqual(self.backend.agent_calls.count('3.2'), 2)
        self.assertEqual(self.backend.regressions, 2)
        self.assertTrue((self.s.run_dir/'documents/验证修复记录.md').is_file())

    def test_both_agents_repair_from_one_structured_diagnosis(self):
        def inject(task, data, assignment):
            if not assignment['questions']:
                data.update(verdict='design', findings=[issues.finding(data,'design',column=1),
                                                         issues.finding(data,'verification',column=2)])
                for finding in data['findings']:
                    finding['feedback']['requirement_ids'] = ['SPEC-001']
            else:
                data['issue_votes'] = [issues.answer(q,data,'reject') for q in assignment['questions']]
        issues.IssueReviewFlow.enhanced(self,inject)
        result = self.s.run(100)
        self.assertEqual(result['status'], 'COMPLETE', result['wait'])
        self.assertEqual(len(result['issues']), 2)
        self.assertTrue(all(i['resolved'] and i['repairs']==1 for i in result['issues'].values()))
        self.assertEqual(self.backend.regressions, 2)
        for key in ('3.1','3.2'):
            self.assertEqual(self.s.state['tasks'][key]['attempt'], 2)

    def test_hard_failure_and_stagnation_never_deliver(self):
        self.backend.fail_rounds = 20
        result = self.s.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertIn('连续 2 轮', result['wait']['reason'])
        issue, = result['issues'].values()
        self.assertEqual(issue['repairs'], 2)
        self.assertIsNone(self.s.state['approved_snapshot'])
        self.assertIsNone(result['acceptance'])

    def test_real_runner_keeps_two_session_homes_across_tasks_and_repair(self):
        # 模拟外部进程，只检查实际生成的 CLI 命令、会话目录和授权。
        self.s.start()
        state = self.s.state
        agents = state['baseline']['configs']['agents']
        auth = self.block/'fake-auth.json'
        a.write_json(auth, {})
        agents.update(model='author', auth_file=str(auth), timeout_seconds=20)
        calls = {}

        def prepare(block, framework, state, task):
            base = a.task_workspace(block, task)
            a.write_json(base/'outbox/submission.json', {})
            return base, base/'outbox'

        def execute(config, path, mounts, command, timeout, env, **kwargs):
            self.assertEqual(config['model'], 'author')
            home = next(src for src, dst, _ in mounts if dst=='/codex')
            thread = home.parent.name
            if thread in calls:
                self.assertEqual(home, calls[thread])
                self.assertEqual(command[command.index('resume')+1], thread)
            else:
                self.assertNotIn('resume', command)
                calls[thread] = home
            a.atomic_write(path.with_suffix('.stdout'), a.canonical(dict(type='thread.started', thread_id=thread)))
            return dict(exit_code=0)

        with patch.object(agent_runner,'prepare',side_effect=prepare), \
             patch.object(agent_runner,'_preflight',return_value=([],None)), \
             patch.object(agent_runner,'execute',side_effect=execute):
            for key in ('2.1','2.2','2.3.request','2.3.offer','2.3.confirm','3.1','3.2','3.5.check','3.1'):
                task = state['tasks'][key]
                task.update(role=task['role_base']+'-e0')
                if key=='3.1' and task.get('started'):
                    task.update(attempt=2,mode='repair')
                task['started'] = True
                agent_runner.run(self.block,F,state,task,authorize=check_workspace)
        self.assertEqual(set(calls), {'design-e0','verification-e0'})
        self.assertEqual(len(state['sessions']), 2)
        routing = dict(agents, reviewer_models=['r1','r2','r3'])
        self.assertEqual(agent_runner.task_config(routing, state['tasks']['3.5.check'])['model'], 'author')
