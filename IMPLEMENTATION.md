# Block Harness 工程实现说明书（v0.3.0）

本文档说明 Block Harness v0.3.0 的四阶段流程、数据存储、容器隔离、EDA 工具适配、独立评审与冻结交付。新增的严格检查、增量回归和独立实验见[严格验收操作说明](docs/assurance.md)。已有流程图展示主流程，新增模块的调用关系见下表。

| 入口 | 调用模块 | 负责的判断 |
| --- | --- | --- |
| 阶段 1、方案提交、冻结重算 | `scope.py` | 输入摘要、条款适用性、门槛与组合 |
| 角色派发与三组评审 | `agent_probe.py`、`agent_runner.py`、`model_proxy.py` | 隔离实测、路由与网关声明 |
| 2.1 至 2.6 | `plan_history.py`、`plan_checks.py` | 增量底稿、分组累计差异、功能与接口对齐、评审范围和全量一致性 |
| 2.4、2.5、3.5 | `review.py`、`issue_ballot.py` | 公共检查、专项、逐问题计票、定向复核 |
| 3.3、3.4、3.5、4 | `quality.py`、`execution_matrix.py` | 端口和标记、配置与种子、执行证据、工具异常 |
| `add-seeds`、3.4 | `seed_extension.py` | 确认旧证据可复用，追加作业并复核合并结果 |
| 独立评估 | `benchmark.py` | 只读冻结工程，隔离运行对照组、变异或交叉组合 |

- **如果你要部署、跑 Demo 或排错**：请直接看 [工程入口与使用说明](README.md)。
- 流程图和调用图只画核心控制流与数据流。单机调度器可并行启动独立 Agent，各角色使用独立的工作区、文件权限和会话上下文。

---

## 0. 核心概念与设计原则速查

先对齐几个贯穿全书的术语，后文不再反复解释：

| 术语 | 大白话含义 |
| --- | --- |
| **基线（baseline）** | 本轮运行锁定下来的“原始输入文档 + 5 份部署配置和 CLI 非敏感字段 + 框架代码”快照及其哈希指纹。 |
| **轮次号（`epoch`）** | 基线大版本编号。接受输入/配置/框架变更后 `epoch` 递增，用于区分新旧基线下的角色会话与产物。 |
| **尝试编号（`attempt`）** | 同一个任务步骤的第几次执行（如 `a1`、`a2`）。每次修复或重试都会递增 `attempt`。 |
| **内容寻址存储** | 按文件内容计算 SHA-256 哈希，把文件只读存入 `history/objects/`，天然去重且不可篡改。 |
| **物化当前视图** | 把内容库里的当前有效版本单独复制一份到 `runs/<run_id>/` 下供人和工具读取（不用硬链接，防止写坏历史库）。 |
| **依赖闭包失效** | 上游版本变化时，调度器撤销依赖旧版本的下游任务。方案分侧返修时先保留另一组正在评审的材料，两组结论齐备后统一重启对齐。 |
| **受控反馈** | 经过严格白名单过滤的报错摘要——只保留条款编号、有限现象分类和约定信号数值，把验证源码、测试计划和完整评审推理挡在边界外。 |
| **硬门槛** | 连评审多数票都不能豁免的硬性验收指标（必要工具执行、正反例与端到端自检命中、代码与功能覆盖率达标、无失败项与版本一致）。 |

**贯穿全书的 4 条设计底线**：
1. **代码守规则，AI 干业务**：状态迁移、权限边界、计票规则、止损上限和验收硬门槛全部由确定性 Python 代码强制执行；Agent 只负责写方案、写代码、修 Bug 和独立评审，不能自己跳阶段或放宽标准。
2. **文件存在 ≠ 语义正确**：Schema 校验和文件存在检查只能拦住格式错误，设计或验证到底对不对必须由真实 EDA 证据和三位独立评审员共同判定。
3. **设计与验证彻底分家**：设计侧不看独立验证约束、验证代码、参考模型或完整测试计划；双方只通过受控接口约定和脱敏反馈交换必要信息。
4. **过程可追溯、交付不可篡改**：所有正式产物、评审提交和工具证据都按哈希锁定；最终交付严格出自评审批准的冻结快照。

---

## 1. 工程原理与四阶段流程

### 1.1 角色与模块职责划分

- **人类**：提供必需的规格说明书（SPEC）和按需选用的三份文档（Block 需求、设计约束、验证约束）；裁决 AI 无法自动解决的需求歧义、环境故障或预算调整。**修改需求必须直接改回 `inputs/` 原文**。
- **Agent（AI 角色）**：按限定权限完成输入分析、方案编写、代码实现、问题修复和独立评审。
- **控制器（`controller.py`）**：全局状态的唯一写入者，负责锁管理、跨阶段调度、基线校验、检查点落盘与人工恢复。
- **阶段脚本（`stages/`）**：编排各自阶段内的具体步骤、条件分支与回环。
- **执行器（`agent_runner.py` / `eda_runner.py`）**：各自内置容器隔离管理，负责拉起受限容器跑任务并收回结果与原始日志。
- **评审计算器（`review.py`）**：纯规则计算模块，负责算分、计票、过滤受控反馈与统计同一问题的修复进展（不调用大模型）。
- **产物与存储层（`artifacts.py`）**：负责内容寻址存储、白名单输入打包、提交校验、Schema 校验与文档渲染。

整个工作流采用**四阶段结构**。阶段 1 固定原始输入。阶段 2 先对齐功能与接口，再按影响范围评审方案，最后对照全部原始输入复查。阶段 3 编写工程、执行回归并通过三人评审定位问题。阶段 4 核对冻结成果并交付。

### 1.2 执行流程图

![Harness 执行流程](docs/assets/execution-flow.png)

[打开可缩放 SVG 执行流程图](docs/assets/execution-flow.svg)

> 上图概括主流程。阶段 2 在 `2.3.confirm` 后增加独立判断 `2.3.judge`，在实现前增加全量一致性检查 `2.6`。设计与验证可并行编写、评审和返修，进入每轮对齐前必须收齐双方的有效稿件。各步骤的转人工条件见下表。

### 1.3 各步骤产物与流转条件

