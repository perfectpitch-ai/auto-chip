"""Offline GPT/Gemini routing, distinct credentials and host-confirmed identities."""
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


class PairedModels(unittest.TestCase):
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

    def test_two_model_yaml_and_effective_flow(self):
        controller = Controller(self.block, F)
        controller.initialize('demo', flow='collab')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 synthetic.')
        path = self.block/'config/cli.yaml'
        profile = a.read_config(path)
        profile['reviewer_models'] = [self.gemini, self.gpt]
        del profile['response_model_prefixes'][self.spare]
        a.write_config(path, profile)
        config = a.configs(self.block)['agents']
        self.assertEqual(runner.paired_models(config), dict(gpt=self.gpt, gemini=self.gemini))
        self.assertEqual(agent_auth.expected_model(config), 'global.' + self.gpt)
        with patch.dict(os.environ, GEMINI_API_KEY='offline-gemini-secret'):
            for model, secret in ((self.gpt, 'offline-gpt-secret'), (self.gemini, 'offline-gemini-secret')):
                self.assertEqual(agent_auth.credential(config, block=self.block, reviewer_model=model), secret)
        with patch.object(runner, 'preflight', return_value=[]), patch.object(runner, 'require_probe'), \
                patch('capabilities.eda.eda_runner.preflight', return_value=[]):
            self.assertFalse(any('reviewer_models' in s for s in doctor(self.block)['problems']))
            self.assertTrue(any('reviewer_models' in s for s in doctor(self.block, 'classic')['problems']))
        with self.assertRaisesRegex(a.NeedsHuman, 'reviewer_models'):
            controller.run(flow='classic')
        self.assertFalse(controller.state_path.exists())
        controller.start()
        self.assertEqual(controller.state['baseline']['configs']['agents'], config)

    def test_routes_by_family_and_rejects_fallback(self):
        config = dict(self.config, reviewer_models=[self.gemini, self.spare, self.gpt])
        self.assertEqual(runner.paired_models(config), dict(gpt=self.spare, gemini=self.gemini))
        for key in ('3.plan', '3.exit'):
            for name, model in (('gpt', self.spare), ('gemini', self.gemini)):
                task = dict(id=key+'.'+name, kind='agent')
                self.assertEqual(runner.task_config(config, task)['model'], model)
                self.assertTrue(runner.independent(task))
                self.assertTrue(runner.strict_reviewer(config, task))
        for names in (None, [self.gpt], [self.spare, 'other', self.gpt],
                      ['unknown', self.gemini], [self.gpt, self.gemini, 'gemini-second']):
            with self.subTest(names=names), self.assertRaises(a.HarnessError):
                runner.task_config(dict(self.config, reviewer_models=names),
                                   dict(id='3.plan.gemini', kind='agent'))
        self.assertEqual(self.config['model'], self.gpt)

    def test_strict_identity_rechecked_on_final_receipt(self):
        task = dict(id='3.exit.gemini', kind='agent')
        config = runner.task_config(self.config, task)
        audit = dict(strict=True, status='unavailable', requested_model=self.gemini, probe='a'*64)
        reported = dict(requested_model=self.gemini, actual_model=self.gemini, requests=3, completed=3,
                        source='gateway_https_chat_completions')
        task['model_audit'] = dict(audit)
        runner._audit_job(self.state, task, config, dict(exit_code=0, model_audit=reported))
        good = task['model_audit']
        task['record'] = dict(model_audit=good)
        runner.check_paired_identity(self.state, task)
        for change in (dict(actual_model=self.gpt), dict(completed=2), dict(error='upstream_failure'),
                       dict(source='gateway_https_responses'), dict(requested_model=self.gpt)):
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

    def test_worker_cold_start_mounts_and_per_seat_credentials(self):
        self.state['tasks'] = Workflow('collab', paired_reviews=True).tasks
        store = a.Store(self.block)
        rtl = 'engineering/design/design.sv'
        evidence = 'evidence/regression.json'
        peer = 'contracts/3.plan.gpt.json'
        self.state['baseline'].update(flow='collab', scope_sha=store.put('{}'),
                                      inputs=dict(spec=store.put('SPEC-001')),
                                      input_scope=a.input_scope(dict(inputs={'spec': 'BlockSPEC.md'})))
        names = (paired.DP, paired.VP, paired.ACC, collaboration.GATE, collaboration.AUDIT_REPORT,
                 rtl, 'engineering/verification/tb.sv', evidence, peer, *paired.assurance.PROOFS)
        self.state['artifacts'] = {name: dict(sha256=store.put(name)) for name in names}
        homes = set()
        for phase in ('plan', 'exit'):
            for family, model, key in (('gpt', self.gpt, 'offline-gpt-secret'),
                                       ('gemini', self.gemini, 'offline-gemini-secret')):
                task = self.state['tasks'][f'3.{phase}.{family}']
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
                with patch.dict(os.environ, GEMINI_API_KEY='offline-gemini-secret'), \
                        patch.object(runner, 'require_probe') as proof, patch.object(runner, 'execute') as launch:
                    runtime_worker._agent(self.block, self.block, self.state, task, payload, manifest)
                    proof.assert_called_once_with(self.block, F, self.config)
                    selected, _, mounts, command = launch.call_args.args[:4]
                    self.assertEqual(launch.call_args.kwargs['api_key'], key)
                    self.assertEqual(selected['model'], model)
                    self.assertEqual(selected.get('reviewer_wire_api', 'responses'),
                                     'chat_completions' if family == 'gemini' else 'responses')
                    self.assertNotIn('resume', command)
                    self.assertNotIn(key, repr((selected, mounts, command)))
                    self.assertEqual({dst: ro for _, dst, ro in mounts},
                                     {'/input': True, '/work': False, '/outbox': False, '/codex': False})
                    homes.add(next(src for src, dst, _ in mounts if dst == '/codex'))
        self.assertEqual(len(homes), 4)
        self.assertFalse(self.state['sessions'])
        for change in (dict(sources=task['sources'] + [peer]), dict(outputs=[peer]),
                       dict(role=self.state['tasks']['3.exit.gpt']['role'])):
            with self.assertRaises(a.NeedsHuman):
                check_workspace(self.block, self.state, dict(task, **change))
