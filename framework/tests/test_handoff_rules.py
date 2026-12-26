"""Workflow handoffs may tighten the file contract but cannot grant access."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine.recipes import sequences
from capabilities import artifacts as a
from engine.scheduler import FLOWS, RECIPES, Workflow
from engine.handoffs import HandoffError, Handoffs


def rule(path='engineering/design/meta.json', *, source='3.1', target='3.3', **spec):
    return {'from': source, 'to': target, 'files': {path: spec or {'format': 'json'}}}


class HandoffRules(unittest.TestCase):
    def test_no_new_permissions_even_with_custom_sequences(self):
        for bad in [
            rule(source='3.2'), rule(target='3.2'), rule(source='missing'), rule(target='unknown'),
            rule('docs/验证方案.md', source='2.3.confirm', target='3.1'),
            rule('engineering/design/../hidden'), rule('engineering/design/./x'),
            rule('engineering/design/**'), rule('engineering/design/a/b/*/bad'),
            dict(rule(), files={}), dict(rule(), check_only=1), dict(rule(), command='unexpected'),
            rule(format='python'), rule(format='json', schema='../task'),
            rule(format='json', schema='does-not-exist'), rule(format='json', required_keys=['x', 'x']),
            rule(format='text', schema='task'), rule(format='markdown', sections=[' '])
        ]:
            with self.subTest(bad=bad), self.assertRaises(a.HarnessError):
                Workflow('classic', handoffs=[bad])

    def test_default_contracts_survive_custom_sequence_and_extra_checks(self):
        recipes = sequences()
        for flow in FLOWS:
            program = Workflow(flow, recipes[flow], handoffs=[rule()])
            default = Workflow(flow)
            self.assertEqual(program.handoffs.rules[:-1], default.handoffs.rules)
            self.assertIn('3.3', program.handoffs.incoming)
            for key, task in default.tasks.items():
                for field in ('sources', 'outputs', 'deps'):
                    self.assertEqual(task[field], program.tasks[key][field])
            self.assertNotIn(rule(), default.handoffs.rules)

    def test_child_rules_are_scoped_and_checked_during_parent_compilation(self):
        steps = sequences()['hierarchical']
        steps[1]['handoffs'] = [rule()]
        program = Workflow('hierarchical', steps)
        self.assertEqual(program.child_handoffs, [rule()])
        self.assertNotIn(rule(), program.handoffs.rules)
        steps[1]['handoffs'] = [rule(source='2.split')]
        with self.assertRaises(a.HarnessError):
            Workflow('hierarchical', steps)

    def context(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        program = Workflow('collab')
        for key in ('3.1', '3.2'):
            program.tasks[key].update(status='DONE', output_map={})
        self.ctx = SimpleNamespace(block=root, run_dir=root/'runs/demo', state=dict(
            tasks=program.tasks, artifacts={}))

    def publish(self, name, data, *, attempt=1):
        sha = a.Store(self.ctx.block).put(data)
        entry = dict(name=name, sha256=sha, task_id='3.1', attempt=attempt)
        self.ctx.state['artifacts'][name] = entry
        self.ctx.state['tasks']['3.1']['output_map'][name] = entry
        a.Store(self.ctx.block).materialize(sha, a.artifact_path(self.ctx.run_dir, name))

    def test_markdown_text_and_schema_checks_on_an_authorized_edge(self):
        for name, spec, invalid, valid in [
            ('notes.md', dict(format='markdown', sections=['说明']), '## 说明\n\n## 其他\n正文', '## 说明\n正文'),
            ('rtl.sv', dict(format='text'), b'\xff', 'module top; endmodule'),
            ('sync.json', dict(format='json', schema='collab-sync'), '{"ready":true}',
             '{"ready":true,"message":"ok","actions":[]}'),
            ('meta.json', dict(format='json'), '{"a":0,"a":1}', '{"a":0}'),
        ]:
            with self.subTest(name=name):
                path = 'engineering/design/'+name
                requirement = rule(path, target='3.3', **spec)
                self.context()
                checks = Handoffs(RECIPES.parent, self.ctx.state['tasks'], [requirement])
                self.publish(path, invalid)
                with self.assertRaisesRegex(HandoffError, name):
                    checks.verify(self.ctx, '3.3')
                self.publish(path, valid)
                checks.verify(self.ctx, '3.3')

    def test_every_match_is_verified_including_current_copy_and_attempt(self):
        self.context()
        checks = Handoffs(RECIPES.parent, self.ctx.state['tasks'],
                          [rule('engineering/design/*.json', format='json', required_keys=['ok'])])
        self.publish('engineering/design/main.sv', 'module top; endmodule')
        with self.assertRaises(HandoffError):
            checks.verify(self.ctx, '3.3')
        first, second = 'engineering/design/one.json', 'engineering/design/two.json'
        self.publish(first, '{"ok":true}')
        checks.verify(self.ctx, '3.3')
        self.publish(second, '{}')
        with self.assertRaisesRegex(HandoffError, 'two.json'):
            checks.verify(self.ctx, '3.3')
        self.publish(second, '{"ok":true}', attempt=0)
        with self.assertRaisesRegex(HandoffError, '旧尝试'):
            checks.verify(self.ctx, '3.3')
        self.publish(second, '{"ok":true}')
        self.ctx.state['artifacts'][second]['task_id'] = '3.2'
        with self.assertRaisesRegex(HandoffError, '本轮发布版本'):
            checks.verify(self.ctx, '3.3')
        self.publish(second, '{"ok":true}')
        a.artifact_path(self.ctx.run_dir, first).write_text('{"ok":false}')
        with self.assertRaisesRegex(HandoffError, '正式文件'):
            checks.verify(self.ctx, '3.3')