| 步骤 | 做什么 & 产出什么 | 推进到下一步的条件 | 出问题怎么处理 / 人工出口 |
| --- | --- | --- | --- |
| **1（输入检查）** | 检查 SPEC 与已启用的可选文档；产出《共同输入基线》《输入问题清单》 | 输入可用且无阻塞问题 → 进入 `2.1` / `2.2` | 阻塞时等待人工；必须修改原文后复查 |
| **2.1（设计方案）** | 编写或增量修订《详细设计方案》和《设计方案问题清单》 | 本侧完整交稿，等验证侧就绪 | 未完成时保留诊断材料，转人工处理 |
| **2.2（验证方案）** | 编写或增量修订《验证方案》、机器验收矩阵和《验证方案问题清单》 | 本侧完整交稿，等设计侧就绪 | 未完成时保留诊断材料，转人工处理 |
| **2.3（功能与接口对齐）** | 验证请求、设计回应、验证确认，回补双方方案和验收矩阵 | 双方确认且版本和字段校验通过 | 根据分歧退回一侧或双方，重新收齐后再对齐 |
| **2.3.judge（独立判断）** | 核对双方完整稿与共享约定，判断是否仍需修改和评审范围 | 无需修改时按影响范围选择一组或两组评审 | 定向返修，需修改或解释 SPEC 时转人工 |
| **2.4（设计方案评审）** | 三人独立审阅设计侧材料及共享约定 | 有效多数与硬门槛均通过，或允许复用原结论 | 本侧可先返修，接口意见等待两组结论后合并处理 |
| **2.5（验证方案评审）** | 三人独立审阅验证侧材料、验收矩阵及共享约定 | 同上，两组结论均有效后进入 `2.6` | 同上，评审无法自动收敛时转人工 |
| **2.6（全量一致性检查）** | 逐条核对原始输入与双方终稿，记录 `checked_ids` | 通过后冻结版本，允许 `3.1` 和 `3.2` 启动 | 偏差退回 `2.1`、`2.2` 或双方，影响 SPEC 时转人工 |
| **3.1（设计实现与修复）** | 编写或修复设计工程（RTL）；产出工程快照、实现问题清单、修复记录 | 双方交出完整工程 → 进入 `3.3`，若受阻 → 直接交 `3.5` | 设计侧一次处理本轮分给自己的问题 |
| **3.2（验证实现与修复）** | 编写或修复验证工程；产出工程快照、实现问题清单、修复记录 | 双方交出完整工程 → 进入 `3.3`，若受阻 → 直接交 `3.5` | 验证侧一次处理本轮分给自己的问题 |
| **3.3（构建与自检）** | 组合双方工程，跑编译、接口检查和验证环境自检；产出两份检查记录与证据 | 全部通过 → 进入 `3.4`；否则跳过 `3.4` 直接进 `3.5` | 异常与失败如实留证，不单独转人工 |
| **3.4（仿真回归与覆盖率）** | 跑仿真回归与覆盖率采集；产出《执行结果报告》《覆盖率报告》、原始证据与交接快照 | 无论通过、失败、覆盖不足还是工具报错，保存当前记录后一律进 `3.5` | 不在这里判验收结果，也不单独转人工 |
| **3.5（结果评审与归因）** | 3 位评审员独立审阅证据、归因并投票；产出评审报告、受控反馈，必要时生成《人工介入说明》 | 满足全部硬门槛且达成有效多数 → 冻结成果进入阶段 `4` | 按归因打回 `3.1`/`3.2` 修复、回 `3.3` 补证、回阶段 `2` 改方案，或转人工 |
| **4（冻结交付）** | 只读核对冻结快照，产出《Block 验收报告》、`acceptance.json` 与可复现交付包 | 报告与交付包保存后置为 `COMPLETE` | 若发现缺口，如实写入报告并结束，不回退、不设人工出口 |

**两条容易混淆的边界**：
- **`3.4` 管“留证”，`3.5` 管“裁判”**：`3.4` 只关心本轮工具执行有没有留下可交接的完整或部分记录；电路到底过没过、失败怪谁、下一步怎么修，全部由 `3.5` 结合硬门槛判断。
- **`COMPLETE` 不等于 `PASS`**：阶段 4 结束时状态变为 `COMPLETE` 仅代表交付流程走完；最终验收是 `PASS` 还是 `FAIL`，单独记录在 `acceptance.json` 的 `acceptance_status` 中。

### 1.4 各环节的输入与权限边界

| 环节 | 允许读取的主要输入 | 核心产出与信息隔离限制 |
| --- | --- | --- |
| **输入检查（1）** | SPEC 与所有已启用的可选文档 | 固定基线与输入问题；有独立需求时重点查 SPEC 承接是否完整，不重复做全文文字润色 |
| **设计方案（2.1）** | SPEC，及已启用的 Block 需求、设计约束 | 自包含设计方案；**严禁读取**独立《验证约束》或完整验证方案 |
| **验证方案（2.2）** | SPEC 与全部已启用的可选输入 | 需求/SPEC 条款映射、参考模型设计、自检与覆盖计划、机器验收矩阵 |
| **功能与接口对齐（2.3）** | 各自的方案和获授权的共享请求、提案 | 核对功能组合、事件身份、字段、采样、并发、复位、取消与重试语义，分别回补本侧材料 |
| **独立判断与全量检查（2.3.judge / 2.6）** | 原始输入、双方完整方案、问题清单、验收矩阵、对齐记录及各侧可用差异 | 每次启用新会话。给作者的反馈限于本侧获授权的条款、现象和定位 |
| **方案评审（2.4 / 2.5）** | 本侧获授权的原始输入、完整方案、问题清单、共享请求与提案及复评差异。验证组另读验收矩阵 | 各组独立打分，互不读取对方完整方案和评审意见 |
| **首次实现（3.1 / 3.2）** | **仅本侧**已评审通过的方案 | 本侧工程源码与实现问题清单；不把共同基线直接广播给实现 Agent |
| **后续修复（3.1 / 3.2）** | 本侧方案、本侧代码、历史修复记录与受控反馈 | 新的完整工程快照与修复记录。沿用同侧角色，严格隔离时启动新会话 |
| **构建自检与回归（3.3 / 3.4）** | 冻结的设计/验证工程、方案、工具配置与验收矩阵 | 真实 EDA 执行记录；工具未跑、中断或缺失覆盖率都必须显式记账 |
| **结果评审（3.5）** | 已启用原始输入、双方方案/实现、接口约定、执行证据与修复记录 | 独立评分、问题归因、有效多数决策、受控反馈与止损判定 |
| **冻结交付（4）** | `3.5` 批准的冻结成果快照 | 只读一致性核对、验收报告、固定重放入口与归档，不接纳任何未评审的新改动 |

> 输入基线是调度器的追溯数据；某个 Agent 实际能看到哪些文件，完全由任务定义中的 `sources` 白名单决定。

---

## 2. 脚本调用关系

### 2.1 模块调用全景图

![Harness 脚本调用关系](docs/assets/script-calls.png)

[打开可缩放 SVG 调用图](docs/assets/script-calls.svg)

> 阶段 4 调用 `eda_runner.acceptance_gate` 只读核对证据，不会拉起 EDA 容器。两类执行器分别管理容器隔离。评审 Agent 由 `agent_runner.py` 运行，`review.py` 和 `issue_ballot.py` 负责计票、归因与反馈分发。

### 2.2 从命令行到交付证据的主调用链

```text
harness.py (main)
  └─ Controller.run
       ├─ 读 state.json、校版本与基线、选择就绪任务、保存开始检查点
       ├─ 并行 Agent 任务 → agent_runner.execute_parallel
       │    ├─ 逐任务核对预算与输入 → 并行运行 Agent CLI
       │    └─ 调度器逐项收件 → 阶段脚本 finish_agent，方案评审可补派新任务
       ├─ 单任务 → stage1_input / stage2_plan / stage3_verify / stage4_delivery.execute
       │    ├─ Agent 任务 → agent_runner.execute_task
       │    │     ├─ 打包只读授权输入与 task.json → 容器执行 Agent CLI
       │    │     └─ artifacts.collect 校验并锁定提交 → 交回阶段脚本
       │    ├─ EDA 任务 → eda_runner.run
       │    │     ├─ 冻结工程与 job.json → 容器启动 tool_driver.py → 工具适配器 → 真实 EDA 工具
       │    │     └─ 收集执行结果、原始日志与异常现场 → 交回阶段脚本
       │    ├─ 评审汇总 → review.tally 计票并过滤反馈 → 阶段脚本执行前进/打回/修复/补证/转人工
       │    └─ 最终交付 → stage4 核对冻结快照 → 输出报告与交付包 → COMPLETE
       └─ Controller.save → 原子写 state.json、检查点、manifest 与 history
```

