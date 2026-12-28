# hierarchical 大模块拆分与集成

把一份顶层 SPEC 拆成一层能独立验收的 RTL 子模块。规划 Agent 负责划分边界、写接口约定和分配条款。各模块可以使用不同的开发流程。全部验收通过后，顶层才开始集成，验证人员从外部端口检查完整行为。

适合有清晰接口的多模块设计。若只是一个小状态机，或各部分只有在共享内部状态时才能验证，直接选单模块流程更合适。参见[流程图和分工示例](flow-atlas.md#hierarchical)。

## 从一份 SPEC 开始

在仓库根目录查看流程并初始化一个新 Block。

```sh
python3 -B framework/harness.py workflows --flow hierarchical
python3 -B framework/harness.py init --block blocks/dma_top --name dma_top --flow hierarchical
```

将需求写入 `blocks/dma_top/inputs/BlockSPEC.md`，写明外部端口、时序、复位、流控、异常和可观察的结果。给必验行为加上可引用的编号，例如 `SPEC-001`。若已启用并批准条款范围，按批准范围中的 SPEC 条款拆分。按[使用指南](../GUIDE.md)配置父 Block 的 Agent、评审模型与工具，在 `config/project.yaml` 中填写 `max_agent_calls` 和 `max_storage_bytes` 两项正整数预算。无需手工建子工程。

初次使用可以直接让规划 Agent 选流程。已有明确分工时，在父 Block 现有的 `config/workflow.yaml` 中保留其他配置，按实际 RTL 模块名增加 `unit_flows`。下面的名称仅用于示例。

```yaml
flow: hierarchical
unit_flows:
  dma_arb: classic
  dma_fifo: collab
  dma_ctrl: infinity
```

固定的模块必须出现在拆分计划里，计划不能改写其流程。未固定的模块采用计划的 `units[].flow`，两处都没指定时使用[内置流程](../framework/workflows/hierarchical.yaml)的默认值 `collab`。可以只固定部分模块。子模块不能再选 `hierarchical` 或专项流程。

| 子流程 | 适用场景 | 验收要求 |
|---|---|---|
| `classic` | 例如仲裁器，先明确抢占、延迟和公平性 | 设计与验证先对齐方案，经三席评审再实现、回归和评审结果 |
| `collab` | 例如接口稳定的 FIFO | 双方协作、同步、回归、独立功能点审查。分层内的协作与顶层集成省略独立运行时默认的 GPT 方案和出口评审 |
| `infinity` | 例如需要根据实测结果调整验证策略的控制器 | 保留动态规划、两次 GPT 评审、编译或 lint、变异验证，以及每组配置和种子的代码与功能覆盖率双 100% |

`infinity` 需要明确配置 GPT 评审模型及内置 VCS 仿真适配器。若同时使用 `classic` 和 `infinity`，配置三个不同的评审模型，其中至少一个是 GPT。单独使用 `classic` 且配置了 `reviewer_models` 时同样需要三个不同的模型。详见[评审路由](reviewer-routing.md)和 [Infinity 配置](../GUIDE.md#infinity)。`--assured` 仅用于独立的 `classic`。

## 先验收子模块，再启动顶层

```sh
python3 -B framework/harness.py doctor --block blocks/dma_top
python3 -B framework/harness.py run --block blocks/dma_top --until-stage 2 --max-steps 100
python3 -B framework/harness.py status --block blocks/dma_top
```

1. `doctor` 检查父级配置和已指定模块的配置。运行时还会检查拆分计划实际选用的流程。缺少必需的评审或工具时会停止并说明原因，不会自动换成要求较低的流程。
2. `2.split` 生成并校验 `contracts/module-plan.json`。顶层和子模块名称必须互异，所有必验条款都要分配给子模块或顶层，至少要有一个端到端黑盒场景。每个子模块收到自己的局部 SPEC 和接口约定。
3. `2.units` 按父级预算并发推进子模块。各模块有独立工作区、审查记录和交付版本。多模块的执行步数和 Agent 调用计入父级预算。若只是本次步数用完，继续执行带 `--until-stage 2` 的命令即可。
4. 看到 `2.units` 为 `DONE` 后，所有模块的通过凭据和 RTL 版本已经固定。去掉阶段限制继续集成。

```sh
python3 -B framework/harness.py run --block blocks/dma_top --max-steps 100
```

顶层设计侧按计划例化已批准的子模块。顶层验证侧依据原始需求从外部端口激励和判定，不接收子模块 RTL 和拆分计划。最终验收会核对实际合入的 RTL、子模块批准记录、顶层场景对应的检查和审查结果。

## 出现问题时

- 顶层连线或顶层 TB 的错误留在集成阶段修复。子模块内部问题可回派责任模块，修复后重新验收并增加版本号，再跑顶层验证。其他已通过的模块保留原版本。
- `classic` 和 `infinity` 的内部修改必须回派原作者，分别重新走方案评审或动态规划及验收。`collab` 的局部 RTL 问题也允许集成侧提交受限补丁，仍要重新验证并审查。
- 当父级在 `2.units` 等待且指定模块处于 `PAUSED` 或 `NEEDS_HUMAN` 时，从父 Block 恢复。下面演示外部故障已排除、原任务可以重试的情形。

```sh
python3 -B framework/harness.py resume --block blocks/dma_top --unit dma_arb --retry --resolution "已恢复执行环境，重试原任务"
python3 -B framework/harness.py run --block blocks/dma_top --max-steps 100
```

输入或配置变更需要在父级重新确认基线。旧版分层运行可以在监控中只读查看，继续旧运行请使用原发布目录。

## 核对交付

父级交付位于 `delivery/<run_id>/`。先看 `acceptance.json` 的 `acceptance_status`。`COMPLETE` 表示执行结束，验收通过还须看到 `PASS`。

| 交付文件 | 可核对的信息 |
|---|---|
| `interface/module-plan.json` | 拆分计划、端口约定、条款分工与顶层场景 |
| `documents/分层集成报告.md` | 子模块流程、版本、结论、场景覆盖、问题去向和修复依据 |
| `modules/<模块名>/approval.json` | 该模块所用流程和对应的通过凭据 |
| `integration/modules.json` | 模块快照、批准记录与合入 RTL 的对应关系 |

每个子模块的历次交付保存在 `units/<父运行 ID>/e<基线编号>/<模块名>/delivery/<子运行 ID>/r<版本号>/` 下。

## 离线演示

[三模块示例](../framework/tests/test_hierarchy_entry.py)模拟一个带输出屏蔽的握手计数器。场景先施加反压，再屏蔽输出并完成一次握手，解除屏蔽的第一拍应当看到计数值 1。集成报告中有两次返修。

| 轮次 | 发现的问题 | 修复范围 |
|---|---|---|
| 1 | `valid=1` 且 `ready=0` 时误计数 | 回派给 `counter`，重新验收后从第 1 版升到第 2 版 |
| 2 | 顶层 TB 晚一拍才比较，漏掉解除屏蔽的延迟错误 | 只修复顶层验证，三个子模块都保留当前版本 |

最终合入 `counter` 的第 2 版（`collab`）、`handshake` 的第 1 版（`classic`）和 `mask` 的第 1 版（`infinity`）。[混合流程测试](../framework/tests/test_hierarchy_mixed.py)另覆盖 `classic` 和 `infinity` 分别接收回派的情形。

```sh
python3 -B -m unittest discover -s framework/tests -p 'test_hier*.py' -v
```

演示使用真实的调度、恢复、审批和交付代码，角色回复与 EDA 结果均为合成数据。运行这些测试不需要模型或 EDA 许可证。
