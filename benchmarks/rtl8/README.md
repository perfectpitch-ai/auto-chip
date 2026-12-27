# RTL8 · Block Harness 独立测评

优先看**正式验收 PASS 且外测全过的题数**，再看验收放过的实际功能差异、验证环境漏检的故障，最后比较同等质量下的用量。RTL 分、交付 TB 检错分、Harness 验收是三个独立结果。

| 要回答的问题 | 入口 | 比较边界 |
|---|---|---|
| 相同 SPEC 下哪个框架版本或正式流程更好 | 本目录 `bench.py` | `classic` 和 `collab` 生成 Block，独立评分器核对端口行为 |
| 实现前测试、并行检查、独立批评或消融哪种分工更划算 | [专项工作流](../../framework/workflows/README.md)的 `harness.py case` 和 `compare` | `test-first`、`parallel`、`critic`、`ablation` 只收专项回执，没有 Block 签核 |
| 同一冻结工程的测试台能否发现指定错误 | [独立故障注入与交叉验证](../../docs/assurance.md#独立评估) | `framework/benchmark.py` 单独生成 `report.json`，原验收不变 |

## 题集和输入

| `--suite` | 题数 | 内容 |
|---|---:|---|
| `rtl8` | 8 | 默认，保留历史题面和向量 |
| `ppt5` | 5 | 公开扩展 09、10、12、13、14 |
| `public` | 13 | 公开全集，报告同时列出两组分数 |
| `ppt6` / `all` | 6 / 14 | 需要授权环境提供完整的本地扩展包和原始清单，缺包时停止 |

每题都有一份 `BlockSPEC.md`、参考实现和独立的 `case.py`。只把题面分发给参测 Agent。请把评分器、参考答案、故障、旧交付、成绩和本地授权资料放在 Agent 无法读取的目录。公开回归题可用于排查退步，评估泛化能力应另外使用保留集。

## 题库

| 级别 | 输入 | 参考实现 | 重点观察 | 默认比对拍数 |
|---|---|---|---|---:|
| L1 | [01 饱和加减](cases/01_sat_alu/BlockSPEC.md) | [RTL](cases/01_sat_alu/bench_sat_alu.sv) | 补码、精确端点、标志与使能，枚举 131,072 种运算 | 134,311 |
| L1 | [02 事件寄存器](cases/02_event_csr/BlockSPEC.md) | [RTL](cases/02_event_csr/bench_event_csr.sv) | 同位写 1 清除与硬件置位、屏蔽期间记录事件 | 3,186 |
| L2 | [03 四路仲裁](cases/03_rr_arb/BlockSPEC.md) | [RTL](cases/03_rr_arb/bench_rr_arb.sv) | 轮询起点、撤回请求、反压锁定、公平性 | 5,065 |
| L2 | [04 五项 FIFO](cases/04_fifo/BlockSPEC.md) | [RTL](cases/04_fifo/bench_fifo.sv) | 非二次幂回绕、满队同拍替换、清空竞争 | 4,957 |
| L3 | [05 定点乘加](cases/05_mac/BlockSPEC.md) | [RTL](cases/05_mac/bench_mac.sv) | 三级弹性流水、负数中点取偶、饱和、标签对齐 | 6,201 |
| L3 | [06 流式打包](cases/06_packet/BlockSPEC.md) | [RTL](cases/06_packet/bench_packet.sv) | 8 转 32 位、跨帧边界、部分字、尾字反压 | 7,692 |
| L4 | [07 双端口存储器](cases/07_banked_mem/BlockSPEC.md) | [RTL](cases/07_banked_mem/bench_banked_mem.sv) | 双银行争用、零掩码、逐字节写与固定读延迟 | 7,387 |
| L4 | [08 重排序缓冲区](cases/08_rob/BlockSPEC.md) | [RTL](cases/08_rob/bench_rob.sv) | 乱序完成、顺序退役、满队并发、过期标签、清空 | 11,431 |

原 8 题每级两题，全部单时钟。难度是预先按设计复杂度分组，实际区分度要由多轮 AI 成绩确认。涉及握手的题，请按各题约定区分沿前成交和沿后可见状态。

### PPTBench 扩展题

| 难度 | 中文题面 | 参考实现 | 上游来源和重点 | 默认样本数 |
|---|---|---|---|---:|
| L1 | [09 流式第二大值](extra/09_second/BlockSPEC.md) | [RTL](extra/09_second/opt_model.sv) | Pluto，重复最大值、无符号比较、同步清零 | 5,577 |
| L2 | [10 序列检测](extra/10_sequence/BlockSPEC.md) | [RTL](extra/10_sequence/sequence_detector.sv) | RTLLM，1001001 中的两次命中、异步复位 | 8,558 |
| L3 | [12 逐位除法器](extra/12_restoring/BlockSPEC.md) | [RTL](extra/12_restoring/restoring_div.sv) | ArchXBench，接收条件、忙时忽略、除零、完成沿 | 13,891 |
| L3 | [13 二维环形阵列](extra/13_torus/BlockSPEC.md) | [RTL](extra/13_torus/opt_model.sv) | Pluto，边与角回绕、同步演化和重装 | 1,258 |
| L4 | [14 Gshare](extra/14_gshare/BlockSPEC.md) | [RTL](extra/14_gshare/TopModule.sv) | VerilogEval，预测训练同址、计数器饱和、误判恢复 | 11,058 |


公开扩展按公开题的端口与参考行为改写题面，补充本地交付要求，另写参考 RTL、Python 模型和测试。每题单独编译，09 和 13 采用同名顶层。上游参考等级与本地难度相互独立，未声明等级记作 U。[公开回放清单](extra/public.json) 只列回放所需的公开文件摘要和判定规则。公开题集始终使用同一份清单，即使机器上同时安装了授权题包。

## 自检评分器

从 `benchmarks/rtl8` 运行。使用 Python 3.9+、Icarus Verilog 13.0 的 `iverilog` 和 `vvp`。框架和监控另需 PyYAML。`--lint` 可选，需安装 Verilator。每次指定新的空输出目录。

```sh
python3 -B -m unittest -v
python3 -B bench.py selftest --suite public --out /tmp/rtl-public
```

自检先比对参考 RTL，再逐一植入三个单故障。公开 13 题在默认种子下共 220,572 个样本，预设故障共 39 个。编译失败、超时、仿真未完成都不能计为检出。打开 `index.html` 查看首次差异。自检不调用模型。

可给 `selftest` 或 `score` 追加 `--ppt-root /path/to/authorized-checkout`。它按清单检查本机 `problems/` 下选定文件的 SHA-256，单列上游定向回放结果。第 14 题在 Icarus 中仅省略一个波形导出信号。未指定此参数时无需上游仓库。

## 对比两轮正式交付

`prepare` 先读取目标工作树的 `harness.py workflows`，只从 `run` 字段发现正式流程。尚无该命令的旧版本从 `init --help` 核对兼容流程。四种专项走独立入口。以下演示固定同一版框架，比较两条正式流程。

```sh
ROOT="$HOME/rtl8-runs"
READY="$HOME/auto-chip/blocks/ready"
python3 -B bench.py prepare "$ROOT/A" --flow classic --template "$READY"
python3 -B bench.py prepare "$ROOT/B" --flow collab --template "$READY"
```

省略 `--template` 时只初始化 Block 并放入题面。指定模板时复制 `agents.yaml`、`tools.yaml`、可能含密钥的私有 `cli.yaml`（兼容旧 `cli.json`）和四项资源预算。新目录保留目标版本的流程策略，新版 `collab` 默认由 GPT 单席分别审查方案和出口。旧任务、审批、隔离探针、范围和交付均不复制。仅在自己的受控目录使用模板，勿分享或提交运行目录。

对比代码版本时两轮用同一个 `--flow`，在对应的 `prepare`、`run` 命令上都加 `--harness /path/to/worktree/framework/harness.py`。固定模型、预算、配置和工具环境。按目标版本的部署说明配置新 Block 并完成所需的隔离探针。**下面的 `run` 会调用真实模型和已配置的 EDA 工具。**

```sh
python3 -B bench.py run "$ROOT/A" --only 01
python3 -B bench.py run "$ROOT/A"
python3 -B bench.py run "$ROOT/B"
```

脚本先检查所选题目共同的单 SPEC 输入、流程配置和未启动题的 `doctor` 结果，默认每题最多推进 100 步。已有检查点的题保留现场，需人工处理的题按框架流程单独处置。若 Base 已有运行却缺少状态导出，或运行身份不一致，停止派发。仅当所有选中题目都返回一致的 `COMPLETE` 和 `PASS` 才成功退出。`--only` 只用于准备和运行。

```sh
python3 -B bench.py score "$ROOT/A" --label "classic" --out "$ROOT/result-A"
python3 -B bench.py score "$ROOT/B" --label "collab" --out "$ROOT/result-B"
python3 -B bench.py compare "$ROOT/result-A" "$ROOT/result-B" --out "$ROOT/compare-AB"
```

使用公开 13 题时，在两轮 `prepare`、`run`、`score` 上都加 `--suite public`。`compare` 直接读取两份 `scores.json`，输出新版减旧版的 `changes.json` 和 `index.html`。两份成绩的题集、评分代码、向量、权重、种子、Icarus 版本、可选 lint 版本、TB 后端、上游回放选项和超时必须一致。升级评分器后，用新评分器重测两份原始交付。`score` 成功只表示报告生成，缺题按零分计入所选题集完整分母。

## 证据与监控

- 完整 Block 例如 `A/04_fifo`。核对检查点与 Base 入口、原题 SPEC、运行号、流程、验收记录、批准快照、交付清单和工程文件摘要。多份歧义交付、链接和合成演示均不能当作正式成绩。
- 解包到同名题目目录的单份交付也能评分。包内要有 `manifest.json`、`acceptance.json`、`documents/` 和 `engineering/`。缺少原始检查点时仅展示包内结论，不能计入正式验收通过数。
- 只测 RTL 时直接提供 `A/04_fifo/bench_fifo.sv` 等文件。多个独立 `.sv` 或 `.v` 按路径排序，完整交付按 `vcs.json` 的设计源顺序。仅支持自包含、无外部 include、Icarus 可编译的设计。工具兼容性失败需单独排查。
- 在隔离 EDA 环境中，可给两版 `score` 都加 `--tb vcs` 回放冻结 TB，需要 VCS 许可。简易 TB 可用 `--tb iverilog`。`--timeout` 默认每次编译或仿真限时 60 秒。文件格式检查不能替代运行隔离。
- [监控](../../GUIDE.md#monitor)用 `--scores` 加载同一批 `score` 结果，按每个 Block 的运行、题面和快照选择一条成绩。`--benchmark` 对应首个 Block 的独立故障注入报告。两种结果均只读。

```sh
python3 -B ../../monitor/server.py --block "$ROOT/A/01_sat_alu" --block "$ROOT/A/02_event_csr" \
  --scores "$ROOT/result-A/scores.json" --port 8088
```

## 如何计分

| RTL 分项 | 分值 | 判定 |
|---|---:|---|
| 接口 | 10 | 正确顶层、端口名、方向、宽度，允许不同内部结构与端口排列 |
| 基本功能 | 20 | 常规路径、数据及有效标志 |
| 边界 | 20 | 极值、冲突、回绕、异常标签等。第 1 题定向和全枚举各 10 分 |
| 时序与并发 | 20 | 使能、优先级、固定延迟、并发操作、握手与反压 |
| 复位与恢复 | 10 | 运行中复位、清空、解除后恢复 |
| 随机压力 | 20 | 按完整通过的压力种子比例给分 |

- 时序题每组从复位或装载开始，首个沿仅检查沿后，其余在沿前、沿后各对比题面约束的输出，X/Z 也算错。第 13 题的恢复项考查重装，第 14 题只在 predict_valid 为 1 时比对预测。各组按整组通过给分，不靠大量空闲拍稀释少量错误。压力种子默认 `1 17 20261225`，可用 `--seeds 11 37 101` 同时重测两版。定向组仅跑一次。
- 缺交付、输入无效、编译失败、端口错误、超时或仿真缺记录的题整题为零，报告保留状态和诊断。每题 100 分，题集内各题等权。全过要求全部场景和种子通过。每题影响原 8 题全过率 12.5 个百分点，影响公开 13 题全过率约 7.69 个百分点。
- **流程**看阶段 4 的 `acceptance_status` 和外测是否同时通过。报告将 Harness PASS 但发生实际输出差异的题独立计数。无交付或工具失败不能当作功能反例。每题要求 URG LINE 至少 90%、GROUP 达到 100%，保留实测值，覆盖率不加到 RTL 分里。
- **TB 检错分**先用冻结 TB 跑参考 RTL，必须完成全部检查且无误报。再固定同一 TB 和种子分别跑 3 个单故障版本。仅完整回归中的预期检查项明确 FAIL 才算检出。每题按检出数除以 3 乘 100，所选题目都有有效证据才报全套分数。仅用 default 配置，矩阵取首个种子，否则取 vcs.json 的 seed，未写时取 1。缺标记、基线误报、编译错误、提前 fatal 或超时单列为缺证据。该分数独立于评分器自检的故障检出数。
- **工程及成本**另列 Verilator `--lint-only -Wall` 通过数、Agent 调用计数、网关输入输出 Token、首末事件间秒数（含等待）、3.3 调度次数及人工决策次数。Token 仅汇总能按调用数核全的网关作业，同一尝试的作业与任务副本只计一次，计量不完整时留空。成本与 lint 不影响功能分。
- **决定是否升级**时先查新增的功能错误和假通过，再查全过题数、TB 漏检及分项变化，最后看相同质量下的成本。8 题足够发现明显回退。若只差一题或只差少量分数，建议两版各独立生成 3 轮，报告每题过了几轮、全过题数的范围和成本中位数。改变仿真种子不能替代重新生成 RTL 和 TB。

这里验证有限端口行为，未覆盖多时钟 CDC、复杂总线、跨模块集成、综合 PPA、STA 或形式等价。若连续几版都稳定满分，优先另加未参与调优的题目和故障，原 8 题继续保留历史可比性。