`Controller.ready` 根据状态与依赖找出可执行任务。已完成且未失效的前置步骤不会重复执行。

### 2.3 模块间调用关系表

| 调用方 | 被调用方 | 职责分工 |
| --- | --- | --- |
| `harness.py` | `Controller`、`artifacts`、两类 runner 的预检与探针 | 解析 CLI 参数、加 Block 文件锁、运行 `doctor` 与 `isolation-probe` |
| `Controller` | 四个 `stage*`、`agent_runner`、`artifacts` | 选择可并行任务、维护状态机、处理基线失效与人工恢复 |
| `stage1_input` | `agent_runner`、`artifacts`/控制器持久化接口 | 调度输入检查并产出基线与问题报告 |
| `stage2_plan` | `agent_runner`、`plan_checks`、`review`、`artifacts` 和控制器 | 收齐双方方案、循环对齐、判断评审范围、分组裁决与全量一致性检查 |
| `stage3_verify` | `agent_runner`、`eda_runner`、`review`、`artifacts`/控制器接口 | 编排实现/修复、工具执行、证据报告、结果评审与止损 |
| `stage4_delivery` | `artifacts`、`eda_runner.acceptance_gate`、控制器接口 | 只读核对冻结成果并打包交付（绝不调用 `eda_runner.run`） |
| `Controller`、`agent_runner` | `plan_history` | 固定可读历史、生成累计差异并保留最近完整稿 |
| `agent_runner` | `artifacts`、本模块容器管理 | 准备授权目录、管理 Agent 容器生命周期、收集并校验提交 |
| `eda_runner` | `artifacts`、本模块容器管理、容器内 `tool_driver` | 冻结工程、管理 EDA 容器生命周期、收集工具证据与硬门槛检查 |
| `tool_driver` | 已部署的 EDA 适配器 | 替换白名单占位符、用安全 `argv` 拉起适配器、收日志与结果 |
| `review` | `artifacts` 辅助函数 | 计算评分/多数票、过滤受控反馈、追踪同一问题的修复进展 |

---

## 3. 核心脚本的职责与协作

### 3.1 源码入口一览

| 源码文件 | 核心函数 / 类 | 负责什么 |
| --- | --- | --- |
| [harness.py](framework/harness.py) | `main`, `doctor` | 唯一 CLI 入口、参数解析、Block 文件锁、静态体检与退出码 |
| [core/controller.py](framework/core/controller.py) | `run`, `begin`, `save`, `invalidate`, `resume` | 全局状态唯一写者、依赖闭包失效、原子检查点、显式恢复 |
| [stages/stage1_input.py](framework/stages/stage1_input.py) | `definitions`, `execute`, `on_error` | 编排 SPEC 与已启用可选文档检查，确保输入问题回补原文 |
| [stages/stage2_plan.py](framework/stages/stage2_plan.py) | `preflight`, `_alignment`, `_choose`, `finish_plan_review` | 双方交稿检查、对齐与分组返修、批准记录复用、实现前版本检查 |
| [stages/plan_checks.py](framework/stages/plan_checks.py) | `alignment_issues`, `validate`, `feedback` | 校验独立判断、一致性检查与分侧反馈 |
| [core/plan_history.py](framework/core/plan_history.py) | `attach`, `received`, `rebase` | 维护同侧底稿、累计送审差异与基线变更后的授权输入差异 |
| [core/plan_recovery.py](framework/core/plan_recovery.py) | `collect_pending`, `attach_pending` | 人工指定方案返修时，按侧保留尚未关闭的问题编号、原始条款号、现象及可见位置。疑点仍须由独立评审逐项表决 |
| [stages/stage3_verify.py](framework/stages/stage3_verify.py) | `execute`, `on_error`, `result_review`, `schedule_repair` | 编排实现与同侧修复、EDA 执行与异常交接、结果评审与修复计数 |
| [stages/stage4_delivery.py](framework/stages/stage4_delivery.py) | `finish` | 核对冻结快照与当前视图一致性，生成报告与交付包并置 `COMPLETE` |
| [core/agent_auth.py](framework/core/agent_auth.py) | `validate_config`, `credential`, `base_url` | 在配置入库前校验认证字段，按需解析宿主机上的专用凭据，核对网关地址 |
| [core/agent_runner.py](framework/core/agent_runner.py) | `run`, `cli_command`, `execute_task`, `execute_parallel`, `execute` | CLI 选择、显式角色会话、并发执行、授权挂载、容器隔离与提交收集 |
| [core/eda_runner.py](framework/core/eda_runner.py) | `run`, `failure_result`, `acceptance_gate`, `execute` | 容器内拉起 EDA 工具、保留异常证据、执行独立验收硬门槛核对 |
| [tools/tool_driver.py](framework/tools/tool_driver.py) | `main` | EDA 容器内唯一入口：安全 `argv` 调度适配器并落盘日志与规范结果 |
| [core/review.py](framework/core/review.py) | `tally`, `locked_snapshot`, `dispatch_batches`, `evaluate_progress` | 核对锁票、按问题计票、按任务分发受控反馈、评估每个问题的修复进展 |
| [core/artifacts.py](framework/core/artifacts.py) | `Store`, `prepare`, `collect`, `artifact_path`, `render` | 内容寻址存储、授权输入打包、路径与 Schema 校验、报告模板渲染 |

### 3.2 控制器与阶段脚本的统一协议

四个阶段脚本都实现相同的三件套接口：
1. `definitions()`：声明本阶段每个步骤的 `id`、任务类型（`kind`）、执行角色（`role`）、前置依赖（`deps`）、授权输入白名单（`sources`）、允许产物模式（`outputs`）和任务目标（`purpose`）。
2. `execute(ctx, task)`：调用对应执行器拿回提交或工具结果，再决定前进、跳过后续执行、打回上游还是进入人工等待。
3. `on_error(ctx, task, reason)` 处理异常。阶段 2 的任务执行或提交异常在对应任务等待人工处理，已并行启动的任务继续收件。阶段 3 的产出或执行异常统一交 `3.5`。宿主机无法保存报告时，CLI 抛出 I/O 错误。

控制器在每个任务启动前调用 `Controller.begin` 固定角色身份与 `basis_hash`（当前输入集合的哈希指纹），并落盘任务开始检查点：
- **普通角色**身份由 `role_base + epoch` 组成，同一基线轮次内可恢复本侧会话。严格隔离下的实现修复使用新会话。
- **三人评审、独立判断和全量一致性检查**的角色身份额外带上 `attempt`，每次新尝试使用独立会话。

**并行调度。** `workflow.max_parallel_agents` 可设为 1 至 6，新建 Block 默认 3，旧配置缺少该字段时按 1 执行。`--max-steps` 与 `max_auto_steps` 按任务数取较小值，每席与每次汇总裁决各占一步。`run --until-stage 2` 在 `2.6` 通过后返回，不派发实现任务。步数提前耗尽时可带相同参数续跑。

`2.4` 与 `2.5` 共用并发额度，调度器为每个任务核对调用额度与授权输入。同组三席固定同一版材料，调度器逐项收件并写检查点。组内收齐后即可裁决，剩余步数和并发额度允许时，能在另一组仍评审期间派发本侧修改。对齐步骤和 EDA 仍按依赖执行。

