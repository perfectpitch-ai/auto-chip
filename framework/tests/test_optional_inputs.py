"""可选输入的范围、隔离、错误处理与基线回归；使用合成后端，不代表电路验收。"""
import itertools
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_harness import F, SyntheticBackend, acceptance_spec
from capabilities import VERSION
from capabilities.artifacts import (INPUTS, HarnessError, allowed_sources, check_contract, configs,
                            input_scope, prepare, read_config, read_inputs, read_json, snapshot, write_config)
from engine.controller import Controller
from harness import doctor


class OptionalInputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.block = Path(self.tmp.name) / 'block'
        self.backend = SyntheticBackend()
        self.controller = Controller(self.block, F, self.backend.agent, self.backend.eda)
        self.controller.initialize('optional-test', flow='classic')
        self.configure({'spec'})

    def tearDown(self):
        self.tmp.cleanup()

    def configure(self, selected):
        """每个来源使用独立编号，避免把其他文件的条款冒充为本来源。"""
        cfg = read_config(self.block/'config/project.yaml')
        cfg.update(max_agent_calls=200, max_storage_bytes=100_000_000)
        cfg['inputs'] = {key: 'inputs/'+name if key in selected else None for key,name in INPUTS.items()}
        cfg['inputs']['spec'] = 'inputs/BlockSPEC.md'
        ids = dict(requirements='REQ-001', spec='SPEC-001', design_constraints='DC-001', verification_constraints='VC-001')
        for key, name in INPUTS.items():
            file = self.block/'inputs'/name
            if key in selected:
                file.write_text('# '+key+'\n'+ids[key]+' 合成夹具。代码覆盖率 90%，功能覆盖率 95%，正反例及端到端自检。\n')
            elif file.exists():
                file.unlink()
        write_config(self.block/'config/project.yaml', cfg)

    def test_full_mixed_case_ids_in_markdown_and_chinese_text(self):
        from capabilities.artifacts import original_requirement_ids_by_source
        (self.block/'inputs/BlockSPEC.md').write_text(
            '依据样例ExampleBlock-SPEC-REQ-001对应正文。<td>ExampleBlock-SPEC-REQ-002</td>\n'
            'SPEC-003 / REQ-X / IO-7。重复引用 ExampleBlock-SPEC-REQ-001')
        st = {'baseline':snapshot(self.block, configs(self.block))}
        self.assertEqual(original_requirement_ids_by_source(self.block, st)['spec'],
                         {'ExampleBlock-SPEC-REQ-001','ExampleBlock-SPEC-REQ-002','SPEC-003','REQ-X','IO-7'})

    def test_init_creates_only_spec_and_optional_defaults_are_null(self):
        self.assertEqual([p.name for p in (self.block/'inputs').iterdir()], ['BlockSPEC.md'])
        self.assertEqual(configs(self.block)['project']['framework_version'], VERSION)
        self.assertEqual(input_scope(configs(self.block)['project']),
                         dict(requirements='not_provided',spec='provided',design_constraints='not_provided',verification_constraints='not_provided'))

    def test_all_eight_optional_combinations_complete_with_exact_scope(self):
        optional = ['requirements','design_constraints','verification_constraints']
        for bits in itertools.product([False,True], repeat=3):
            selected = {'spec'} | {key for key,enabled in zip(optional,bits) if enabled}
            with self.subTest(selected=selected):
                # Fresh Block and state for every combination; no reuse of approved evidence.
                self.block = Path(self.tmp.name)/('combo-'+''.join(str(int(b)) for b in bits))
                backend = SyntheticBackend()
                ctl = Controller(self.block,F,backend.agent,backend.eda)
                ctl.initialize('combo'); self.configure(selected)
                result = ctl.run(100)
                self.assertEqual(result['status'],'COMPLETE',result)
                report = read_json(self.block/'delivery'/ctl.state['run_id']/'acceptance.json')
                self.assertEqual(report['acceptance_status'],'PASS')
                self.assertEqual({key for key,status in report['input_scope'].items() if status=='provided'}, selected)
                self.assertEqual({row['source'] for row in report['requirements']}, selected)
                self.assertEqual(set(ctl.state['baseline']['inputs']), selected)
                self.assertEqual(ctl.state['approved_snapshot']['input_scope'], report['input_scope'])
                body=(self.block/'delivery'/ctl.state['run_id']/'Block验收报告.md').read_text()
                if len(selected)<4:self.assertIn('未提供；不作该独立来源的验收承诺',body)
                self.assertEqual({x['kind'] for x in report['coverage_results']},{'code','functional'})

    def test_omitted_optional_keys_are_supported(self):
        cfg=read_config(self.block/'config/project.yaml');cfg['inputs']={'spec':'inputs/BlockSPEC.md'}
        write_config(self.block/'config/project.yaml',cfg)
        self.assertEqual(set(snapshot(self.block,configs(self.block))['inputs']), {'spec'})

    def test_spec_missing_null_empty_and_unreadable_block(self):
        initial=read_config(self.block/'config/project.yaml')
        for inputs in [{}, {'spec':None}, {'spec':''}, {'spec':'inputs/missing.md'}]:
            with self.subTest(inputs=inputs):
                cfg=dict(initial,inputs=inputs);write_config(self.block/'config/project.yaml',cfg)
                with self.assertRaises((HarnessError,OSError)):
                    snapshot(self.block,configs(self.block))
        write_config(self.block/'config/project.yaml',initial)
        with patch('pathlib.Path.read_bytes',side_effect=PermissionError('denied')):
            with self.assertRaises(PermissionError):read_inputs(self.block,configs(self.block))

    def test_configured_optional_file_must_be_valid(self):
        cfg=read_config(self.block/'config/project.yaml');cfg['inputs']['requirements']='inputs/Block需求.md'
        write_config(self.block/'config/project.yaml',cfg);file=self.block/'inputs/Block需求.md'
        for raw in [None,b'',b'\xff','待填写'.encode()]:
            with self.subTest(raw=raw):
                if raw is not None:file.write_bytes(raw)
                with self.assertRaises((HarnessError,OSError)):snapshot(self.block,configs(self.block))

    def test_doctor_reports_scope_and_ignores_unconfigured_file_with_notice(self):
        (self.block/'inputs/验证约束.md').write_text('此文件未启用，不得读取')
        with patch('capabilities.agents.agent_runner.preflight',return_value=[]), patch('capabilities.eda.eda_runner.preflight',return_value=[]):
            # Tool setup is independent of input scope; fill only enough to isolate the input check.
            cfg=read_config(self.block/'config/tools.yaml')
            for entry in cfg['tools'].values():
                if entry['enabled']:entry.update(command=['tool'],timeout_seconds=1)
            write_config(self.block/'config/tools.yaml',cfg)
            result=doctor(self.block)
        self.assertTrue(result['ready'],result)
        self.assertEqual(result['ignored_unconfigured_files'],['验证约束.md'])
        self.assertNotIn('verification_constraints',snapshot(self.block,configs(self.block))['inputs'])

    def test_scope_metadata_is_limited_to_authorized_roles(self):
        self.configure(set(INPUTS));self.controller.start();state=self.controller.state
        task=state['tasks']['2.1'];task.update(role='test-design',basis_hash='a'*64)
        base,_=prepare(self.block,F,state,task);contract=read_json(base/'input/task.json')
        self.assertNotIn('verification_constraints',contract['input_scope'])
        self.assertNotIn('sources/验证约束.md',contract['input_files'])
        self.assertEqual(state['tasks']['3.1']['sources'],['docs/详细设计方案.md'])
        self.assertEqual(state['tasks']['3.2']['sources'],['docs/验证方案.md'])
        self.configure({'spec'});state['baseline']=snapshot(self.block,configs(self.block))
        self.assertEqual(set(allowed_sources(state,task)),{'sources/BlockSPEC.md'})

    def test_matrix_rejects_absent_source_wrong_source_and_missing_coverage(self):
        self.controller.start();state=self.controller.state
        good=acceptance_spec({'spec'});check_contract('contracts/acceptance.json',good,F,self.block,state)
        bad=acceptance_spec() # Claims three unprovided sources.
        with self.assertRaises(HarnessError):check_contract('contracts/acceptance.json',bad,F,self.block,state)
        for field in ['threshold','requirement_id']:
            bad=json.loads(json.dumps(good));del bad['coverage_targets'][0][field]
            with self.assertRaises(HarnessError):check_contract('contracts/acceptance.json',bad,F,self.block,state)
        self.configure(set(INPUTS));state['baseline']=snapshot(self.block,configs(self.block))
        bad=acceptance_spec();bad['requirements'][0]['id']='SPEC-001'
        with self.assertRaises(HarnessError):check_contract('contracts/acceptance.json',bad,F,self.block,state)

    def test_add_remove_and_edit_optional_input_require_rebaseline(self):
        self.controller.run(1)
        for selected in [{'spec','requirements'},{'spec'}]:
            self.configure(selected)
            result=self.controller.run(1);self.assertEqual(result['status'],'NEEDS_HUMAN')
            self.assertEqual(result['wait']['task_id'],'1')
            self.controller.resume('变更输入范围',accept_changes=True)
            self.assertEqual(set(self.controller.state['baseline']['inputs']),selected)
            self.assertEqual(self.controller.state['tasks']['1']['status'],'PENDING')
            self.controller.run(1)
        self.configure({'spec','requirements'});self.controller.run(1)
        self.controller.resume('启用需求',accept_changes=True);self.controller.run(1)
        with (self.block/'inputs/Block需求.md').open('a') as stream:stream.write('\nREQ-002 新条款')
        self.assertEqual(self.controller.run(1)['status'],'NEEDS_HUMAN')

    def test_configured_file_disappearing_after_start_routes_to_input_review(self):
        self.configure({'spec','requirements'});self.controller.run(1)
        (self.block/'inputs/Block需求.md').unlink()
        result=self.controller.run(1)
        self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'],'1')
        self.assertIn('不可用',result['wait']['reason'])

    def test_spec_only_still_rejects_low_coverage_despite_ready_votes(self):
        self.backend.coverage=20;self.backend.false_ready=True
        result=self.controller.run(100)
        self.assertEqual(result['status'],'NEEDS_HUMAN')
        self.assertIn('硬性验收',result['wait']['reason'])
