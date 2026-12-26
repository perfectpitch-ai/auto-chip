"""README 的离线演示。运行真实协作命令，仿真结果和工程均由 SyntheticBackend 生成。"""
import json
import subprocess
import sys
import time

from capabilities.artifacts import read_json, write_json
from test_harness import SyntheticBackend


class DemoBackend(SyntheticBackend):
    def __init__(self):
        super().__init__(fail_rounds=1, coverage_steps=[78, 100])

    def agent(self, block, framework, state, task):
        packet, out = super().agent(block, framework, state, task)
        if task['id'] in ('2.criteria', '3.mutants'):
            path = out/task['outputs'][0]
            value = read_json(path)
            if task['id'] == '2.criteria':
                value['scenarios'][0].update(stimulus='连续握手 256 次', expected='逐次递增且 255 后回卷')
            else:
                value['mutants'][0].update(line=7, before='count +', after='count -', fault='握手后误减一')
            write_json(path, value)
        if task['id'] == '3.2' and '2.criteria' in state['tasks']:
            path = out/'contracts/scenario-map.json'
            value = read_json(path)
            value['scenarios'][0].update(stimulus_ref='engineering/verification/dut.sv#L9',
                                         checker_ref='engineering/verification/dut.sv#L16')
            write_json(path, value)
        if task['id'] == '3.5.debug':
            path = out/'contracts/debug-batch.json'
            batch = read_json(path)
            batch['issues'][0]['root_cause'] = '复位解除后首拍已经握手，计数使能仍被前一拍复位值屏蔽，输出滞后一拍。'
            batch['issues'].append(dict(root_cause='激励未覆盖计数器回卷边界，代码覆盖率 78%，目标 90%。',
                                        check_ids=['COV-CODE'], evidence_refs=['evidence/regression.json'],
                                        suggested_side='verification'))
            write_json(path, batch)
        if task['id'] in ('3.1', '3.2'):
            self.example_sources(out, task['role_base'])
            self.collaborate(out, task['role_base'])
        return packet, out

    @staticmethod
    def example_sources(out, side):
        """给演示页面提供可回看的代码与方案位置。执行结果仍由合成后端生成。"""
        inputs = out.parent/'input'
        batch = inputs/'feedback/batch.json'
        repaired = batch.is_file()
        audited = repaired and read_json(batch).get('origin') == 'audit'
        path = out/'engineering'/side/'dut.sv'
        if side == 'design':
            plan = out/'docs/详细设计方案.md'
            description = '复位后首拍开始计数，无握手时保持，满 255 后再次握手回到 0。'
            if not audited:
                guard = '' if repaired else ' && enabled'
                path.write_text(f"""// Synthetic demo only
module dut(input logic clk, rst_n, valid, ready, output logic [7:0] count);
    logic enabled;
    always_ff @(posedge clk) begin
        enabled <= rst_n;
        if (!rst_n) count <= '0;
        else if (valid && ready{guard}) count <= count + 1'b1;
    end
endmodule
""")
        else:
            plan = out/'docs/验证方案.md'
            description = '激励覆盖首拍握手、无握手保持和满值回卷，更新后对照参考计数值。'
            condition = 'rst_n' if audited else 'rst_n && valid && ready'
            count = 256 if repaired else 8
            path.write_text(f"""// Synthetic demo only
module tb;
    logic clk = 0, rst_n = 0, valid = 0, ready = 1;
    logic [7:0] count, expected;
    dut u (.*);
    always #5 clk = !clk;
    initial begin
        @(negedge clk); rst_n = 1; valid = 1;
        repeat ({count}) @(negedge clk);
        ready = 0; repeat (2) @(negedge clk); $finish;
    end
    always @(posedge clk) begin
        if (!rst_n) expected = '0;
        else if (valid && ready) expected = expected + 1'b1;
        #1;
        if ({condition}) assert (count == expected);
    end
endmodule
""")
        lines = plan.read_text().splitlines()
        lines[4] = 'SPEC-001 ' + description
        plan.write_text('\n'.join(lines) + '\n')

    @staticmethod
    def _spec_audit(inputs):
        template, = SyntheticBackend._spec_audit(inputs)['points']
        tb = 'engineering/verification/dut.sv'
        covered = 'if (rst_n) assert (count == expected)' in (inputs/tb).read_text()
        template.update(rtl_ref='engineering/design/dut.sv#L7', tb_ref=tb+'#L16')
        handshake = dict(template, behavior='握手时计数，满值再次握手回卷至 0', stimulus_ref=tb+'#L9',
                         reason='合成示例已覆盖连续握手和计数器回卷。')
        hold = dict(template, id='POINT-002', behavior='无握手时计数保持不变', stimulus_ref=tb+'#L10',
                    verdict='PASS' if covered else 'FAIL', suggested_side='verification',
                    reason='已在无握手拍比较计数值。' if covered else
                           'TB 拉低了 ready，但比较条件仍要求 valid && ready，未检查保持行为。')
        return dict(verdict=hold['verdict'], points=[handshake, hold])

    @staticmethod
    def collaborate(out, side):
        def run(*args):
            cmd = [sys.executable, '-B', str(out.parent/'input/collab.py'), *map(str, args)]
            return json.loads(subprocess.check_output(cmd, timeout=15))

        def receive():
            deadline = time.monotonic() + 12
            view = run('show')
            while not any(e['side'] != side and e['op'] == 'send' and e['round'] == view['round']
                          for e in view['events']):
                if time.monotonic() > deadline:
                    raise RuntimeError('示例需要同时运行两位作者')
                view = run('wait', '--after', view['seq'], '--timeout', 1)

        name = out/'contracts'/(side + '-sync.json')
        reply = read_json(name)
        if not reply['actions']:
            if side == 'design':
                run('put', '复位释放', '复位解除后第一拍允许握手，计数器初值为 0。', '--version', 0)
                run('put', '采样时刻', '上升沿检查计数值。', '--version', 0)
                run('send', '已写入复位和握手约定。请确认检查器是在寄存器更新前还是更新后采样。')
                receive()
                run('confirm', '采样时刻', 2)
                run('confirm', '计数回卷', 1)
                reply['message'] = '已确认采样和回卷约定，设计方案与 RTL 已提交。'
            else:
                receive()
                run('confirm', '复位释放', 1)
                run('put', '采样时刻', '上升沿发生握手，待寄存器更新后比较当拍计数值。', '--version', 1)
                run('put', '计数回卷', '计数达到最大值后再接受一次有效握手，计数回到 0。', '--version', 0)
                run('send', '按当拍握手计算期望值，在寄存器更新后检查。我补充了回卷边界，请复核。')
                reply['message'] = '参考模型、正反例与端到端自检已完成。'
        elif len(reply['actions']) == 1:
            action, = reply['actions']
            if side == 'verification':
                run('claim', action['issue_id'])
                run('send', '复审前我会补齐无握手时的计数比较，保留原始期望。')
                receive()
                action['reason'] = '松开检查器的握手门控，复位结束后的每一拍都比较计数值。'
                reply['message'] = '已补查 ready 为低的两拍，提交复验。'
            else:
                receive()
                run('send', '已复核 RTL，无握手时计数保持。请同时检查这两拍的输出。')
                action['reason'] = '计数更新条件已包含握手，设计侧无需修改。'
                reply['message'] = '保持原有 RTL，等待重新仿真和独立复审。'
        else:
            first, second = reply['actions']
            if side == 'design':
                run('claim', first['issue_id'])
                run('send', '首拍计数问题由我修复。请保留原始反例，并补测连续握手回卷。')
                receive()
                second['reason'] = '现有回卷逻辑符合白板约定，等待补充边界激励。'
                reply['message'] = '已修复首拍使能并更新复位时序说明。'
            else:
                run('claim', second['issue_id'])
                receive()
                run('send', '已认领覆盖缺口。我会保留原检查器，追加最大计数值连续握手场景。')
                second['reason'] = '增加最大计数值连续握手场景，覆盖回卷分支。'
                reply['message'] = '保留失败场景，边界用例已补齐，两个问题可一起回归。'
        write_json(name, dict(reply, seen_seq=run('show')['seq']))