**返修与等待。** `finish_plan_review` 先将本侧已确认的问题交给对应作者。`AWAITING_PEER` 表示本组等待另一组结论，`pending_revision` 暂存共享接口问题。两组都形成结论后，调度器合并接口意见，重置从 `2.3.request` 开始的对齐流程。`_check_pair` 核对双方完整稿、任务依据及文件哈希。若只改一侧，`carry_plans` 保留另一侧在上次对齐后的完整稿。

### 3.3 提交接纳、功能与接口对齐和完整快照

- **提交校验（`artifacts.collect`）**：收回 Agent 提交时，逐项核对任务身份、`attempt`、`basis_hash`、输出路径白名单、单次提交大小、JSON Schema 以及 Markdown 文档必需章节。全部通过才会进入正式产物视图。若 Agent 上报状态为 `BLOCKED`，框架会保留它已完成的部分材料供诊断，但不会拿半成品覆盖已有的正式工程快照。
- **本轮对齐**按以下顺序执行，每次返修都要重走这三步。
  1. `2.3.request` 由验证侧在 `observation-request.json` 中列明功能、对应条款、组合行为和最小观测需求。
  2. `2.3.offer` 由设计侧在 `observation.json` 中绑定 `request_hash`，逐项回应功能和事件，更新设计稿。
  3. `2.3.confirm` 由验证侧修订验证稿与验收矩阵，在 `confirmation.json` 中绑定 `offer_hash`。未对齐时标出问题和需返修的一侧或双方。
     涉及 `meaning` 的问题须在 `issues` 里填枚举原因 `problem`。缺少映射、错误映射和位宽不符须用 `signals` 列出该事件两边已声明的受影响字段。脚本检查字段归属，分别将本侧意见送达方案作者与下一轮请求或提案，不转发私有 `notes`。例如 `{"id":"OBS-1","field":"meaning","problem":"missing_binding","signals":["valid"]}` 要求在提案中明确 `valid` 的层次信号或读取表达式。
- **提交独立判断前**，脚本比对功能与事件编号、引用条款和观测字段。对齐通过后，`alignment.json` 固定输入基线和双方材料哈希，`plan-approvals.json` 记录各组结论是否具备复用条件。
- **独立判断**由 `2.3.judge` 检查功能行为和跨侧影响，写入 `plan-judge.json`。例如设计改变了两个功能同时发生时的优先级，即使观测信号没变，也须核对验证方案是否覆盖新的组合行为。尚有偏差时退回对应作者。无需修改时选择设计、验证或双方评审。
- **复用评审结论**须满足三个条件。判断 Agent 确认该组不受影响，本组没有未关闭问题，且原有通过记录仍与当前材料版本匹配。脚本核对输入基线、本侧方案与问题清单、共享请求与提案及接口问题清单的摘要，验证组另查验收矩阵。缺少任一条件，脚本强制该组评审。首次两组都评。
- **全量一致性检查**由 `2.6` 对照全部原始输入核对双方终稿，输出 `plan-audit.json`。检查通过时，脚本核验 `checked_ids` 与验收矩阵全部条款一一对应，再冻结材料哈希。`3.1` 和 `3.2` 启动前再次校验文件与两组批准记录。对齐确认、独立判断、全量检查分别限制连续返修次数，达到上限仍有分歧时转人工。
- **阶段 3 完整工程快照**：`3.1`（设计）或 `3.2`（验证）一旦提交 `COMPLETE`，它代表该侧工程的**完整快照**——新提交里没有列出的旧源码文件会从当前正式工程视图中移除。后续修复复用同一个步骤编号，通过递增 `attempt` 推进；只要正式工程发生变化，下游的构建、自检、回归和结果评审会自动失效并重跑。

### 3.4 过程文档与原始证据约定

- 21 份过程文档的必需章节定义在 `framework/templates/sections.json`。Agent 产出的文档必须内容完整、不能留“待填写”占位；调度器汇总类报告由 `artifacts.render` 渲染生成。文档只保留当前有效正文，历史版本全部由 `history/` 追溯。
- `3.3` 只输出《构建与接口检查记录》和《验证环境自检记录》，不另建重复问题清单；`3.4` 的《执行结果报告》同时承载交接状态，《覆盖率报告》在同一份报告中分别列清代码覆盖率和功能覆盖率的目标、实测值与缺失项。
- 波形、日志、失败复现序列、形式验证反例和覆盖率数据库都只是**待评审的原始证据**，本身不等于“验证通过”；反例必须标明来源、对应工程版本和适用的检查目标。

---

## 4. 数据模型、JSON 校验与版本追溯

### 4.1 十类核心运行数据

| 数据类别 | 存什么 | 关键特性 |
| --- | --- | --- |
| **baseline** | 原始输入、配置与框架版本快照 | 固定内容哈希与 `input_scope`（未提供的可选文档标为 `not_provided`），本轮所有任务绑定此版本 |
| **task** | 某一步的一次具体派单 | 包含角色、依赖、授权输入白名单、输出约束、`attempt` 和当前状态 |
| **artifact** | 已通过校验的正式产物索引 | 记录逻辑名、SHA-256 哈希、生产任务和尝试编号 |
| **submission** | Agent 的独立提交记录 | 核对身份和版本后立即锁定；“提交成功”只代表交卷合法，不代表设计正确 |
| **evidence** | EDA 工具产生的规范结果与原始证据 | 含日志、波形、失败复现、覆盖率以及对应的设计/验证工程指纹 |
| **issue** | 跨轮次问题账本（`ledger.json`） | 记录同一根因问题的失败目标、修复派发次数、停滞计数与演进历史 |
| **review snapshot** | 同组三位评审员共享的只读输入包 | 保证三位评审员看的是完全相同版本的材料，且互相看不到对方的提交 |
| **decision** | 评审计票后的汇总裁决 | 记录有效票、无效票、少数意见、最终动作和原因 |
| **checkpoint** | 原子落盘的可恢复状态快照 | 只存不可变内容对象的哈希引用，不会每次重复拷贝大波形 |
| **approved snapshot** | `3.5` 通过后冻结的最终成果集合 | 阶段 4 只能按此清单交付，拒绝混入任何评审后的未授权改动 |

### 4.2 十三份 JSON Schema 校验合同

| Schema 文件 | 校验什么 |
| --- | --- |
| `config.schema.json` | 5 份配置合并后的结构；`inputs.spec` 必填，其他 3 项可省略或为 `null`，填了路径就必须启用 |
| `state.schema.json` | 全局运行状态、任务表、角色会话、资源计数、等待点与冻结快照引用 |
| `task.schema.json` | 下发给执行器的任务合同、授权输入、输出模式与评审选项（读原始输入的任务附带本侧 `input_scope`） |
| `submission.schema.json` | Agent 提交的 `packet` 结构（落盘的 `submission.json` 外层再包一层产物哈希与提交哈希） |
| `tool-result.schema.json` | 单个工具结果与宿主机汇总结果两类结构，含状态、检查项、覆盖率与自检证据字段 |
| `artifact.schema.json` | 单条正式产物索引（逻辑名、哈希、来源任务与尝试编号） |
| `issue.schema.json` | 问题账本条目（根因、修复计数、目标进展与历史） |
| `observation.schema.json` | 功能与观测请求、设计提案及请求哈希 |
| `confirmation.schema.json` | 验证侧确认、提案哈希、分歧位置与返修方向 |
| `plan-check.schema.json` | 独立判断和全量检查的动作、范围、分侧问题、SPEC 选项及核对条款 |
| `review.schema.json` | 单名评审员的三维打分、结论、证据引用、失败目标与受控反馈 |
| `decision.schema.json` | 评审组汇总决策（有效票/无效票、少数意见与后续动作） |
| `acceptance.schema.json` | 验证方案附属的机器验收矩阵，以及阶段 4 的最终 `acceptance.json`（含 `input_scope`） |

