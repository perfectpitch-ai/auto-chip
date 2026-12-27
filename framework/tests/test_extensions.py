"""Release bundles, real job staging and synthetic DC output only."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capabilities import artifacts as a, methods
from capabilities.eda import eda_runner, execution_matrix
from engine import cases
from engine.controller import Controller, framework_hash
from plugins import catalog


class DropIn(unittest.TestCase):
    def test_plugin_owns_workflow_and_knowledge_without_registration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            fw = root/'framework'
            shutil.copytree(ROOT, fw, ignore=shutil.ignore_patterns('__pycache__'))
            original = framework_hash(fw)
            package = fw/'extensions/custom'
            a.write_config(package/'plugin.yaml', dict(id='custom', api=1, version='1.0.0',
                           methods=['contract'], summary='offline review'))
            a.atomic_write(package/'KNOWLEDGE.md', 'CUSTOM-REFERENCE')
            recipe = dict(question='Check scope', patterns=['single'], inputs=['spec'], targets={},
                          max_rounds=1, steps=dict(inspect=dict(role='engineer', method='contract',
                          read=['spec'], expect=dict(consistent=True), action='check')))
            path = package/'workflows/custom-check.yaml'
            a.write_config(path, recipe)
            digest = catalog.load('custom', fw).digest
            self.assertEqual(catalog.load('custom', fw).describe()['workflows'], ['custom-check'])
            self.assertEqual(cases.recipe('custom-check', fw)['plugins'], ['custom'])
            a.write_config(root/'case.yaml', dict(inputs=dict(spec='brief'), targets={}))
            a.atomic_write(root/'brief', 'SYNTHETIC')
            ready = cases.advance('custom-check', root, framework=fw)['ready'][0]
            self.assertIn('CUSTOM-REFERENCE', ready['guidance'])
            a.write_config(path, dict(recipe, question='Changed'))
            with self.assertRaisesRegex(a.HarnessError, '冻结摘要'):
                catalog.load('custom', fw, expected=digest)
            self.assertNotEqual(cases.advance('custom-check', root, framework=fw)['ready'][0]['basis_hash'],
                                ready['basis_hash'])
            a.write_config(package/'workflows/parallel.yaml', recipe)
            with self.assertRaisesRegex(a.HarnessError, '冲突'):
                cases.ids(fw)
            package.rename(root/'inactive')
            self.assertNotIn('custom-check', cases.ids(fw))
            self.assertEqual(framework_hash(fw), original)


@unittest.skipUnless('dc' in catalog.names(ROOT), 'optional DC bundle absent')
class Plugins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.framework, self.block = base/'framework', base/'block'
        shutil.copytree(ROOT, self.framework, ignore=shutil.ignore_patterns('__pycache__'))
        self.package = self.framework/'extensions/dc'
        self.ctl = Controller(self.block, self.framework)
        self.ctl.initialize('test', cli_profile='ppaibb-gpt')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 synthetic')
        self.path = self.block/'config/tools.yaml'
        self.tools = a.read_config(self.path)
        self.slot = self.tools['tools']['check_synthesis']

    def enable(self):
        self.slot.update(enabled=True, plugin='dc', command=[], timeout_seconds=30)
        a.write_config(self.path, self.tools)

    def test_remove_unused_add_and_remove_bound_plugin(self):
        self.ctl.start()
        prior = framework_hash(self.framework)
        flows = cases.ids(self.framework)
        self.assertEqual(catalog.load('dc', self.framework).describe()['workflows'], [])
        moved = self.package.rename(self.block.parent/'offline')
        self.assertEqual(prior, framework_hash(self.framework))
        self.assertNotIn('dc', catalog.names(self.framework))
        self.assertEqual(cases.ids(self.framework), flows)
        self.ctl.check_versions()
        moved.rename(self.package)
        self.assertEqual(cases.ids(self.framework), flows)
        self.enable()
        self.ctl.resume('new tool', accept_changes=True)
        self.assertEqual(self.ctl.state['baseline']['configs']['plugin_pins']['dc'],
                         catalog.load('dc', self.framework).digest)
        self.package.rename(moved)
        with self.assertRaisesRegex(a.NeedsHuman, '缺少插件'):
            self.ctl.check_versions()

    def test_knowledge_only_and_execution_scope(self):
        wf = self.block/'config/workflow.yaml'
        a.write_config(wf, dict(a.read_config(wf), plugins=['dc']))
        self.ctl.start()
        state = self.ctl.state
        self.assertFalse(state['baseline']['configs']['tools']['tools']['check_synthesis']['enabled'])
        self.assertIn('dc_shell', methods.instructions(self.framework, state, state['tasks']['3.1']))
        self.assertNotIn('dc_shell', methods.instructions(self.framework, state, state['tasks']['2.criteria']))
        self.assertNotIn('dc_shell', methods.instructions(self.framework, state, state['tasks']['3.3']))
        (self.package/'KNOWLEDGE.md').write_text('changed')
        with self.assertRaisesRegex(a.HarnessError, '冻结摘要'):
            methods.instructions(self.framework, state, state['tasks']['3.1'])
        with self.assertRaises(a.NeedsHuman):
            self.ctl.check_versions()

    def test_staging_recheck_and_evidence_pin(self):
        self.enable()
        self.ctl.start()
        state = self.ctl.state
        slot = state['baseline']['configs']['tools']['tools']['check_synthesis']
        jobdir = self.block/'job'
        catalog.stage(slot, self.framework, jobdir)
        catalog.stage(slot, self.framework, jobdir, verify=True)
        self.assertEqual({f.name for f in (jobdir/'plugin').iterdir()}, {'adapter.py', 'synth.tcl'})
        spec = dict(required_tools=['check_synthesis'])
        job = eda_runner.job_manifest(state, spec, 'check_synthesis', None)
        self.assertEqual(job['command'], catalog.COMMAND)
        store = a.Store(self.block)
        prefix = 'evidence/raw/3.4-a1/check_synthesis/'
        entry = dict(tool='check_synthesis', result={'status':'PASS'}, evidence_prefix=prefix)

        def check(data):
            for name, obj in [('job.json', data), ('result.json', entry['result'])]:
                state['artifacts'][prefix+name] = dict(sha256=store.put(a.canonical(obj)), task_id='3.4', attempt=1)
            execution_matrix.check_binding('3.4', entry, None, spec, job['source_fingerprint'], state, store)
        check(job)
        with self.assertRaisesRegex(a.HarnessError, 'plugin'):
            check(dict(job, plugin_sha256='f'*64))
        (jobdir/'plugin/adapter.py').write_text('changed')
        with self.assertRaises(a.HarnessError):
            catalog.stage(slot, self.framework, jobdir, verify=True)
        (self.package/'synth.tcl').write_text('changed')
        with self.assertRaises(a.HarnessError):
            catalog.stage(slot, self.framework, jobdir)

    def test_manifest_cannot_choose_host_code_or_unrelated_tool(self):
        path = self.package/'plugin.yaml'
        doc = a.read_config(path)
        for change in [dict(id='different'), dict(api=True), dict(tool='simulate'),
                       dict(command=['arbitrary']), dict(runtime=['adapter.py', '../external.tcl'])]:
            a.write_config(path, dict(doc, **change))
            with self.assertRaises(a.HarnessError):
                catalog.load('dc', self.framework)
        a.write_config(path, doc)
        self.enable()
        self.slot.update(command=['override'])
        a.write_config(self.path, self.tools)
        with self.assertRaisesRegex(a.HarnessError, '冲突'):
            self.ctl.start()
        (self.package/'adapter.py').unlink()
        (self.package/'adapter.py').symlink_to(self.framework/'harness.py')
        with self.assertRaises(a.HarnessError):
            catalog.load('dc', self.framework)

    def test_malformed_plugin_is_reported_without_hiding_healthy_workflows(self):
        import harness
        from argparse import Namespace
        a.write_config(self.package/'workflows/test-bundle.yaml', dict(
            question='Check', patterns=['review'], inputs=['spec'], targets={}, max_rounds=1,
            steps=dict(check=dict(role='reviewer', method='closure', read=['spec'],
                                  expect=dict(ok=True), action='Check spec'))))
        (self.package/'synth.tcl').unlink()
        with patch.object(harness, 'FRAMEWORK', self.framework):
            inventory = harness.follow_up(Namespace(command='plugins', id=None))
            self.assertIn('dc', inventory['problems'])
            rows = {r['flow']:r for r in harness.workflows()['cases']}
            self.assertTrue(rows['test-bundle']['problems'])
            self.assertFalse(rows['critic']['problems'])
            with self.assertRaises(a.HarnessError):
                harness.workflows('test-bundle')


@unittest.skipUnless('dc' in catalog.names(ROOT), 'optional DC bundle absent')
class Adapter(unittest.TestCase):
    def setUp(self):
        from extensions.dc import adapter
        self.adapter = adapter
        self.reports = {name: 'checked' for name in adapter.REPORTS}
        self.reports.update({'limits.txt':'0.001 100 0 1', 'area.rpt':'Total cell area: 99.50',
                             'rules.rpt':'Report : constraint\n -all_violators\n',
                             'timing.rpt':'slack (MET) 10', 'dc.log':'AUTOCHIP_DC_COMPLETE',
                             'qor.rpt':"Timing Path Group 'main'\nCritical Path Slack: 10\n"
                                       "Total Negative Slack: 0\nNo. of Violating Paths: 0\n"})

    def test_scale_and_multi_group_violation(self):
        self.assertAlmostEqual(self.adapter.parse(self.reports)['wns_ns'], .01)
        self.reports['qor.rpt'] += ("Timing Path Group 'slow'\nCritical Path Slack: -60\n"
                                    "Total Negative Slack: -80\nNo. of Violating Paths: 2\n")
        self.reports['timing.rpt'] = 'slack (VIOLATED) -60'
        metrics = self.adapter.parse(self.reports)
        self.assertEqual(metrics['tns_ns'], -.08)
        self.assertFalse(metrics['timing_met'])
        self.assertTrue(metrics['area_met'])

    def test_incomplete_success_is_not_evidence(self):
        for name, bad in [('dc.log', 'exit 0'), ('constraints.rpt', 'Warning: no clock'),
                          ('qor.rpt', 'no paths'), ('area.rpt', 'Total cell area: nan'),
                          ('limits.txt','0 0 0 1'), ('limits.txt','1 100 0 0'), ('rules.rpt','unknown')]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.adapter.parse({**self.reports, name: bad})

    def test_adapter_uses_argument_vector_and_collects_normalized_evidence(self):
        with tempfile.TemporaryDirectory() as name:
            work = Path(name)
            for item in ('tool.stdout.log', 'tool.stderr.log'):
                (work/item).touch()
            def fake(argv, cwd, stdout, stderr):
                self.assertEqual(argv[0:2], ['dc_shell', '-f'])
                self.assertEqual(Path(argv[2]).name, 'synth.tcl')
                for path, data in self.reports.items():
                    if path != 'dc.log':
                        (cwd/path).write_text(data)
                stdout.write(self.reports['dc.log'].encode())
                return self.adapter.subprocess.CompletedProcess(argv, 0)
            with patch.object(self.adapter.subprocess, 'run', side_effect=fake), \
                    patch.dict(os.environ, HARNESS_RESULT=str(work/'result.json')):
                self.adapter.main()
                result, files = eda_runner.collect_tool(work, ROOT, 100_000)
                self.assertEqual(result['status'], 'PASS')
                self.assertIn('dc/metrics.json', files)
                self.adapter.main()  # Reused work directory cannot silently republish old success.
                self.assertEqual(a.read_json(work/'result.json')['status'], 'INFRA_ERROR')
                self.assertFalse(a.read_json(work/'result.json')['checks'])
