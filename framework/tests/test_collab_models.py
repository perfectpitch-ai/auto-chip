"""Offline GPT routing, legacy profile compatibility and host-confirmed identities."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F))
from capabilities.agents import agent_auth, agent_runner as runner, reviewer_chat
from capabilities import artifacts as a
from harness import doctor
from plugins import bundle, runtime_worker
from engine.nodes import paired, collaboration
from engine.controller import Controller
from engine.authorization import check_workspace
from engine.scheduler import Workflow


class CollabModels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name).resolve()
        profile = a.read_config(F / 'config/cli.ppaibb-gemini.yaml.example')
        self.gpt, self.spare, self.gemini = profile['reviewer_models']
        profile.pop('api_key_source')
        profile['api_key'] = 'offline-gpt-secret'
        a.write_config(self.block/'config/cli.yaml', profile)
        self.config = dict(runtime='singularity', timeout_seconds=30)
        agent_auth.apply_cli_config(self.block, self.config)
        self.state = dict(run_id='run-collab', epoch=0, sessions={}, flow='collab', tasks={},
                          baseline=dict(configs=dict(project={}, agents=self.config)))

    def ready_block(self, block):
        (block/'inputs/BlockSPEC.md').write_text('SPEC-001 synthetic.')
        directory = block/'config'
        agents = a.read_config(directory/'agents.yaml')
        agents.update(runtime='singularity', image='/offline.sif@sha256:' + 'a'*64,
                      network='fastone-model', timeout_seconds=30, codex_sha256='b'*64)
        a.write_config(directory/'agents.yaml', agents)
        project = a.read_config(directory/'project.yaml')
        project.update(max_agent_calls=50, max_storage_bytes=100_000_000)
        a.write_config(directory/'project.yaml', project)
        tools = a.read_config(directory/'tools.yaml')
        for tool in tools['tools'].values():
            if tool['enabled']:
                tool.update(command=['offline'], timeout_seconds=10)
        a.write_config(directory/'tools.yaml', tools)

    def test_legacy_two_model_yaml_and_effective_flow(self):
        controller = Controller(self.block, F)
        controller.initialize('demo', flow='collab')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 synthetic.')
        path = self.block/'config/cli.yaml'
        profile = a.read_config(path)
        profile['reviewer_models'] = [self.gemini, self.gpt]
        del profile['response_model_prefixes'][self.spare]
        a.write_config(path, profile)
        config = a.configs(self.block)['agents']
        self.assertEqual(runner.collab_reviewer(config), self.gpt)
        self.assertEqual(agent_auth.expected_model(config), 'global.' + self.gpt)
        with patch.object(agent_auth, '_reviewer_key', side_effect=AssertionError('unused credential')), \
                patch.object(runner, 'require_probe'), patch('capabilities.eda.eda_runner.preflight', return_value=[]):
            self.assertEqual(agent_auth.credential(config, block=self.block, reviewer_model=self.gpt), 'offline-gpt-secret')
            self.assertFalse(any('reviewer_models' in s for s in doctor(self.block)['problems']))
        with patch.object(runner, 'preflight', return_value=[]), patch.object(runner, 'require_probe'), \
                patch('capabilities.eda.eda_runner.preflight', return_value=[]):
            self.assertTrue(any('reviewer_models' in s for s in doctor(self.block, 'classic')['problems']))
        with self.assertRaisesRegex(a.NeedsHuman, 'reviewer_models'):
            controller.run(flow='classic')
        self.assertFalse(controller.state_path.exists())
        controller.start()
        self.assertEqual(controller.state['baseline']['configs']['agents'], config)

    def test_single_gpt_profile_requires_one_key_and_preserves_identity(self):
        fresh = self.block/'single'
        controller = Controller(fresh, F)
        controller.initialize('demo', flow='collab', cli_profile='ppaibb-gpt')
        self.ready_block(fresh)
        cli = fresh/'config/cli.yaml'
        self.assertEqual(cli.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('gemini', cli.read_text().lower())
        config = a.configs(fresh)['agents']
        self.assertEqual(config['reviewer_models'], [self.gpt])
        self.assertNotIn('reviewer_api_key_env', config)
        with patch.object(agent_auth, '_personal_key', return_value='offline-gpt-secret') as key:
            self.assertEqual(agent_auth.credential(config, block=fresh, reviewer_model=self.gpt), 'offline-gpt-secret')
            key.assert_called_once_with('ppaibb-api-key', 'ppaibb_personal')
        self.assertEqual(agent_auth.expected_model(config), 'global.' + self.gpt)
        runner.check_review_models(dict(agents=config, project={}), 'collab', paired_reviews=True)
        with self.assertRaisesRegex(a.NeedsHuman, 'reviewer_models'):
            runner.check_review_models(dict(agents=config, project={}), 'classic')
        with patch.object(runner, 'require_probe') as probe, patch('capabilities.fastone.preflight', return_value=[]), \
                patch('capabilities.eda.eda_runner.preflight', return_value=[]), \
                patch.object(agent_auth, '_personal_key', return_value='offline-gpt-secret') as read:
            result = doctor(fresh)
            self.assertTrue(result['ready'], result['problems'])
            probe.assert_called_once_with(fresh, F, config)
            read.assert_called_once_with('ppaibb-api-key', 'ppaibb_personal')

    def test_doctor_only_checks_extra_credentials_for_classic(self):
        Controller(self.block, F).initialize('demo', flow='collab')
        self.ready_block(self.block)
        with patch.dict(os.environ, HOME=str(self.block), clear=True), patch.object(runner, 'require_probe'), \
                patch('capabilities.fastone.preflight', return_value=[]), \
                patch('capabilities.eda.eda_runner.preflight', return_value=[]), \
                patch.object(agent_auth, '_reviewer_key', side_effect=ValueError('missing Gemini key')) as key:
            result = doctor(self.block)
            self.assertTrue(result['ready'], result['problems'])
            key.assert_not_called()
            self.assertTrue(any('missing Gemini key' in s for s in doctor(self.block, 'classic')['problems']))
            key.assert_called_once_with('GEMINI_API_KEY')

    def test_routes_first_gpt_and_rejects_fallback(self):
        config = dict(self.config, reviewer_models=[self.gemini, self.spare, self.gpt])
        self.assertEqual(runner.collab_reviewer(config), self.spare)
        for key in ('3.plan', '3.exit'):
            task = dict(id=key+'.gpt', kind='agent')
            self.assertEqual(runner.task_config(config, task)['model'], self.spare)
            self.assertTrue(runner.independent(task))
            self.assertTrue(runner.strict_reviewer(config, task))
            with self.assertRaises(a.NeedsHuman):
                runner.task_config(config, dict(task, id=key+'.gemini'))
            with self.assertRaises(a.NeedsHuman):
                runner.task_config(config, dict(task, kind='review'))
        for names in (None, [], [self.gemini], ['unknown', self.gemini], ['a', 'b', self.gemini],
                      ['not-gpt-6'], [self.gpt, self.gpt]):
            with self.subTest(names=names), self.assertRaises(a.HarnessError):
                runner.task_config(dict(self.config, reviewer_models=names),
                                   dict(id='3.plan.gpt', kind='agent'))
        self.assertEqual(self.config['model'], self.gpt)

    def test_strict_identity_rechecked_on_final_receipt(self):
        task = dict(id='3.exit.gpt', kind='agent')
        config = runner.task_config(self.config, task)
        audit = dict(strict=True, status='unavailable', requested_model=self.gpt, probe='a'*64)
        reported = dict(requested_model=self.gpt, actual_model='global.'+self.gpt, requests=3, completed=3,
                        source='gateway_https_responses')
        task['model_audit'] = dict(audit)
        runner._audit_job(self.state, task, config, dict(exit_code=0, model_audit=reported))
        good = task['model_audit']
        task['record'] = dict(model_audit=good)
        runner.check_paired_identity(self.state, task)
        for change in (dict(actual_model=self.gemini), dict(actual_model=self.gpt), dict(completed=2), dict(error='upstream_failure'),
                       dict(source='gateway_https_chat_completions'), dict(requested_model=self.gemini)):
            with self.subTest(change=change), self.assertRaises(a.NeedsHuman):
                task['model_audit'] = dict(audit)
                runner._audit_job(self.state, task, config, dict(exit_code=0, model_audit=dict(reported, **change)))
            with self.assertRaises(a.HarnessError):
                task['record'] = dict(model_audit=dict(good, **change))
                runner.check_paired_identity(self.state, task)
        for change in (dict(probe=None), dict(probe='PASS'), dict(status='unverified'), dict(strict=False)):
            task['record'] = dict(model_audit=dict(good, **change))
            with self.assertRaises(a.HarnessError):
                runner.check_paired_identity(self.state, task)
        task['record'] = dict(model_audit=good)
        self.config.pop('reviewer_models')
        with self.assertRaises(a.HarnessError):
            runner.check_paired_identity(self.state, task)

    def test_chat_report_is_distinct_from_a_ballot(self):
        schema = a.read_json(F/'schemas/submission.schema.json')
        data = dict(model=self.gemini, input='review',
                    text=dict(format=dict(type='json_schema', schema=schema)))
        instruction = reviewer_chat.request(data)['messages'][0]['content']
        self.assertIn('/outbox', instruction)
        self.assertIn('outputs', instruction)

    def test_worker_cold_start_mounts_and_gpt_only_credentials(self):
        self.state['tasks'] = Workflow('collab', paired_reviews=True).tasks
        store = a.Store(self.block)
        rtl = 'engineering/design/design.sv'
        evidence = 'evidence/regression.json'
        peer = 'contracts/3.plan.gemini.json'
        self.state['baseline'].update(flow='collab', scope_sha=store.put('{}'),
                                      inputs=dict(spec=store.put('SPEC-001')),
                                      input_scope=a.input_scope(dict(inputs={'spec': 'BlockSPEC.md'})))
        names = (paired.DP, paired.VP, paired.ACC, collaboration.GATE, collaboration.AUDIT_REPORT,
                 rtl, 'engineering/verification/tb.sv', evidence, peer, *paired.assurance.PROOFS)
        self.state['artifacts'] = {name: dict(sha256=store.put(name)) for name in names}
        homes = set()
        for phase in ('plan', 'exit'):
            model, key = self.gpt, 'offline-gpt-secret'
            self.assertNotIn(f'3.{phase}.gemini', self.state['tasks'])
            task = self.state['tasks'][f'3.{phase}.gpt']
            task.update(role=task['role_base']+'-e0-a1', status='RUNNING', basis_hash='a'*64)
            base, _ = a.prepare(self.block, F, self.state, task)
            self.assertTrue((base/'input/schemas/collab-review.schema.json').is_file())
            schema = a.read_json(base/'input/schemas/submission.schema.json')
            self.assertEqual(set(schema['properties']), {'status', 'notes'})
            self.assertEqual(set(schema['required']), {'status', 'notes'})
            self.assertFalse(schema['additionalProperties'])
            request = dict(model=model, input='review', text=dict(format=dict(type='json_schema', schema=schema)))
            self.assertNotIn('artifacts', reviewer_chat.request(request)['messages'][0]['content'])
            self.assertTrue((base/'input/scope/approved.json').is_file())
            self.assertEqual((base/'input'/rtl).read_text(), rtl)
            self.assertEqual((base/'input'/evidence).exists(), phase == 'exit')
            self.assertFalse((base/'input'/peer).exists())
            self.assertFalse(any((base/'work').iterdir()))
            payload = dict(input_sha256=a.digest((base/'input/task.json').read_bytes()))
            files = bundle.files(self.block, {'input': base/'input'})
            manifest = dict(files=[dict(area=area, name=name, ref=a.digest(raw)) for area, name, raw in files])
            with patch.object(agent_auth, '_reviewer_key', side_effect=AssertionError('unexpected Gemini lookup')), \
                    patch.object(runner, 'require_probe') as proof, patch.object(runner, 'execute') as launch:
                runtime_worker._agent(self.block, self.block, self.state, task, payload, manifest)
                proof.assert_called_once_with(self.block, F, self.config)
                selected, _, mounts, command = launch.call_args.args[:4]
                self.assertEqual(launch.call_args.kwargs['api_key'], key)
                self.assertEqual(selected['model'], model)
                self.assertEqual(selected.get('reviewer_wire_api', 'responses'), 'responses')
                self.assertNotIn('resume', command)
                self.assertNotIn(key, repr((selected, mounts, command)))
                self.assertEqual({dst: ro for _, dst, ro in mounts},
                                 {'/input': True, '/work': False, '/outbox': False, '/codex': False})
                homes.add(next(src for src, dst, _ in mounts if dst == '/codex'))
        self.assertEqual(len(homes), 2)
        self.assertFalse(self.state['sessions'])
        for change in (dict(sources=task['sources'] + [peer]), dict(outputs=[peer]),
                       dict(role=self.state['tasks']['3.plan.gpt']['role']), dict(id='3.exit.gemini')):
            with self.assertRaises(a.NeedsHuman):
                check_workspace(self.block, self.state, dict(task, **change))