> **扩展提醒**：`artifacts.py` 中内置了一套轻量版 JSON Schema 校验器，只实现了本项目实际用到的关键字子集。将来如果在 `.schema.json` 里引入新关键字，必须同步扩展校验代码并补测试，光改 JSON 文件不会生效。

### 4.3 输入范围处理与内容寻址存储

**1. 可选输入的精确追踪**：
- `read_inputs` 由 `doctor` 和基线快照共用：`spec` 必填，其他三项为 `null` 或省略即不启用；只要配置了路径，就必须是可读、非空、无“待填写”占位的 UTF-8 正文。
- 未在 `project.yaml` 配置的本地文件绝不会自动进入基线（`doctor` 会通过 `ignored_unconfigured_files` 提醒）。
- 权限展开函数 `allowed_sources` 仅对带显式可选标记（`?input:...`）的输入跳过未启用项，SPEC 永远不可跳过。
- `check_contract` 强制要求验证方案里的“验收矩阵来源集合”与基线的实际启用来源完全一致，并校验每条条款编号归属声明来源；同时，两类覆盖率目标与正反例/端到端自检的硬门槛**不会**因未提供独立《验证约束》而取消。

**2. 内容寻址与物理路径映射**：
`Store.put` / `Store.get` 将文件内容按 SHA-256 存入 `history/objects/sha256/<前2位>/<完整哈希>`，落盘后设为只读，读取时重新校验哈希。物化到 `runs/<run_id>/` 时始终使用独立文件复制（不用硬链接）。

| 逻辑产物名 | `runs/<run_id>/` 下的实际位置 |
| --- | --- |
| `docs/X.md` | `documents/X.md` |
| `contracts/acceptance.json` | `documents/acceptance.json` |
| `contracts/observation-request.json` | `interface/observation-request.json` |
| `contracts/observation.json` | `interface/observation.json` |
| `engineering/design/*`、`engineering/verification/*` | `engineering/` 下各自工程目录 |
| `evidence/*`、`feedback/*`、`issues/*` | 对应同名目录 |

同一次尝试（`task_id + attempt`）的提交一旦锁定，只允许完全相同的幂等重放，绝不允许拿新内容覆盖旧提交。

### 4.4 原子写入、并发锁与结果冻结

- 所有关键 JSON（状态、快照、记录）均采用“同目录临时文件 → `fsync` → 原子 `replace`”写入，防止中途断电写坏文件。
- 整个 Block 通过 `state/lock` 文件锁保证同一时刻最多只有一个调度器写状态。`pause` 只写独立的 `pause-request.json`，调度器在当前一批任务结束后、下一批派发前检查请求。
- `3.5` 验收通过后，框架立即冻结所有正式产物哈希、基线哈希以及工具重放入口，生成 `approved-snapshot.json`。阶段 4 按这份冻结清单读取内容对象，同时比对当前物化视图是否被人改过——若发现篡改或缺失，报告会如实列出缺口，绝不把未评审的修改混进交付包。

---

## 5. Agent 执行、角色分工与容器隔离

### 5.1 九类角色及上下文边界

| 角色文件（`framework/roles/`） | 职责与隔离边界 |
| --- | --- |
| `input_check.md` | 读取 SPEC 与已启用的可选文档，指出缺项与冲突，要求修改原文 |
| `design_plan.md` | 写设计方案与设计侧接口导出方案；看不到独立验证约束和完整验证方案 |
| `verification_plan.md` | 写验证方案、机器验收矩阵和功能与观测请求，核对设计回应 |
| `plan_judge.md` | 独立判断跨侧影响与复评范围，固定使用框架内置角色文件 |
| `plan_auditor.md` | 独立核对原始输入与双方终稿的一致性，固定使用框架内置角色文件 |
| `design_impl.md` | 写设计代码和后续修复，只接收设计侧材料 |
| `verification_impl.md` | 写验证环境和后续修复，只接收验证侧材料 |
| `plan_reviewer.md` | 设计方案评审与验证方案评审各用 3 位独立实例 |
| `result_reviewer.md` | 结果评审用 3 位独立实例，不继承方案评审上下文 |

同一份角色 Markdown 可以被多个实例复用，但**实例身份、会话目录和提交记录严格隔离**：方案 Agent 与实现 Agent 分开，设计侧与验证侧分开，三位评审员互相看不到彼此的提交和历史票数。角色 Markdown 只是任务指令，真正的读写隔离靠容器挂载强制执行。

### 5.2 授权输入打包与会话管理

- `artifacts.prepare` 把[RTL 编码规范](framework/guidelines/rtl-coding-guidelines.md)追加到设计方案、接口导出、设计方案评审、RTL 实现和结果评审任务的只读 `/input/AGENTS.md`。自定义 `role_files` 和更换 EDA 后端时同样生效。首次实现的业务输入仍只有详细设计方案。每轮修复都复用规范，在设计实现问题清单中记录自查范围。规范变动会改变运行基线及 Agent 隔离探针指纹。
- `allowed_sources` 只读打包任务白名单和经过版本核对的历史材料，连同 `task.json`、角色指令、Schema 和模板挂载到 `/input`。
- **增量修改。** `plan_history.received` 收到完整稿即更新本侧底稿，包括对齐时写回的版本。作者优先读取本轮显式输入，其他授权底稿在 `/input/previous/`。已有的待交付文件在 `/work/` 有独立可编辑副本。作者局部修改后仍向 `/outbox/` 提交完整文件。`/input/diff/last-change.patch` 记录最近一次修订。
- **复评差异。** `/input/diff/design.patch` 和 `/input/diff/verification.patch` 分别以各组上次正式送审的材料为起点，包含本侧方案、问题清单和双方共享请求与提案。验证侧另含验收矩阵。首次无旧版时直接审阅全文。复用批准记录不会移动比较起点，同轮重试和复核沿用锁定差异。评审员只收本组差异，两个独立角色可读两侧差异。
- **会话。** 设计作者在 `2.1` 与 `2.3.offer` 间复用会话，验证作者在 `2.2`、`2.3.request` 和 `2.3.confirm` 间复用会话。会话目录位于 `workspaces/<role>/session*/`，方案作者的目录摘要绑定运行、角色、认证模式、网关及模型。会话目录丢失时使用完整底稿和本轮反馈重新启动。文件认证的 `auth.json` 副本保存在对应会话目录。
- 设计侧收到的永远是经过白名单过滤的受控反馈，绝不透传完整评审报告、验证源码、参考模型或完整测试计划。

#### Agent 认证与恢复

