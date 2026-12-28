"""分层流程离线演示。角色提交和 EDA 结果均为合成数据，调度、收件、审查及冻结走真实框架。"""
from pathlib import Path
from threading import Lock

from test_harness import SyntheticBackend, acceptance_spec
from infinity_demo import Backend as InfinityBackend
from capabilities import artifacts as a
from capabilities.review import collab_audit
from capabilities.verification import hierarchy_integration as integration, hierarchy_plan


SPEC = 'SPEC-001 上升沿同步低有效复位，valid 和 ready 同时为高时 8 位计数加一并自然回卷，否则保持。mask_en 为高时输出为零，解除屏蔽后显示计数，屏蔽期间计数继续。\n'
SCENARIO = '先施加反压，随后屏蔽输出并完成一次握手，解除屏蔽首拍应立即显示累计值 1。'
PLAN = dict(top='dut', integration_requirements=['SPEC-001'], scenarios=[SCENARIO], units=[
    dict(id='counter', requirements=['SPEC-001'], summary='握手时计数，停顿时保持。输出屏蔽由顶层验证。',
         interface='输入 clk、rst_n、valid、ready 均为 1 位。上升沿同步低有效复位，输出 count[7:0]。'),
    dict(id='mask', requirements=['SPEC-001'], summary='组合屏蔽。持续计数由顶层验证。',
         interface='输入 count[7:0]、mask_en。mask_en 为高时输出 value[7:0] 为零，否则透传。')])


def rtl(name, repaired):
    if name == 'counter':
        enable = 'valid && ready' if repaired else 'valid'
        return f"""module counter(input logic clk, rst_n, valid, ready, output logic [7:0] count);
  always_ff @(posedge clk)
    if (!rst_n) count <= '0;
    else if ({enable}) count <= count + 1'b1;
endmodule
"""
    if name == 'mask':
        return """module mask(input logic [7:0] count, input logic mask_en, output logic [7:0] value);
  assign value = mask_en ? '0 : count;
endmodule
"""
    return """module dut(input logic clk, rst_n, valid, ready, mask_en, output logic [7:0] value);
  logic [7:0] count;
  counter u_counter(.clk(clk), .rst_n(rst_n), .valid(valid), .ready(ready), .count(count));
  mask u_mask(.count(count), .mask_en(mask_en), .value(value));
endmodule
"""


def bench(name, repaired, reviewed):
    if name == 'mask':
        return """module tb;
  logic [7:0] count, value;
  logic mask_en;
  mask u_dut (.*);
  initial begin
    count = 7; mask_en = 1; #1; assert (value == 0);
    mask_en = 0; #1; assert (value == 7); $finish;
  end
endmodule
"""
    if name == 'counter':
        backpressure = 'ready = 0; @(negedge clk); ready = 1;' if repaired else 'ready = 1;'
        return f"""module tb;
  logic clk = 0, rst_n = 0, valid = 0, ready = 0;
  logic [7:0] count;
  counter u_dut (.*);
  always #5 clk = !clk;
  initial begin
    @(negedge clk); rst_n = 1; valid = 1; {backpressure}
    @(negedge clk); assert (count == 1); $finish;
  end
endmodule
"""
    checker = 'assert (value == 1);' if reviewed else '// 此拍尚未比较解除屏蔽后的值'
    return f"""module tb;
  logic clk = 0, rst_n = 0, valid = 0, ready = 0, mask_en = 0;
  logic [7:0] value;
  dut u_dut (.*);
  always #5 clk = !clk;
  initial begin
    @(negedge clk); rst_n = 1; valid = 1;
    @(negedge clk); assert (value == 0); ready = 1; mask_en = 1;
    @(negedge clk); assert (value == 0); valid = 0; mask_en = 0;
    #1; {checker}
    @(negedge clk); assert (value == 1); $finish;
  end
endmodule
"""


