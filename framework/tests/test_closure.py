"""IC measurement checks are reusable capabilities, independent of the workflow menu."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities import closure as c


class Measurements(unittest.TestCase):
    def test_ppa_filters_ineligible_changes_and_requires_replication(self):
        targets = dict(objective='timing', min_wns_ns=0, max_area=120)
        legal = dict(equivalent=True, regression=True, interface_unchanged=True, unconstrained=0,
                     drc=0, violating_paths=0, tns_ns=0)
        inputs = dict(baseline=dict(wns_ns=-.15, tns_ns=-2, area=100),
                      timing=dict(legal, wns_ns=.1, area=110), area=dict(legal, wns_ns=.05, area=80))
        winner, failures = c.pareto(targets, inputs)
        self.assertEqual((winner['selected'], failures), ('timing', []))
        self.assertCountEqual(winner['frontier'], ['timing', 'area'])
        self.assertIn('confirmed_improvement', c.replicate(targets, dict(select=winner), inputs['baseline'])[1])
        inputs['timing']['equivalent'] = False
        self.assertEqual(c.pareto(targets, inputs)[0]['selected'], 'area')
        report, failures = c.pareto(dict(targets, objective='area', max_area=70), inputs)
        self.assertEqual((report['selected'], failures), ('baseline', ['no_feasible_improvement']))

    def test_energy_requires_the_same_activity_and_work(self):
        targets = dict(windows=['read', 'write'], min_annotation_pct=90)
        idle = dict(avg_mw=1, duration_ns=100, annotation_pct=94)
        active = {k: dict(avg_mw=4, peak_mw=5, operations=20, duration_ns=100, annotation_pct=94)
                  for k in targets['windows']}
        data = dict(idle=idle, active=dict(windows=active, hotspot='core', context='same'))
        result, failures = c.energy(targets, data)
        energy = result['windows']['read']
        self.assertEqual((energy['pj_per_op'], energy['incremental_mw'], failures), (20, 3, []))
        trial = dict(idle_mw=1, idle_duration_ns=100, idle_annotation_pct=94,
                     windows={k: dict(v, avg_mw=3) for k, v in active.items()})
        self.assertFalse(c.savings(targets, dict(analyze=result), trial)[1])
        trial['windows']['read']['operations'] -= 1
        with self.assertRaisesRegex(c.HarnessError, '工作量'):
            c.savings(targets, dict(analyze=result), trial)
        idle['annotation_pct'] = 0
        with self.assertRaisesRegex(c.HarnessError, '标注率'):
            c.energy(targets, data)

    def test_mcmm_cannot_hide_a_view_or_hold_failure(self):
        targets = dict(views=['ss', 'ff'], min_setup_ns=0, min_hold_ns=0)
        views = {k: dict(setup_ns=.05, hold_ns=.01, setup_tns_ns=0, hold_tns_ns=0,
                         violating_endpoints=0, unconstrained=0) for k in targets['views']}
        with self.assertRaisesRegex(c.HarnessError, '模式角'):
            c.mcmm(targets, {}, dict(views={'ss': views['ss']}))
        views['ff']['hold_ns'] = -.01
        self.assertEqual(c.mcmm(targets, {}, dict(views=views))[1], ['ff'])

    def test_coverage_does_not_replace_checker_sensitivity(self):
        inputs = dict(challenge=dict(valid=10), map=dict(required=10))
        facts = dict(covered=10, compared=10, killed=8)
        self.assertEqual(c.sensitivity(dict(min_kill_pct=90), inputs, facts)[1], ['kill_pct'])
        with self.assertRaisesRegex(c.HarnessError, '分母'):
            c.sensitivity(dict(min_kill_pct=90), inputs, dict(facts, killed=11))
