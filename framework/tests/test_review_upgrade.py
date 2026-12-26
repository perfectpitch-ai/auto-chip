"""An early pause may be upgraded once within the same review budget."""
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_harness import F
import test_paired_flow as fixtures
from capabilities import artifacts as a
from engine import driver
from engine.controller import Controller, framework_hash


class ReviewUpgrade(unittest.TestCase):
    agent = fixtures.PairedFlow.agent

    def setUp(self):
        fixtures.PairedFlow.setUp(self)
        self.old = self.block.parent / 'old'
        self.new = self.block.parent / 'new'
        shutil.copytree(F, self.old, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(self.old, self.new)
        self.configure_pause(1)
        self.modify('roles/collab_plan_review.md')
        self.failing = {('3.plan.gpt', 1), ('3.plan.gpt', 2)}

    def configure_pause(self, repairs):
        for release in (self.old, self.new):
            recipe = release / 'workflows/collab.yaml'
            config = a.read_config(recipe)
            config['on_failure']['plan_pair']['max_repairs'] = repairs
            a.write_config(recipe, config)

    def modify(self, name):
        with (self.new / name).open('a') as stream:
            stream.write('\n')

    def controller(self, framework):
        return Controller(self.block, framework, self.agent, self.backend.eda)

    def stop(self):
        c = self.controller(self.old)
        result = c.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN', result)
        self.assertEqual(result['wait']['task_id'], '3.plan', result['wait'])
        self.assertEqual(result['wait']['category'], 'decision')
        return c.state

    def upgrade(self, **extra):
        c = self.controller(self.new)
        c.resume('继续修正已有场景', route='replan-both', upgrade_reviews_from=self.old, **extra)
        return c.state

    def test_upgrade_through_base_keeps_criteria_and_revalidates_every_downstream_task(self):
        with driver.scope(self.block):
            before = self.stop()
        with driver.scope(self.block):
            after = self.upgrade()
            self.assertEqual(after['run_id'], before['run_id'])
            self.assertEqual(after['epoch'], before['epoch'] + 1)
            self.assertEqual(after['baseline']['framework_hash'], framework_hash(self.new))
            self.assertEqual(after['collab']['reviews'], before['collab']['reviews'])
            self.assertEqual(after['collab']['review_rounds'], before['collab']['review_rounds'])
            self.assertEqual(len(after['collab']['review_rounds']), 2)
            self.assertEqual(after['collab']['round'], before['collab']['round'] + 1)
            self.assertEqual(after['counters'], before['counters'])
            for key in ('1', '2.criteria'):
                self.assertEqual(after['tasks'][key], before['tasks'][key])
            for name, entry in before['artifacts'].items():
                if name.startswith('engineering/') or name == 'contracts/criteria.json':
                    self.assertEqual(after['artifacts'][name], entry)
            self.assertFalse(any(t['status'] != 'PENDING' for key, t in after['tasks'].items()
                                 if key not in ('1', '2.criteria')))
        with driver.scope(self.block):
            c = self.controller(self.new)
            result = c.run(100)
            self.assertEqual(result['status'], 'COMPLETE', result['wait'])
            self.assertEqual(result['acceptance']['acceptance_status'], 'PASS')
            self.assertEqual(self.backend.agent_calls.count('2.criteria'), 1)
            self.assertNotIn('1', self.backend.agent_calls)
            self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 3)
            self.assertEqual(self.backend.regressions, 1)
            # Automatic repair went to one author, the manual upgrade reopens both.
            self.assertEqual(len(self.received), 3)
            self.assertCountEqual([k for k, _ in self.received[-2:]], ['3.1', '3.2'])

    def test_reject_unsafe_migrations(self):
        state = self.stop()
        c = self.controller(self.new)
        with self.assertRaises(a.HarnessError):
            self.upgrade(retry=True)
        with self.assertRaisesRegex(a.HarnessError, '旧框架'):
            c.resume('检查旧目录', route='replan-both', upgrade_reviews_from=self.new)
        self.modify('workflows/collab.yaml')
        with self.assertRaisesRegex(a.HarnessError, 'workflows/collab.yaml'):
            self.upgrade()
        shutil.copyfile(self.old/'workflows/collab.yaml', self.new/'workflows/collab.yaml')
        (self.block/'inputs/BlockSPEC.md').write_text('SPEC-001 修改了规格')
        with self.assertRaisesRegex(a.HarnessError, '不允许同时更改输入'):
            self.upgrade()
        self.assertEqual(self.controller(self.new).state, state)

    def test_reject_changed_report(self):
        state = self.stop()
        seat = state['tasks']['3.plan.gpt']
        a.write_json(a.task_directory(self.block, state, seat) / 'submission.json', {})
        with self.assertRaisesRegex(a.HarnessError, '评审报告'):
            self.upgrade()

    def test_upgrade_requires_a_configured_pause(self):
        self.stop()
        c = self.controller(self.new)
        c.state['collab']['reviews'].pop(0)
        with self.assertRaisesRegex(a.HarnessError, '评审停点不完整'):
            c.resume('检查未达返修上限的停点', route='replan-both', upgrade_reviews_from=self.old)

    def test_upgrade_rejects_missing_or_exhausted_legacy_history(self):
        self.configure_pause(2)
        self.failing.add(('3.plan.gpt', 3))
        self.assertEqual(self.controller(self.old).run(100)['wait']['category'], 'review_limit')
        c = self.controller(self.new)
        # Older checkpoints persisted only the stage decisions and their reports.
        c.state['wait']['category'] = 'decision'
        del c.state['collab']['review_rounds']
        with self.assertRaisesRegex(a.HarnessError, '评审轮次已达上限'):
            c.resume('检查旧停点', route='replan-both', upgrade_reviews_from=self.old)
        c.state['collab']['reviews'].clear()
        with self.assertRaisesRegex(a.HarnessError, '评审停点不完整'):
            c.resume('检查缺失记录', route='replan-both', upgrade_reviews_from=self.old)

    def test_repair_limit_is_not_reset(self):
        self.failing.add(('3.plan.gpt', 3))
        self.stop()
        self.upgrade()
        c = self.controller(self.new)
        result = c.run(100)
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['category'], 'review_limit')
        self.assertEqual(len(c.state['collab']['reviews']), 3)
        with self.assertRaisesRegex(a.HarnessError, '评审轮次已达上限'):
            self.upgrade()
        self.assertEqual(self.backend.agent_calls.count('3.plan.gpt'), 3)

    def test_no_second_upgrade_even_with_a_round_left(self):
        self.configure_pause(0)
        self.stop()
        self.upgrade()
        c = self.controller(self.new)
        self.assertEqual(c.run(100)['wait']['category'], 'decision')
        self.assertEqual(len(c.state['collab']['reviews']), 2)
        with self.assertRaisesRegex(a.HarnessError, '升级一次'):
            self.upgrade()