def audit(inputs, module):
    report = SyntheticBackend._spec_audit(inputs)
    point, = report['points']
    tb = 'engineering/verification/dut.sv'
    point.update(rtl_ref='engineering/design/'+module+'.sv#L'+{'counter':'4', 'mask':'2', 'dut':'4'}[module])
    if module != 'dut':
        counter = module == 'counter'
        source = 'sources/BlockSPEC.md'
        line = next(i for i, text in enumerate((inputs/source).read_text().splitlines(), 1)
                    if text.startswith('> L') and 'SPEC-001' in text)
        point.update(spec_ref=source+'#L'+str(line), behavior='握手时计数' if counter else '屏蔽与透传',
                     stimulus_ref=tb+('#L7' if counter else '#L6'), tb_ref=tb+('#L8' if counter else '#L7'))
        return report
    checked = '#1; assert (value == 1);' in (inputs/tb).read_text()
    point.update(behavior='解除屏蔽首拍即可观察到屏蔽期间的计数', stimulus_ref=tb+'#L9',
                 tb_ref=tb+('#L10' if checked else '#L11'), suggested_side='verification',
                 reason='已在解除屏蔽当拍比较。' if checked else '只在下一拍比较，漏检解除屏蔽延迟。')
    if not checked:
        point['verdict'] = report['verdict'] = 'FAIL'
    return report


class _Run(SyntheticBackend):
    def __init__(self, module):
        super().__init__(fail_rounds=1 if module == 'dut' else 0)
        self.module = module

    def agent(self, block, framework, state, task):
        key = task['id']
        if key == '1':
            return super().agent(block, framework, state, task)
        self.agent_calls.append(key)
        base, out = a.prepare(block, framework, state, task)
        inputs = base/'input'
        module = self.module
        packet = dict(task_id=key, role_id=task['role'], attempt=task['attempt'], basis_hash=task['basis_hash'],
                      status='COMPLETE', review=None, artifacts=[], notes='分层调度合成示例，未运行真实电路。')

        def emit(name, value):
            kind = {'docs':'document', 'engineering':'engineering'}.get(name.split('/')[0], 'contract')
            a.atomic_write(out/name, value if isinstance(value, str) else a.canonical(value))
            packet['artifacts'].append(dict(name=name, path=name, kind=kind))

        if key == '2.split':
            emit(hierarchy_plan.PLAN, PLAN)
        elif key in ('3.1', '3.2'):
            design = key == '3.1'
            repaired = state.get('unit_context', {}).get('revision', 1) > 1
            batch = inputs/'feedback/batch.json'
            reviewed = batch.is_file() and a.read_json(batch).get('origin') == 'audit'
            actions = self._collab_actions(base, task)
            for action in actions:
                if action['action'] == 'fix':
                    action['reason'] = ('补上解除屏蔽当拍比较。' if reviewed else '接入已复验的计数子模块。')
            emit('contracts/'+task['role_base']+'-sync.json', dict(message='核对完成，提交复验。', ready=True, actions=actions))
            title = '详细设计方案' if design else '验证方案'
            headings = a.read_json(framework/'templates/sections.json')[title]
            description = SCENARIO if module == 'dut' else next(u['summary'] for u in PLAN['units'] if u['id'] == module)
            emit('docs/'+title+'.md', a.render(title, {h:'SPEC-001 合成示例。'+description for h in headings}))
            if design:
                emit('engineering/design/'+module+'.sv', rtl(module, repaired))
            else:
                emit('engineering/verification/dut.sv', bench(module, repaired, reviewed))
                emit('engineering/verification/vcs.json', dict(top='tb', dut_modules=[module],
                     sources=['design/*.sv', 'verification/dut.sv']))
                emit('contracts/acceptance.json', acceptance_spec({'spec'}))
                if module == 'dut':
                    emit(integration.TESTS, dict(scenarios=[dict(index=1, checks=['CHK-001'])]))
        elif key == '3.5.debug':
            reason = 'valid=1 且 ready=0 时误计数，需由 counter 复核握手逻辑和反压用例。'
            issue = dict(root_cause=reason, check_ids=['CHK-001'], suggested_side='design',
                         evidence_refs=['evidence/regression.json'])
            emit('contracts/debug-batch.json', dict(issues=[issue], deferred=[]))
            route = dict(target='CHK-001', route='module', unit='counter', difficulty='complex', reason=reason)
            emit(integration.ROUTING, dict(routes=[route], scenario_points=[]))
        elif key == collab_audit.TASK:
            report = audit(inputs, module)
            emit(collab_audit.REPORT, report)
            if module == 'dut':
                routes = [dict(target=p['id'], route='integration', unit='', difficulty='simple', reason=p['reason'])
                          for p in report['points'] if p['verdict'] == 'FAIL']
                emit(integration.ROUTING, dict(routes=routes, scenario_points=[dict(index=1, points=['POINT-001'])]))
        else:
            raise AssertionError(key)
        return packet, out


