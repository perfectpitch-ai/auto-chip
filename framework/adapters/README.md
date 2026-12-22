# VCS 与 URG 适配器

适用于能直接用 Verilog / SystemVerilog 源码编译、由一个 Testbench 顶层驱动的小型 Block。每次回归使用一个配置、一颗随机种子。支持多个独立检查和多次自检。部署环境需提供 Python 3.9+、`vcs`、`urg`、相应编译工具与许可证。适配器不安装 EDA 软件或申请许可证。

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
- `dut_modules` 可选。配置后，适配器生成 `coverage.hier`，用 `-module` 排除 Testbench 顶层，再用 `+module` 加入所列 DUT 模块。省略或留空会使用 VCS 默认统计范围，可能包含验证代码。工程评审应核对 DUT 范围。
- `seed` 默认为 1，须为正的 31 位整数。`config` 默认为 `default`，须与验收矩阵两条覆盖目标一致。它标识本次已选定的工程配置，不会自动展开参数组合。

适配器只调用固定参数形式的 `vcs`、本次生成的 `./simv` 和 `urg`。清单不接受命令、额外编译参数、脚本、Makefile、文件列表、链接或越界路径。本版要求独立 HDL 文件，不支持 include、宏定义、DPI、`$system` 和 `$fopen` 等。静态过滤只能提前发现部分不支持的内容。处理不可信设计时，仍需隔离的 EDA 环境、受控的 PATH 与网络出口、只读源工程和资源限制。

## 任务和证据

四个工具的命令均可写为 `["python3", "/adapters/vcs_adapter.py"]`。工具驱动通过 `HARNESS_JOB`、`HARNESS_SOURCE` 和 `HARNESS_RESULT` 指定作业 JSON、冻结工程目录和本次结果路径。也可传 `--tool`、`--job`、`--result`，工具名须与作业一致。每个任务使用独立的新工作目录。运行顺序如下。

| 作业 | 动作 | 验收依据 |
| --- | --- | --- |
| `build` | 编译并展开指定顶层 | 进程成功、无已识别的错误诊断、日志非空、生成可执行的 `simv`。此步不验证事务语义 |
| `verification_selftest` | 独立编译，逐项执行 `required_selftests` | 正向无误报，反向和端到端用例按顺序记录实际注错与预期 checker 的检出 |
| `simulate` | 重编并开启覆盖率，执行回归 | 每个 `required_checks` ID 恰好出现一次且通过，仿真完成，VDB 实际更新 |
| `coverage` | 只读使用本轮模拟输出，执行 URG | `Total Coverage Summary` 中 `LINE` 与 `GROUP` 实测值分别对应代码行覆盖率和功能覆盖率 |

`required_tools` 里 `simulate` 须排在 `coverage` 前。将同一次回归的 `simulate` 工作目录只读挂载到 `/upstream/simulate`，或由部署方设置 `HARNESS_SIMULATE_WORK` 指向等价目录。适配器先核对源工程指纹、清单和 HDL 内容、验收矩阵、执行记录、日志、结果与 `vcs/simv.vdb` 内容哈希，缺失或变更时停止。手工重放时先重跑模拟，再把新工作目录交给覆盖率任务。保存日志与哈希并不等于保存完整 VDB。

## Testbench 如何回报

用 `$value$plusargs("HARNESS_MODE=%s", mode)` 取模式。自检另外读取 `HARNESS_SELFTEST=%s`，值为本项自检 ID。每个标记单独占一行，普通调试信息可另外输出。只有完成本次模式的全部检查后，才打印 `HARNESS_DONE <模式>`。

| 模式 | 必须依次出现的标记，示例中省略最后的完成行 |
| --- | --- |
| `simulate` | 每个检查打印一次 `HARNESS_CHECK COUNT-1 PASS` 或 `HARNESS_CHECK COUNT-1 FAIL`，将 COUNT-1 替换为实际 ID |
| `positive` | `HARNESS_CHECK COUNT-2 PASS` |
| `negative` | `HARNESS_INJECT SAMPLE`，然后 `HARNESS_DETECTED COUNT-2` |
| `end_to_end` | `HARNESS_INJECT DROP`，然后 `HARNESS_DETECTED COUNT-2` |

示例中 `COUNT-2` 为矩阵指定的 `expected_checker`。在真正改变采样值或 DUT 输入时打印注错标记，在检查器发现预期差异时打印检出标记。其他异常应使仿真失败。适配器会核对 ID、顺序、完成标记、进程状态和已知错误诊断。标记由 Testbench 生成，仍需评审激励、参考值和注错逻辑。

每个工具在 `vcs/commands.json` 保存实际参数、日志名和退出码。URG 原始摘要在 `vcs/urgReport/dashboard.txt`。只接受一组 `code` 与 `functional` 目标，`SCORE` 不代替行覆盖率。缺少统计列或读到 `--` 时无法验收。低于阈值时保留实测值并返回 `FAIL`。仿真源、验收口径或证据不一致时须检查原始记录并重跑对应阶段。