用户在 [`config/cli.json`](README.md#agent-auth) 中选择 CLI、网关和可选的模型。初始化生成私有文件，模板与旧项目兼容。框架内置 Codex 启动逻辑，运行时不依赖外部启动器。

- `configs()` 先校验部署配置，再合并 CLI 的公开字段。`agent_auth` 检查文件类型、所有者和权限，只允许明确的 JSON 字段。密钥正文和密钥摘要均不进基线。派发前从同一份文件重新获取凭据并核对 CLI、规范化地址与模型。轮换密钥不改变配置哈希，其他三项的有效值变化会触发基线检查。
- `agent_runner.cli_command()` 通过白名单选择启动函数。目前 `codex` 映射到 `codex_command()`，固定使用镜像中的 `codex exec`。启用 `cli.json` 时，省略 `model` 或设为 `null` 将使用 `gpt-6.3-astra`。生效的模型 ID 写入基线并通过 `--model` 传给 Codex。任务、角色、输入、输出 Schema、容器作业和恢复接口不变。未识别的 CLI 在派发前报错。

- 未启用私有 JSON 时，`auth_file` 保留原有文件复制逻辑。使用 `api_key` 时从指定的环境变量取值。使用 `aicli` 时只解析 `aicli init` 的标记区块，找不到区块才读取成对的环境变量。网关必须和显式配置的 HTTPS 地址相符，包括路径前缀。两种密钥模式统一使用 Codex 的 Responses 接口，指定模型和输出 Schema。
- Docker/Podman 新建的密钥模式作业使用 `create --interactive --entrypoint python3`。调度器把创建得到的容器 ID 写入私有作业记录，核对 ID 后通过 `start --attach --interactive` 的标准输入提供单行密钥。容器内的 Python 以隔离模式运行，设置进程变量 `HARNESS_SESSION_KEY`，把标准输入切到空设备后执行 Codex。命令行、作业签名、容器环境配置和挂载文件中均不需要密钥值。已运行或结束的容器不会再次收到密钥。
- Codex 启动的 Shell 默认排除该变量。导出作业日志时会替换本次读取到的密钥原文。这些措施只能减少意外暴露。Codex 进程能读取密钥，容器内同权限进程、原始容器日志、历史输出和模型网关都属于需要保护的范围。请使用可信镜像和独立的限额凭据，限制出站访问。不要把调试日志直接公开。

### 5.3 Docker 和 Podman 的隔离边界

`agent_runner.py` 与 `eda_runner.py` 各自实现一套完整的容器生命周期管理（`preflight`、`container_args`、`inspect`、`execute`、`require_quiet_jobs` 和 `probe`），把容器名绑定到 `state/jobs/` 下的持久化作业记录中，支持崩溃后按名查询旧容器。

容器启动参数强制锁死以下边界：
- 只读根文件系统（read-only rootfs）、非 root 用户（UID）、丢弃全部 Linux 能力（`cap-drop ALL`）与 `no-new-privileges`；
- 强制限制内存、CPU 配额和最大进程数（PID）；
- 不挂载宿主机根目录，不挂载 Docker/Podman 控制 socket；
- Agent 容器只读 `input/`、可写本任务 `work/` 与 `outbox/`；EDA 容器只读冻结工程与 `/adapters`、可写独立工具工作区；
- 镜像必须使用 `@sha256:` 固定摘要且禁止运行时自动拉取；网络默认断开（`none`），需要访问模型或 EDA 许可证时须使用部署方配置好出口白名单的独立网络（`network_reviewed` 只是人工确认字段）；
- 任务超时后框架会尝试停止容器并保存已产生的日志；如果容器未能确认停止，作业状态会记为 `STOP_UNCONFIRMED`，后续恢复不会盲目假定旧任务已经退出。

---

<a id="fastone-runtime"></a>
### Fastone 上的 Singularity 与 Slurm

运行时按 Block 显式选择。默认 Docker 和 Podman 的参数与密钥路径保持原样。Fastone 站点使用 `core/fastone.py` 在登录节点执行模型任务，通过 `srun -p compute` 提交 EDA 作业。两个执行器的输入、提交、证据和验收格式不变。需要站点提供 Python 3.12、Singularity、Slurm、Codex CLI、VCS S-2021.09-SP2 和 Verdi T-2022.06 的 URG。路径定义在站点后端，迁移前需逐项核对。

Fastone 试跑建议在首次启动前设置 `workflow.max_parallel_agents=3`。Singularity 桥使用 `RLIMIT_NPROC`，同一用户的线程也占用额度。本站点在 `pids_limit=256` 时实测六席同时启动出现线程创建失败。三席仍可交错调度两组，席位总数和每组通过门槛保持不变。如果已有运行因资源问题停下，先核实作业均已退出，用 `resume --retry --resolution` 记录重试理由，再分次 `run --max-steps 2` 限制每批任务数，保留已成功席位。

| 文件 | Fastone 设置 |
| --- | --- |
| `config/cli.json` | 继续使用私有配置，网关用 HTTPS，模型 ID 以网关实际支持的值为准。只允许文件所有者读写 |
| `config/agents.yaml` | 选 `runtime=singularity`、`network=fastone-model`，提供 `codex_sha256`。镜像格式为 `/绝对路径/镜像.sif@sha256:64位摘要` |
| `config/tools.yaml` | 同样固定 SIF 和摘要，选 `runtime=singularity`、`network=fastone-license`，设置站点的 `license_vendor_port`，`environment` 留空。四个工具入口统一为 `["python3", "/adapters/vcs_adapter.py"]` |
| `config/project.yaml` | 明确每轮 Agent 任务次数和工作区字节数上限。Agent 次数按任务尝试计数，一次尝试可包含多次模型请求 |

**隔离方式。** 两类容器只启用回环网络，使用独立的 PID、IPC 和临时目录。每次启动校验 SIF，模型任务另校验 Codex 摘要。容器入口 `fastone_bridge.py` 核验普通用户、无有效 Linux capabilities、禁止提升权限和只读输入。镜像、宿主工具库和框架自身仍需由可信部署方维护。

- 默认 Codex 保持 `workspace-write`。该站点旧内核不能嵌套 bubblewrap，部署时显式选 `agent_isolation=singularity`。容器入口确认自己是 PID 1、挂载范围符合白名单后，才在容器内部将 Codex 的内层模式改为 `danger-full-access`，隔离由外层 Singularity 承担。此时 CLI 可以写入本角色会话、工作区、提交目录和容器可写临时区域。不得在宿主直接使用此内层模式。
- 每次 Agent 任务建立专用 Unix socket。宿主通过标准输入向代理进程提供真实密钥。代理只接受配置模型的 Responses 请求，通过 HTTPS 转发到已配置网关。容器仅见本地占位凭据。授权的任务材料会发送到该网关。
- EDA 不启动模型代理。许可服务地址来自站点初始化脚本，只转发管理端口与配置中的 vendor 端口。许可服务重启后若端口变化，需要核对站点设置并重跑计数器示例。Verdi 在这里提供 URG，未配置图形界面。
- EDA 使用 Slurm 资源申请。进程限制包括 CPU 亲和性、每进程虚拟地址空间上限以及按实际用户统计的进程上限。它们不提供整个作业的硬性 cgroup 配额。若记录停在 `CREATING` 或 `RUNNING`，先按作业名和 Slurm ID 核对队列与私有日志。未确认旧作业结束时框架会阻止重复派发。

在部署目录执行以下命令可复检隔离与 EDA，不会调用模型。每次为计数器选用新目录，报告位于该目录的 `report.json`。独立运行 EDA 示例无需业务 SPEC。正式启动前需补齐真实输入并通过 `doctor`。

```bash
python3.12 -B framework/harness.py isolation-probe --target both --block blocks/fastone
python3.12 -B examples/fastone_counter/run.py --deployment blocks/fastone --block "blocks/counter-$(date +%Y%m%d-%H%M%S)"
python3.12 -B framework/harness.py doctor --block blocks/fastone
```

## 6. EDA 执行与工具适配合同

### 6.1 宿主机与容器内的职责分工

`eda_runner.py` 在宿主机把冻结的设计/验证工程与 `job.json` 准备好，拉起受限容器并登记作业记录；容器内由 `tool_driver.py` 读取 `tools.yaml` 中的 `argv` 参数数组，拉起部署方提供的工具适配器，再由适配器去调 VCS 等商业 EDA 工具。

```text
stage3_verify → eda_runner.run
                  ├─ 冻结 /source 与 /job/job.json
                  ├─ 启动受限容器、监控作业状态与超时
                  └─ 容器内 tool_driver.py
                       → 部署方工具适配器（如 /adapters/vcs_adapter.py）
                         → 真实 EDA 工具（VCS 编译 / simv / 覆盖率分析等）
                       ← /work/result.json、stdout/stderr 及原始证据文件
                  ← collect_tool / failure_result（收集并校验）
stage3_verify ← 汇总记录与证据哈希 → 生成执行/覆盖率报告 → 交 3.5 评审
```

> 工程包含 [VCS / URG 适配器](framework/adapters/README.md)。商业工具和许可证由部署环境提供。内置适配器要求仿真成功后才采集覆盖率，由执行器把同轮仿真工作目录只读挂载到 `/upstream/simulate`。

### 6.2 适配器的输入、输出与校验规则

- **输入**：环境变量 `HARNESS_SOURCE=/source`、`HARNESS_JOB=/job/job.json`（也可在 `tools.yaml` 的命令参数里用 `{source}`、`{work}`、`{job}`、`{result}` 四个占位符）。`job.json` 包含工具名、`argv`、超时时间、当前工程指纹和机器验收矩阵。
- **输出**：将规范化结果写到 `HARNESS_RESULT=/work/result.json`，并把日志、波形、自检和覆盖率文件放在 `/work` 下。
- **挂载与安全**：宿主机 `framework/adapters/` 只读挂载到容器 `/adapters/`（也可以直接把适配器打进固定 EDA 镜像）。`tool_driver.py` 只用安全 `argv` 启动适配器，绝不拼接 shell 命令字符串。

**`result.json` 必须包含的字段**：

| 字段 | 含义与硬性约束 |
| --- | --- |
| `status` | `PASS`、`FAIL` 或 `INFRA_ERROR`；底层工具返回非零退出码时，不允许包装成 `PASS` |
| `reason` | 本次执行状态的简要说明 |
| `checks[]` | 每项含 `id`、`PASS`/`FAIL` 和相对路径的 `evidence` 列表 |
| `coverage[]` | 每项含 `id`、`code`/`functional` 类型、配置名、0～100 数值和 `evidence` 路径 |
| `selftests[]` | 含 `id`、`positive`/`negative`/`end_to_end` 类型、是否注入错误、预期与实际命中的 checker、是否检出、状态与 `evidence` |

以下情况一律视为无效或失败：空结果直接报 `PASS`、检查项 ID 重复、引用的证据文件不存在、证据路径越界逃出 `/work`。适配器崩溃或没输出合法 JSON 时，宿主机生成 `INFRA_ERROR` 记录并尽量保留已有日志和部分结果——前一个工具成功、后一个工具失败时，前面已收集的证据不会丢失。

### 6.3 接入 VCS 时的四个工具分工

| 工具项 | 适配器应完成的工作 |
| --- | --- |
| `build` | 按设计与验证工程的文件清单执行编译并检查连接 |
| `verification_selftest` | 执行正向用例、反向错误注入与端到端自检，验证确实命中了预期的目标 checker（无关超时或编译失败不算命中） |
| `simulate` | 运行编译出的 `simv` 回归用例并收集全部 checker 结果 |
| `coverage` | 从真实覆盖率数据库提取约定配置下的代码覆盖率与功能覆盖率 |

所有编译参数、Testbench 结构、checker ID、参数矩阵和覆盖率命令均由具体工程与验证方案决定；工具进程退出码为 0 不能替代功能、自检或覆盖率验收。

### 6.4 独立硬门槛核对（`acceptance_gate`）

`eda_runner.acceptance_gate` 负责按硬性标准核对全部机器证据：
1. 核对机器验收矩阵、构建/自检/回归记录、工程指纹和当前物化工程是否全部对齐；
2. 核对必要工具是否都已真实执行、所有检查器是否通过、两类覆盖率是否达到门槛、正反例与端到端自检是否精准命中目标 checker；
3. **失败不可被覆盖**：同一个检查 ID 如果在多次运行中失败过一次，后续再跑出 `PASS` 不能直接把失败抹掉；
4. **缺失 ≠ 0%**：未采集到覆盖率数据与实测为 0% 必须分开记录，都不能蒙混过关。

阶段 4 会复用这个只读函数做最终复核，但绝不拉起新仿真。记住双向铁律：**满足硬门槛仍需有效多数评审通过，反过来评审多数票也不能豁免硬门槛。**

---

## 7. 评分、归因、受控反馈与止损规则

### 7.1 三维打分与有效多数

每组评审由 3 位独立评审员组成，各自从 **可追溯性（`traceability`）**、**证据充分性（`evidence`）**、**推理严谨性（`reasoning`）** 三个维度打分（每项 0～2 分）：
- **有效票条件**：总分 ≥ 5 分，且三个维度都不能有 0 分。
- **有效多数**要求同一问题至少两张有效票确认一致的事实与归因。总通过票不能消除某位评审提出的具体问题。对单人发现或有分歧的问题，调度器保留已锁定的其他结论，只向新评审会话提供待核实的目标与本轮材料。一次复核后仍未决就交人工处理。
- **定位区分**：分数衡量的只是“这份评审意见的论证质量”，不是给芯片打分；不能用“打低分”来代替“投不通过”。

| 评审结论 | 调度器怎么处理 |
| --- | --- |
| `approve` / `ready` | 仍须同时满足本阶段硬门槛，才允许推进到下一阶段 |
| `design` / `verification` | 归因到设计实现或验证环境，经受控反馈打回对应侧修复 |
| `input` | 阶段 2 进入 `spec` 等待用户决定是否修改原文，阶段 3 的 `input` 等待要求修正原始输入 |
| `revise_design_plan` / `revise_verification_plan` / `revise_interface` | 退回对应方案或接口，重新对齐并判断评审范围 |
| `inconclusive`、无有效多数或事实冲突 | 先做 1 轮定向补证；补证后仍无法形成有效多数则转人工 |
| `human` | 属于环境、权限或预算问题，直接转人工，不硬塞进设计/验证/输入三类里 |
| 评审员执行失败或输出格式非法 | 保存同批成功席位的提交，失败席位交人工处理。修复环境后 `resume --retry` 只重试失败席位 |

### 7.2 受控反馈过滤与跨轮次止损

- **组内收齐后分发。** 同一份材料上的问题分别计票。有争议时先复核争议项，保留已锁定的多数结论。可自动修改时，裁决中的 `batches` 按归因列出问题 ID。阶段 2 两组分别处理本侧问题，等双方交齐后再对齐。阶段 3 若涉及方案或接口变更，先完成上游修订和评审，再判断实现问题。
- **反馈文件。** 单个问题仍使用原来的对象。多个问题共用一份文件，顶层 `recipient` 标明接收方，`issues` 数组中的每一项都按单问题格式独立过滤，保留各自的 `issue_id`。原始票和自由文本留在评审域。
- **受控反馈**由 `review.sanitize` 校验原始条款编号、有限症状枚举、已约定事件及受限布尔或整数值。完整评分、自由文本、源码路径和推理留在评审域。
- **RTL 违例**由 3.5 评审员在 `findings` 中定位到本轮设计源文件。例如，发现过程块没有名字时，评审员在 `check_ids` 中填 `RTL:LE-021`，`requirement_ids` 仍只引用实际相关的原始业务条款。派发设计修复时，`review.dispatch_batches` 从指向本轮设计侧 `.v` 或 `.sv` 文件的检查中提取规范准许的编号，逐项附上 `"rtl_rule_ids": ["LE-021"]`。纯建议条款、未知编号和其他检查名不会通过这个字段传递。人工反馈仍沿用原格式。
- **问题身份**由 `issue_ballot.issue_key` 按评审点、条款、检查、配置、现象、观测值及位置生成。材料摘要另行锁定。只有部分检查或条款重叠的问题分别计票、建立关联。旧版 `review.identify_issue` 保留给人工账本使用。
- **修复计数与目标进展（`review.evaluate_progress`）**：
  - `agent_runner._reserve` 为整改任务预留一次调用额度时，批内每个问题的修复次数各加 1。即使阻塞或只完成部分修改，已派发的问题也计次。崩溃后接续同一次尝试不重复计数。
  - 进展判断**只盯住该问题本身的目标**，其他无关用例或覆盖率上涨不算进展；
  - 触发 **连续 2 次无目标进展** 或 **累计 3 次未解决** 即自动停止转人工；
  - **边界保护**：如果恰好在达到上限的那一轮已经把问题修好并满足验收，直接正常关闭该问题，不会因为“正好到第 3 次”而拦住成功结果；
  - 跨阶段、换修复侧或改问题名称都不能清零计数；人工用 `--extra-repairs` 放宽额度时保留旧计数和审批依据，且不能跳过后续自检、回归与评审。

---

## 8. 检查点恢复、基线失效与历史归档

- **常态续跑**：`Controller.save` 原子保存状态，检查点只引用不可变对象哈希，`manifest.json` 记录当前有效产物。普通 `run` 从就绪任务接着跑；若发现已有外部容器作业记录，先按容器名查询结果，不盲目重开第二个容器。
- **基线变更。** 接受输入、配置或框架变更后，`resume --accept-changes` 递增 `epoch`，从阶段 1 重新检查。旧会话和旧票不再复用，问题账本与历史保留。若仅原文变化，框架、配置、输入范围和输入集合均未变，`plan_history.rebase` 可保留本侧底稿，并按权限提供 `/input/diff/inputs.patch`。
- **SPEC 决策。** 若 `wait.category=spec`，修改原文后按基线变更处理。维持原要求时，带 `--resolution` 执行 `resume --route replan-both`，或选择覆盖等待作者的单侧返修。`wait.category=input` 必须修改原文。示例见 [README 第 5.4 节](README.md#54-典型恢复示例)。
- **依赖失效。** `Controller.invalidate` 默认撤销受影响的任务及其下游，重建当前视图，保留 `history/objects/` 中的历史对象。阶段 2 允许通过 `local_only` 先重开本侧作者任务，保留另一组评审依据。两组裁决后统一重启对齐。人工指定某侧方案返修时清除该侧批准记录。
- **崩溃安全与版本隔离**：
  - 恢复前强制核查旧外部作业是否仍在运行；对于丢失、配置签名变化或状态为 `STOP_UNCONFIRMED` 的容器，不会猜测它已经退出，也不会擅自重启。
  - 0.1 / 0.2 旧版本的运行目录不能直接升级继承为 0.3.0 的已批准证据，请保留旧目录并新建目录重新检查与评审。
- **归档策略**：默认采用 `preserve_referenced` 策略，按内容哈希去重。当前 `archive --apply` 仅清理已 `COMPLETE` 运行的 EDA 临时工作区，按天数或容量自动淘汰正式证据的功能未启用。

---

## 9. 冻结交付机制

1. `3.5` 结果评审通过后，框架立即冻结当前全部正式工程、文档、证据、基线哈希，连同 `tool_driver.py`、已部署适配器源码和重放配置一起写入 `approved-snapshot.json`。
2. 阶段 4 以只读方式按冻结清单核对所有内容对象、当前物化视图、配置与证据关联，然后把成果打包输出到 `delivery/<run_id>/`，包含：
   - 《Block 验收报告》与机器可读的 `acceptance.json`（显式列出 `input_scope`——未提供的可选文档明确标为“未作独立来源验收承诺”，绝不混写为通过或不适用）；
   - `manifest.json`、`replay.json` 以及固定的 `replay/tool_driver.py`、`replay/adapters/` 重放入口。
3. **防篡改与容错**：
   - 如果阶段 4 发现当前视图被人改过、内容对象缺失或版本对不上，会在验收报告里如实列出缺口并给出对应结论，能读到的对象仍按冻结版本交付，绝不把未评审修改混入交付包；阶段 4 不自行回退或重跑。
   - 如果写最终报告时遇到不可恢复的磁盘 I/O 错误，CLI 直接报错退出并保留已有检查点，绝不会谎称一份没写成功的报告已经 `COMPLETE`。

---

## 10. 测试覆盖范围与扩展指南

### 10.1 现有自动化测试覆盖什么，不覆盖什么

`framework/tests/` 包含三类自动化测试。

- **Agent 认证测试**使用临时 HOME 和合成凭据，检查旧配置兼容、网关绑定、会话切换、凭据轮换和密钥的传递范围。
- **控制流程回归测试**（使用合成后端）：覆盖四阶段完整主线、8 种可选输入组合、同侧修复、异常交接、三人独立评审、覆盖率与自检硬门槛、止损条件、版本冻结以及交付缺口检测。
- **隔离与恢复协议测试**（使用模拟容器命令）：验证容器启动参数、只读挂载边界、崩溃接续与 `STOP_UNCONFIRMED` 防护逻辑。

> **重要边界**：上述合成测试只证明框架控制逻辑正确，**不能替代**真实环境里的容器隔离探针、Agent CLI 认证与参数兼容、受控网络出口、VCS 适配器、EDA 许可证以及具体芯片模块的真实功能与覆盖率验收。

### 10.2 以后怎么扩展框架

- **新增业务阶段**（例如独立的综合或形式验证阶段）：在 `framework/stages/` 中按 `definitions` / `execute` / `on_error` 协议实现新模块并注册到 `Controller`，明确其授权输入、证据结构、评审与打回出口，同步补充 Schema、文档模板和单元测试。
- **接入新 EDA 工具**：按第 6 章的适配合同编写适配器并在 `tools.yaml` 中启用，同时在验证方案的验收矩阵中声明该工具。
- **新增 Schema 校验关键字**：同步扩展 `framework/core/artifacts.py` 中的轻量校验器与单元测试。
- **唯一禁忌**：不要写临时脚本绕过 `Controller` 的状态机、授权白名单或证据冻结机制。