def _unit_artifacts(state, task, packet, out):
    """将已有 classic / Infinity 离线样例的 DUT 和引用替换为当前子模块。"""
    key = task['id']
    module = state['unit_context']['id']
    repaired = state['unit_context']['revision'] > 1
    counter = module == 'counter'
    design = 'engineering/design/' + module + '.sv'
    tb = 'engineering/verification/dut.sv'
    line, stimulus, checker = (4, 7, 8) if counter else (2, 6, 7)
    if key == '3.1':
        old = 'engineering/design/dut.sv'
        (out/old).rename(out/design)
        (out/design).write_text(rtl(module, repaired))
        for entry in packet['artifacts']:
            if entry['path'] == old:
                entry.update(path=design, name=design)
    elif key == '3.2':
        (out/tb).write_text(bench(module, repaired, False))
        path = out/'contracts/scenario-map.json'
        if path.exists():
            value = a.read_json(path)
            value['scenarios'][0].update(stimulus_ref=tb+'#L'+str(stimulus), checker_ref=tb+'#L'+str(checker))
            a.write_json(path, value)
    elif key == '2.criteria':
        path = out/'contracts/criteria.json'
        value = a.read_json(path)
        value['scenarios'][0].update(stimulus='valid=ready=1' if counter else 'mask_en=1',
                                     expected='count 加一' if counter else 'value=0')
        a.write_json(path, value)
    elif key == '3.mutants':
        path = out/'contracts/mutants.json'
        value = a.read_json(path)
        value['mutants'][0].update(path=design, line=line,
                                   before="count + 1'b1" if counter else 'mask_en',
                                   after='count' if counter else '!mask_en',
                                   fault='握手未计数' if counter else '屏蔽条件取反')
        a.write_json(path, value)
    elif key == collab_audit.TASK:
        a.write_json(out/collab_audit.REPORT, audit(out.parent/'input', module))
    elif key in ('3.plan.gpt', '3.exit.gpt'):
        name, = task['outputs']
        value = a.read_json(out/name)
        refs = {'engineering/design/dut.sv#L3': design+'#L'+str(line),
                tb+'#L4': tb+'#L'+str(stimulus)}
        value['evidence_refs'] = [refs.get(ref, ref) for ref in value['evidence_refs']]
        a.write_json(out/name, value)


class DemoBackend:
    """每个运行独立计数。子线回派接续原运行，不影响兄弟模块或顶层回归次数。"""
    def __init__(self, flows=None):
        self.runs = {}
        self.lock = Lock()
        self.flows = flows or {}

    def backend(self, block, state):
        key = (Path(block), state['run_id'])
        with self.lock:
            if key not in self.runs:
                module = state.get('unit_context', {}).get('id', 'dut')
                factory = {'classic': SyntheticBackend, 'infinity': InfinityBackend}.get(state['workflow_id'])
                backend = factory() if factory else _Run(module)
                backend.module = module
                self.runs[key] = backend
            return self.runs[key]

    def agent(self, block, framework, state, task):
        packet, out = self.backend(block, state).agent(block, framework, state, task)
        if task['id'] == '2.split' and self.flows:
            plan = a.read_json(out/hierarchy_plan.PLAN)
            for unit in plan['units']:
                if unit['id'] in self.flows:
                    unit['flow'] = self.flows[unit['id']]
            a.write_json(out/hierarchy_plan.PLAN, plan)
        elif state['workflow_id'] in ('classic', 'infinity'):
            _unit_artifacts(state, task, packet, out)
        return packet, out

    def eda(self, block, framework, state, task):
        return self.backend(block, state).eda(block, framework, state, task)
