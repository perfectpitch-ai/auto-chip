"""YAML is executable policy. A failure cannot be routed to delivery."""
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_paired_flow as fixtures
from test_harness import F
from capabilities import artifacts as a
from engine.controller import Controller
from engine.scheduler import Workflow


class RecipeRoutes(unittest.TestCase):
    agent = fixtures.PairedFlow.agent

    def setUp(self):
        fixtures.PairedFlow.setUp(self)
        self.release = self.block.parent/'release'
        shutil.copytree(F, self.release, ignore=shutil.ignore_patterns('__pycache__'))
        self.recipe = self.release/'workflows'/'review-stop.yaml'

    def configure(self, **options):
        a.write_config(self.recipe, dict(profile='collab', **options))
        return Workflow('review-stop', framework=self.release)

    def test_failed_plan_pauses_before_any_automatic_repair(self):
        rule = {'plan_pair': {'return_to': 'pause'}}
        self.configure(on_failure=rule)
        self.failing = {('3.plan.gpt', 1)}
        ctx = Controller(self.block, self.release, self.agent, self.backend.eda)
        result = ctx.run(100, flow='review-stop')
        self.assertEqual(result['status'], 'NEEDS_HUMAN')
        self.assertEqual(result['wait']['task_id'], '3.plan')
        self.assertEqual(self.backend.agent_calls.count('3.2'), 1)
        self.assertEqual(self.backend.regressions, 0)
        saved = a.read_json(ctx.run_dir/'config.snapshot.json')['workflow']
        self.assertEqual(saved['on_failure']['plan_pair'],rule['plan_pair'])
        self.assertEqual(saved['checkpoints']['2'],'sync')

    def test_limit_is_never_increased(self):
        w = self.configure(on_failure={'exit_pair': {'return_to': 'authors', 'max_repairs': 2}})
        self.assertEqual(w.routes.target('exit_pair', 2, 3), 'authors')
        self.assertEqual(w.routes.target('exit_pair', 3, 3), 'pause')
        self.assertEqual(w.routes.target('exit_pair', 2, 1), 'pause')

    def test_forbid_wrong_gate_or_budget(self):
        for override in [{'return_to': 'delivery'}, {'return_to':'eda'}, {'return_to':'authors','max_repairs':True},
                         {'return_to':'authors','max_repairs':-1}, {'return_to':'authors','command':'exit'}]:
            with self.subTest(override=override), self.assertRaises(a.HarnessError):
                self.configure(on_failure={'plan_pair':override})
        for node in ('exit_pair', 'plan_pair', 'mutation', 'criteria'):
            steps = a.read_config(self.release/'workflows/collab.yaml')['sequence']
            if node == 'criteria':
                steps.remove(node)
            else:
                steps[-2]['loop'].remove(node if node == 'mutation' else {'parallel':node})
            with self.subTest(node=node), self.assertRaises(a.HarnessError):
                self.configure(sequence=steps)
