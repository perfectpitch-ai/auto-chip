# VCS 与 URG 适配器

适用于能直接用 Verilog / SystemVerilog 源码编译、由一个 Testbench 顶层驱动的小型 Block。默认每次回归使用一个配置、一颗随机种子。声明回归矩阵后，调度器按配置和种子拆分作业。支持多个独立检查和多次自检。部署环境需提供 Python 3.9+、`vlogan`、`vcs`、`urg`、相应编译工具与许可证。适配器不安装 EDA 软件或申请许可证。

`check_synthesis` 可单独绑定[可拆卸 DC 插件](../../docs/architecture.md#启用-dc)。该包独立使用 `/job/plugin/` 入口，VCS 和 URG 沿用以下配置。

## 发布前的单侧编译

四个基础工具均启用内置 VCS 适配器时，设计与验证作者在首次交付和返修中各自运行 `python3 /input/vcs_check.py`。框架在独立 EDA 环境中对本侧快照运行 `vlogan -full64 -sverilog`。设计按文件名排序，验证按 `vcs.json` 中的验证文件顺序，不需要对方工程。每次任务最多编译两个版本，作者可在当前会话集中修正一次。仅讨论的 `ready=false` 和 `BLOCKED` 不触发强制检查。

放行前按实际提交的源码、清单、角色与任务基线核对结果。漏检或内容变化时，框架在剩余额度内补检。编译报错、许可证异常、缺少证据或额度耗尽均不放行。每侧作业与回执保存在 `workspaces/eda/<run_id>/<task>-a<attempt>/vlogan-*/`，私有日志在 `state/jobs/eda/`。单侧分析不展开跨侧层次，也不运行 simv。端口连接、参数适配和运行时错误仍由汇合后的 3.3 和 3.4 检查。

## 工程输入

验证侧提交 `engineering/verification/vcs.json`。文件按 `sources` 的顺序编译，路径相对 `engineering/`。以下示例对应[两位计数器](../../examples/fastone_counter/)。

```json
{
  "top": "tb",
  "sources": ["design/counter.sv", "verification/tb.sv"],
  "dut_modules": ["counter"],
  "seed": 1,
  "config": "default"
}
```

- `top` 和 `sources` 必填，设计、验证两侧都要列出源文件。只接收普通 `.v` 和 `.sv` 文件。编译目录里的 `src_0000.sv`、`src_0001.sv` 等依次对应清单中的文件。
- 显式列出文件时，`dut_modules` 可选。配置后，适配器生成 `coverage.hier`，用 `-module` 排除 Testbench 顶层，再用 `+module` 加入所列 DUT 模块。省略或留空会使用 VCS 默认统计范围，可能包含验证代码。工程评审应核对 DUT 范围。
- 单配置下 `seed` 默认为 1，须为正的 31 位整数。`config` 默认为 `default`，须与验收矩阵两条覆盖目标一致。它标识本次已选定的工程配置，不会自动展开参数组合。

汇合后适配器只调用固定参数形式的 `vcs`、本次生成的 `./simv` 和 `urg`。清单不接受命令、额外编译参数、脚本、Makefile、文件列表、链接或越界路径。本版要求独立 HDL 文件，不支持 include、宏定义、DPI、`$system` 和 `$fopen` 等。静态过滤只能提前发现部分不支持的内容。处理不可信设计时，仍需隔离的 EDA 环境、受控的 PATH 与网络出口、只读源工程和资源限制。

### 设计和验证独立编写时的多文件 RTL

按 LE-035，每个自研模块写入 `engineering/design/<模块名>.sv`。验证侧只需知道 DUT 顶层名称，就能在清单中用固定标记 `design/*.sv` 引用本轮完整设计。假设顶层名为 `counter`，清单可以写成

```json
{"top":"tb","sources":["design/*.sv","verification/tb.sv"],"dut_modules":["counter"]}
```

适配器将标记替换为冻结设计目录中按文件名排序的全部模块文件。标记只允许出现一次，不能与显式设计文件混用。适配器不调用 Shell 展开路径，也不接受其他通配符。该模式要求模块源文件直接放在设计目录下，文件基本名为普通模块标识符。目录内还可存放普通 `.md` 和 `.json` 文件，它们不参加编译。含子目录、链接或其他文件时拒绝运行。需要特定编译顺序的工程可以继续使用显式清单。

`dut_modules` 首项须为实际 DUT 顶层，并有同名源文件。适配器按文件基本名补齐其余设计模块的覆盖范围，拒绝与任一测试顶层重名。源码中的模块名与文件名是否一致仍由设计和评审 Agent 核对。所有展开文件均经过常规源码检查并计入工程摘要。静态接口检查和独立变异评估沿用同一份展开规则。

## 可选的配置与种子矩阵

在 `contracts/acceptance.json` 中增加下列字段即可要求三次仿真。省略时沿用清单里的单配置、单种子和原有 TB 输出格式。

```json
{
  "regression_matrix": [
    {"config": "default", "seeds": [1, 2]},
    {"config": "wide", "seeds": [7]}
  ]
}
```

配置名不得重复。每个配置至少指定一颗种子，取值范围为 1 到 2147483647，同一配置下不得重复。每个配置还须有一对独立编号的 `code`、`functional` 覆盖目标，两个目标的 `config` 均指向这个配置。每个组合必须独立通过全部 `required_checks` 和本配置的两个覆盖门槛。覆盖结果分别记录，修复进展取各目标最低值，未测记缺证。构建、三类自检和额外静态检查各执行一轮。

多配置时在 `vcs.json` 增加 `"config_tops": {"default": "tb", "wide": "tb_wide"}`。默认配置映射到原 `top`，其余配置各自映射到清单内不同的 TB 顶层。由顶层封装实际 DUT 参数。适配器按配置编译所选顶层，并逐次传入 `+ntb_random_seed`、`+HARNESS_SEED` 和 `+HARNESS_CONFIG`。TB 必须通过 `$value$plusargs("HARNESS_SEED=%d", seed)` 读取实际种子，并用它初始化自定义激励发生器。3.3 自检仍使用清单默认设置。

在 `simulate` 模式下，矩阵额外要求一行运行标记和逐次采样的实际 DUT 输入。以下片段展示 default 配置的 seed 2，普通检查与结束行见下一节。

```text
HARNESS_RUN default 2
HARNESS_STIMULUS 0021
HARNESS_STIMULUS 00be
```

采样时将输入按固定顺序和位宽打包为纯十六进制，每次一行。输入中不要拼入种子、配置标签、时戳、样本序号或预期输出。适配器只按样本先后计算 SHA-256，统一小写并去前导零，全零保留一个 0，每个样本末尾一个换行。3.5 和交付时从 `vcs/simulate.log` 重算摘要。同一配置换种子后出现重复输入序列时记为证据不足。评审仍需核实各顶层的参数绑定、TB 采样点及输入来源。

自定义适配器按 `job.json` 顶层的 `config`、`seed` 执行并在每份仿真、覆盖结果中回填两者。另在仿真结果提供 `stimulus_log` 相对路径和 `stimulus_sha256`，原始采样行使用相同格式。按组合保留 `job.json`、`result.json` 和所有引用的原始证据。通过调度器追加种子时，新作业会标明 `additional_seed: true`，验收时还须与该配置已批准的追加种子清单一致。

## 任务和证据

四个工具的命令均可写为 `["python3", "/adapters/vcs_adapter.py"]`。工具驱动通过 `HARNESS_JOB`、`HARNESS_SOURCE` 和 `HARNESS_RESULT` 指定作业 JSON、冻结工程目录和本次结果路径。也可传 `--tool`、`--job`、`--result`，工具名须与作业一致。每个任务使用独立的新工作目录。运行顺序如下。

| 作业 | 动作 | 验收依据 |
| --- | --- | --- |
| `build` | 编译并展开指定顶层 | 进程成功、无已识别的错误诊断、日志非空、生成可执行的 `simv`。此步不验证事务语义 |
| `verification_selftest` | 独立编译，逐项执行 `required_selftests` | 正向无误报，反向和端到端用例按顺序记录实际注错与预期 checker 的检出 |
| `simulate` | 重编并开启覆盖率，执行回归 | 每个 `required_checks` ID 恰好出现一次且通过，仿真完成，VDB 实际更新 |
| `coverage` | 只读使用本轮模拟输出，执行 URG | `Total Coverage Summary` 中 `LINE` 与 `GROUP` 实测值分别对应代码行覆盖率和功能覆盖率 |

`required_tools` 里 `simulate` 须排在 `coverage` 前。将同一次回归、同配置和同种子的 `simulate` 工作目录只读挂载到 `/upstream/simulate`，或由部署方设置 `HARNESS_SIMULATE_WORK` 指向等价目录。适配器先核对源工程指纹、清单和 HDL 内容、验收矩阵、执行记录、日志、结果与 `vcs/simv.vdb` 内容哈希，缺失或变更时停止。手工重放时先重跑模拟，再把新工作目录交给覆盖率任务。保存日志与哈希并不等于保存完整 VDB。

## Testbench 如何回报

用 `$value$plusargs("HARNESS_MODE=%s", mode)` 取模式。自检另外读取 `HARNESS_SELFTEST=%s`，值为本项自检 ID。每个标记单独占一行，普通调试信息可另外输出。只有完成本次模式的全部检查后，才打印 `HARNESS_DONE <模式>`。

| 模式 | 必须依次出现的标记，示例中省略最后的完成行 |
| --- | --- |
| `simulate` | 每个检查打印一次 `HARNESS_CHECK COUNT-1 PASS` 或 `HARNESS_CHECK COUNT-1 FAIL`，将 COUNT-1 替换为实际 ID |
| `positive` | `HARNESS_CHECK COUNT-2 PASS` |
| `negative` | `HARNESS_INJECT SAMPLE`，然后 `HARNESS_DETECTED COUNT-2` |
| `end_to_end` | `HARNESS_INJECT DROP`，然后 `HARNESS_DETECTED COUNT-2` |

启用严格必验基线时，每个仿真组合还须为每一对条款和检查输出一行 `HARNESS_WITNESS <requirement_id> <check_id> <positive_count>`。例如 `HARNESS_WITNESS SPEC-001 COUNT-1 17` 表示在该条款要求的场景中实际激活并完成判定 17 次。相同检查服务多个条款时各自计数，禁止用总执行次数替代。计数由 TB 自报，评审须核对计数条件、检查逻辑及采样。无有效采样要报告缺证，不能填写 1 占位。未启用严格基线时该行可选。它不会替代 `HARNESS_CHECK`，也不参与激励摘要。

示例中 `COUNT-2` 为矩阵指定的 `expected_checker`。在真正改变采样值或 DUT 输入时打印注错标记，在检查器发现预期差异时打印检出标记。其他异常应使仿真失败。适配器会核对 ID、顺序、完成标记、进程状态和已知错误诊断。标记由 Testbench 生成，仍需评审激励、参考值和注错逻辑。

每个工具在 `vcs/commands.json` 保存实际参数、日志名和退出码。URG 原始摘要在 `vcs/urgReport/dashboard.txt`。每个配置只接受一组 `code` 与 `functional` 目标，`SCORE` 不代替行覆盖率。缺少统计列或读到 `--` 时无法验收。低于阈值时保留实测值并返回 `FAIL`。仿真源、验收口径或证据不一致时须检查原始记录并重跑对应阶段。

## 执行异常

保留 `status`、原始 `reason`、日志和退出码。失败时使用 `error_kind`，由 3.5 判定后续动作。

| 类别 | 判定依据和处理 |
| --- | --- |
| `NOT_RUN`、`BLOCKED` | 缺少必跑作业，或运行条件未满足。前置编译失败导致的未执行项跟随前置原因处理 |
| `TIMEOUT`、`LICENSE_ERROR`、`TOOL_ERROR` | 超时、已识别的许可故障、工具崩溃或无法归因的非零退出。补证或转人工，不消耗 RTL 修复次数 |
| `INVALID_EVIDENCE`、`INSUFFICIENT_EVIDENCE` | 结果与证据不符、日志不完整、缺少必验项或激励重复。补证前不可放行 |
| `COMPILE_ERROR` | 编译器给出源文件相关错误。评审结合原始日志判断设计、验证或接口责任 |
| `BEHAVIOR_FAILURE`、`COVERAGE_FAILURE` | 检查或自检明确失败、覆盖值低于门槛。保留检查对象和实测值交给评审 |
