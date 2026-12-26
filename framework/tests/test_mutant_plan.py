"""Independent one-edit plans are bound to one current scenario and check."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from capabilities import artifacts as a
from capabilities.verification import mutant_plan as plan


RTL = 'engineering/design/dut.sv'
TB = 'engineering/verification/tb.sv'
SOURCE = ("module dut(input a, b, output y);\r\n"
          "  assign y = a & b; // 与门\r\n"
          "  /* disabled\r\n"
          "  assign y = a | b;\r\n"
          "  */\r\n"
          "endmodule")


class EditTests(unittest.TestCase):
    def change(self, text, line, before, after):
        return plan.changed_source(text.encode(), dict(path=RTL, line=line, before=before, after=after)).decode()

    def test_exact_edit_preserves_comments_crlf_and_final_bytes(self):
        self.assertEqual(self.change(SOURCE, 2, 'a & b', 'a | b'), SOURCE.replace('a & b', 'a | b'))

    def test_comparison_mask_priority_and_carry(self):
        for text, line, before, after in [
                ('if (en && addr <= LIMIT) begin', 1, '<=', '<'),
                ('if (valid) begin', 1, 'valid', '!valid'),
                ('q <= data[3:0];', 1, "q <= data[3:0];", "q <= {1'b0, data[2:0]};"),
                ('assign out = sel ? a : b;', 1, 'a : b', 'b : a'),
                ('wire [9:0] d = (q & mask) | set;', 1, '(q & mask) | set', '(q | set) & mask'),
                ('wire [9:0] d = (q &\n mask) | set;', 2, 'mask', "10'h3ff"),
                ('q[i] <= q[i] + delta[i];', 1, '+', '-'),
                ('assign out = ((a + b) >> 1);', 1, '>>', '<<')]:
            with self.subTest(text=text):
                self.assertEqual(self.change(text, line, before, after), text.replace(before, after, 1))

    def test_reject_stale_ambiguous_and_noncode_targets(self):
        cases = [(SOURCE, line, 'a & b', 'a | b') for line in (True, -1, 0, 1, 20)]
        cases += [(SOURCE, 2, 'a', 'b'), (SOURCE, 4, 'a | b', 'a ^ b'),
                  ('assign y = aaa;', 1, 'aa', 'a'), ('assign y = a; // note', 1, 'note', 'test'),
                  ('string msg = "assign y = a;";', 1, 'a;', 'b;'),
                  ('\x60define ENABLE a = b;', 1, 'b;', '1;'), ('assign y = a;', 1, 'y', 'a'),
                  ('for (int i = 0; i <= 3; i++) begin', 1, '3', '99999999')]
        for args in cases:
            with self.subTest(case=args), self.assertRaises(a.HarnessError):
                self.change(*args)

    def test_no_statements_calls_directives_comments_or_noops(self):
        for after in ('a & b', 'a&b', '((a & b))', 'a&(b)', 'a /* c */ | b', 'a | b //', 'b\n', 'a\rb',
                      'a; force y = 0', 'a; initial $finish', '$system("cmd")', 'b; $display(0)',
                      '\x60include', 'a()', 'tb.a', 'a++', 'a = 1', 'a &', '(a', '?', 'unknown', "1'bx",
                      'a; assign y = b', 'a #2', 'a @b', 'a\\b', 'a\x00', 'a; endmodule', 'a ? b', ' '):
            with self.subTest(after=after), self.assertRaises(a.HarnessError):
                self.change(SOURCE, 2, 'a & b', after)
        # A boundary comment could swallow other source statements.
        with self.assertRaises(a.HarnessError):
            self.change('assign y = a/b;', 1, 'b', '*a')


class MutantPlanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.block = Path(tmp.name)
        self.store = a.Store(self.block)
        self.state = dict(epoch=0, flow='collab', artifacts={}, tasks={}, baseline=dict(hash='original'))
        self.put(RTL, SOURCE)
        self.put(TB, 'module tb; endmodule')
        self.put(plan.VCS, dict(top='tb', sources=['design/*.sv', 'verification/tb.sv'], dut_modules=['dut']))
        self.put('contracts/criteria.json', dict(scenarios=[
            dict(id='base', requirement_id='SPEC-1', mutation=True),
            dict(id='extra', requirement_id='SPEC-1', mutation=False)]))
        self.put('contracts/scenario-map.json', dict(scenarios=[
            dict(id='base', check_id='AND'), dict(id='extra', check_id='BOTH')]))
        self.put('contracts/acceptance.json', dict(requirements=[dict(id='SPEC-1', checks=['AND', 'BOTH'])]))
        self.probe = dict(id='P1', scenario_id='extra', requirement_id='SPEC-1', check_ids=['BOTH'])
        self.put('feedback/probes.json', dict(probes=[self.probe]))
        self.task = dict(id='3.mutants', attempt=2, kind='agent', deps=[],
                         sources=['contracts:*', 'feedback:*', 'engineering:*'])
        self.base = dict(id='M001', scenario_id='base', requirement_id='SPEC-1', check_id='AND', path=RTL,
                         line=2, before='a & b', after='a | b', fault='a=1,b=0 时 y 应为 0 却变成 1', probe_id=None)
        self.extra = dict(self.base, id='M002', scenario_id='extra', check_id='BOTH', after='a ^ b',
                          fault='同时有效时 y 应为 1 却为 0', probe_id='P1')

    def put(self, name, value):
        raw = value if isinstance(value, str) else a.canonical(value)
        self.state['artifacts'][name] = dict(sha256=self.store.put(raw))

    def report(self, *mutants):
        self.task['basis_hash'] = a.task_basis(self.state, self.task)
        return dict(task_id=self.task['id'], attempt=2, basis_hash=self.task['basis_hash'], mutants=list(mutants))

    def check(self, value):
        plan.validate(self.block, self.state, self.task, value)

    def test_required_plus_additional_with_or_without_same_scenario(self):
        self.check(self.report(self.base, self.extra))
        self.put('feedback/probes.json', dict(probes=[dict(self.probe, scenario_id='base', check_ids=['AND'])]))
        self.check(self.report(self.base, dict(self.extra, scenario_id='base', check_id='AND')))
        self.put('feedback/probes.json', dict(probes=[]))
        self.check(self.report(self.base))

    def test_invalid_binding_and_scope(self):
        report = self.report(self.base, self.extra)
        for update in (dict(task_id='3.2'), dict(attempt=1), dict(basis_hash='0'*64), dict(command='true'),
                       dict(mutants=[]), dict(mutants=[self.base]), dict(mutants=[self.extra]),
                       dict(mutants=[self.base, self.extra, dict(self.extra, id='M003')])):
            with self.subTest(update=update), self.assertRaises(a.HarnessError):
                self.check(dict(report, **update))
        self.put(TB, 'module tb; initial $finish; endmodule')
        with self.assertRaises(a.HarnessError):
            self.check(report)

    def test_reject_duplicate_or_misassigned_and_untrusted_edits(self):
        for update in (dict(id='M001'), dict(scenario_id='base'), dict(probe_id=None), dict(probe_id='P2'),
                       dict(check_id='AND'), dict(requirement_id='SPEC-2'), dict(fault=' '), dict(path=TB),
                       dict(path=RTL + '.py'), dict(path='engineering/design/../verification/tb.sv'),
                       dict(path='engineering/design/fake.sv'), dict(line=3), dict(before='other'),
                       dict(after='a|b'), dict(before='&', after='|'), dict(after='(a | b)'), dict(command='run')):
            with self.subTest(update=update), self.assertRaises(a.HarnessError):
                self.check(self.report(self.base, dict(self.extra, **update)))

    def test_probes_and_build_must_match_upstream_sources(self):
        for update in (dict(scenario_id='other'), dict(requirement_id='SPEC-2'), dict(check_ids=['AND'])):
            self.put('feedback/probes.json', dict(probes=[dict(self.probe, **update)]))
            with self.subTest(update=update), self.assertRaises(a.HarnessError):
                self.check(self.report(self.base, self.extra))
        self.put('feedback/probes.json', dict(probes=[]))
        self.put(plan.VCS, dict(sources=['design/unrelated.sv', 'verification/tb.sv']))
        with self.assertRaises(a.HarnessError):
            self.check(self.report(self.base))

    def test_locked_edits_keep_all_fields_on_retry(self):
        self.put(plan.LOCKED, dict(mutants=[self.extra]))
        self.check(self.report(self.extra, self.base))
        for edit in (dict(id='M003'), dict(fault='改动描述'), dict(after='a')):
            with self.subTest(edit=edit), self.assertRaises(a.HarnessError):
                self.check(self.report(self.base, dict(self.extra, **edit)))
