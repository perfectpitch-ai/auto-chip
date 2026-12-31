# Auto-Chip · Block Harness 使用手册

[返回架构与工作流总览](README.md)

Block Harness 是面向单个芯片功能模块（Block）的设计与验证调度框架。它从一份规格说明书（SPEC）出发，组织 AI Agent 分别编写 RTL 和独立验证环境，调用配置好的 EDA 工具执行检查，并把每轮结果关联到对应的规格、代码版本和调度决定。

人工维护的配置统一使用 YAML，旧版 JSON 写法仍可读取。阶段交接数据、运行快照和工具结果继续使用 JSON。[三层架构与 Base 接口](framework/contracts/README.md)说明工作流、能力和执行进程如何配合，以及新旧运行的恢复与切换规则。

## 先按问题选流程

| 你要做什么 | 从这里进入 |
|---|---|
| 从 SPEC 到 RTL、验证与交付 | 默认 `collab-direct`，由 AI 动态规划用 [`infinity`](#infinity)，分阶段多席评审用 `classic` |
| 把大模块拆成同级子模块，分别开发、验收并集成 | [`hierarchical` 分层工作流](docs/hierarchical.md)，支持子模块分别选择 `classic`、`collab` 和 `infinity` |
| 定位失败、补验证、做 DC 优化、分析功耗或处理后端违例 | [四条专项的选择和停止条件](docs/workflows.md) · `parallel`、`test-first`、`critic`、`ablation` |
| 查看分工、交互和验收 | [流程图与芯片场景](docs/flow-atlas.md) · [研究来源](docs/workflows.md#怎么选择协作方式) · [接入执行器和比较记录](docs/cases.md) |
| 对齐方法和验收指标 | [六项方法、工作清单及验收口径](docs/methods.md) |
| 装卸 DC 能力、查日志、核对历史证据 | [三层架构、插件开发与 SQLite](docs/architecture.md) |

```sh
python3 -B framework/harness.py workflows
python3 -B framework/harness.py workflows --flow ablation
python3 -B framework/harness.py plugins --id dc
```

上面三条命令只展开定义。正式设计工作流使用 `run`。四条专项流程用 `case` 推进，需要外部证据或受信执行器，独立保存，不改变原 Block 验收。历史检查点保留只读监控。已停用流程需要原发布版本才能续跑。

## 选择运行流程

五种设计流程共用[组件和调度规则](framework/engine/scheduler.py)，每条流程有[独立的 YAML 定义](framework/workflows/README.md)。日常使用只需选 `flow`。[Block 设置](#workflow-config)负责选择流程、并发预算和补充交接约束。调整编排请编辑发布目录中对应的工作流或添加派生 YAML。

准备好输入和配置后，在首次 `run` 时选择流程。以下示例分别使用两个已初始化的 Block 目录。

```sh
# 普通新 Block 默认使用 collab-direct，也可显式加 --flow collab-direct
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100

# classic 保留原来的四阶段流程
python3 framework/harness.py run --block blocks/dma_review --flow classic --max-steps 100
```

| 流程 | 从 SPEC 到实现 | 回归后如何决定下一步 |
| --- | --- | --- |
| **`collab-direct`（默认）** | SPEC 与必测场景确认后并行开发 RTL、TB。双方 Ready 后直接构建 | 回归与变异通过后并行写两份报告，再独审、出口校验、交付 |
| **`collab`** | 设计与验证作者并行编写方案和工程，在共享白板上确认约定。双方就绪后由 GPT 做方案评审 | 实测失败由 Debug 查因。实测通过后先逐项独立审查 SPEC，再由 GPT 在全新会话核对实现和验收证据 |
| **[`infinity`](#infinity)** | AI 按可用证据安排阶段，选择串行、并行或临时委托专家 | 审批不能跳过。每个配置和种子的代码、功能覆盖率都须达到 100%，缺口保留在历史中 |
| **[`hierarchical`](docs/hierarchical.md)** | 从 SPEC 拆出同级模块，每个模块独立开发与验收，全部通过后才开始顶层设计和黑盒验证 | 按责任回派模块或修复顶层。复验模块版本、顶层场景和实际合入的 RTL |
| **`classic`** | 方案和实现由不同 Agent 承担。保留独立判断、两组三席方案评审和全量一致性检查 | 三席独立结果评审，调度器按逐项表决和硬门槛决定修复、补证或交付 |

五条设计流程共用输入基线、交接校验、版本检查、运行恢复和交付逻辑。仅 `classic` 进行三席独立评审。`init --assured` 强制使用 `classic`。

**独立 `collab` 默认在方案和出口各设一个 GPT 评审席位。** Fastone 初始化时使用 [`--cli-profile ppaibb-gpt`](docs/reviewer-routing.md)，只需 GPT 凭据。保留 [`paired_reviews: true`](#workflow-config)，该兼容字段同时启用场景冻结、变异验证和两次评审。

`init --flow` 写入 `config/workflow.yaml` 的 `flow`。首次 `run --flow` 优先于该配置，选择随本次运行固定，原配置文件保留。可先用 `doctor --flow` 预检，预检不会锁定选择。续跑省略参数即可，`status` 显示当前流程。切换流程时请使用新 Block 目录。

普通 Block 首次运行时，若配置中没有 `flow`，默认使用 `collab-direct`。没有流程标记的旧检查点沿用 `classic`。框架版本摘要变化仍需按原规则确认并重新检查。

<a id="infinity"></a>
### Infinity 动态规划

想让 AI 自己决定如何推进一项设计时，用一个新 Block。先列出本版支持的行动，再按下方部署章节准备 SPEC、模型、隔离、工具及预算。

```sh
python3 -B framework/harness.py workflows --flow infinity
python3 -B framework/harness.py init --block blocks/dma_infinity --name dma_infinity --flow infinity
# 填写 inputs/BlockSPEC.md 和 config/ 后预检
python3 -B framework/harness.py doctor --block blocks/dma_infinity
# 预检通过后运行。一个任务占用一步，可按相同命令继续
python3 -B framework/harness.py run --block blocks/dma_infinity --max-steps 100
python3 -B framework/harness.py status --block blocks/dma_infinity
# 在另一个终端启动只读监控
python3 -B monitor/server.py --block blocks/dma_infinity --port 8088
```

**AI 可以决定哪些事？** 输入检查后，独立规划 Agent 每次只选一段工作。它可以给一个新问题命名，拆给 1 至 6 位专家，也可先做 RTL、先做验证、同时派两位作者，或选择把构建和回归拆开执行。下一次根据新证据继续判断。`outlook` 只列候选，提交后也不会自动执行。实际并发还受 `max_parallel_agents`、本次剩余步数和预算约束。每位规划和专项 Agent 都消耗调用额度。

**程序依据什么放行？**

| 检查点 | 必须满足的条件 |
| --- | --- |
| 开始工程 | 先核对输入和必测场景。双方确认同一版本的工程与验收矩阵，独立 GPT 方案评审通过 |
| RTL 与环境 | 构建通过。内置 VCS 构建须有编译命令、日志与通过记录。使用其他构建入口时必须启用 `check_lint`。启用的 lint 必须列入 `required_tools` 且实测通过。正向、反向和端到端自检均通过 |
| 验证 | 按每个配置和每个种子核对检查器、代码覆盖率和功能覆盖率。两类覆盖率均要达到 100%，缺测不通过。内置 VCS 取 URG 的 LINE 与 GROUP。原矩阵中的门槛保留，报告用 `declared_threshold` 标记低于 100% 的原值 |
| 放行交付 | 必测场景有见证、变异全部检出、功能点通过独立审查、无未决问题，再经全新 GPT 出口评审。最后对冻结版本复算，查看 `acceptance_status`。`COMPLETE` 只表示运行结束 |

保留 `paired_reviews: true`，在 `reviewer_models` 中指定可用的 GPT。当前变异验证沿用内置 VCS 仿真适配器，启用 lint 也要配置它。`--assured` 仍走 `classic`。普通 `collab` 和 `classic` 的覆盖门槛不变。

**在哪里看选择和证据？** 打开[流程画布](http://127.0.0.1:8088/#space)，点顶部指标查看放行条件。想看实际执行的先后顺序，可在顶栏切到[循环展开](http://127.0.0.1:8088/#cards)，逐张看规划、派发、返修和验收。点任意阶段看为什么选择、目标、候选、实际下一步和检查结果。「路径回放」按阶段展开，「切换路径」可看每次派发和单次返修。「任务图」展开并行分支和重试。逐步审批、耗时与 Token、协作和验证质量都从同一检查点读取。历史阶段保留当时的测量值，当前版本缺测会显示待测或缺证。

**如何继续？** 若规划提案或专家报告不合规，先用 `status` 核对原因，再用 `resume --block blocks/dma_infinity --resolution "具体处理意见" --retry` 重新派发失败席位。需要改变原文时，确认基线变更后按既有 `--accept-changes` 流程重查。`--until-stage 1`、`--until-stage 2` 分别停在输入检查和双方同步通过，它们是固定的检查点编号，与 AI 创建的第几个阶段无关。运行中不可改流程名。

完整记录见 `state/state.json` 的 `infinity.stages` 和 `delivery/<run_id>/infinity-route.json`，后者与验收报告一同列入交付清单。独立交付的 `acceptance.json`、`manifest.json` 和 `replay.json` 用 `workflow_id=infinity` 标明工作流，`flow=collab` 表示复用的验收与授权规则。工程与证据仍按原权限管理。示例见[流程图](docs/flow-atlas.md#infinity)。

## 功能与用途

| 工程任务 | 框架如何协助 | 主要产物 |
| --- | --- | --- |
| 明确验收范围 | 检查 SPEC 和已启用的约束，记录缺失或冲突的条款，固定输入版本 | 共同输入基线、输入问题清单 |
| 独立设计与验证 | 设计侧制定微架构方案，验证侧独立定义预期行为和检查方法。双方约定观测事件与采样时机 | 详细设计方案、验证方案、观测接口约定、验收矩阵 |
| 实现与回归 | 组织生成 RTL、Testbench、参考模型和检查器。通过工具适配器执行构建、注错自检、仿真和覆盖率采集 | 设计与验证工程、检查记录、执行日志、代码与功能覆盖率报告 |
| 定位失败并修复 | 调度器结合本轮执行证据和归因结论安排设计修复、验证修复、方案调整或补证。达到停止条件时转人工 | 归因报告、修复记录、问题账本 |
| 复核与交付 | 冻结获批版本，核对文件哈希与验收结果，保留检查点和历史记录 | Block 验收报告、工程快照、交付清单、重放配置 |

例如，验证 FIFO 在反压期间能否保持输出稳定时，设计侧负责实现握手逻辑，验证侧独立编写断言并通过注错检查断言能否发现故障。若回归失败，可结合采样时序和检查结果判断应修改 RTL、验证环境还是接口约定。修复后重新执行自检、回归和复核。

**v0.3.0** 支持在单机上并行运行多个独立 Agent。默认流程中，双方处理完同一批问题后统一回归。使用 Python 3.9+ 和 [PyYAML](framework/requirements.txt) 即可运行框架测试和合成演示。真实 Block 验证需要配置模型、容器、EDA 工具和许可证。工程包含[小型 Block 的 VCS/URG 适配器](framework/adapters/README.md)和[两位计数器测试](examples/fastone_counter/README.md)。流程结束后，请核对交付包中 `acceptance.json` 的 `acceptance_status`，以及报告中的验收范围和遗留问题。

运行时可打开[执行监控网页](#monitor)，查看所选流程、并行任务和已生成的文件。

### RTL 编码规范

设计 Agent 默认使用框架内的 [RTL 编码规范](framework/guidelines/rtl-coding-guidelines.md)。这份执行版按 [YouTheFreedom1999 的上游规范 b893e84](https://github.com/YouTheFreedom1999/verilog-asic-rtl-guidelines/blob/b893e84e87a9b449f63c5621281f0ae59f39a78d/docs/rtl-coding-guidelines.md) 整理，保留 37 条有效规则的 LE 编号、适用条件和建议项。无需联网或另设开关。

框架把规范写入相关任务的只读 `AGENTS.md`。设计侧在方案阶段核对接口和参数，首次编码和每轮修复都要自查完整 RTL。`classic` 的结果评审按条款复核，确认的设计问题可携带 LE 编号一起发回修复。建议项不单独阻塞，编码自查不代替 lint 或仿真。

按 LE-035，每个自研模块使用独立的同名源文件。内置 VCS 适配器支持用 `design/*.sv` 引用本轮全部设计模块，也兼容已有显式文件清单，详见[多文件 RTL 约定](framework/adapters/README.md#设计和验证独立编写时的多文件-rtl)。

### 启用严格验收

在新建 Block 时加 `--assured`，按[严格验收操作说明](docs/assurance.md)确认必验条款与覆盖门槛，配置[三模型评审和隔离探针](docs/reviewer-routing.md)。只有 2.4、2.5、3.5 使用三个不同的评审模型。框架按具体问题归因和复核，在 3.3 核对接口，在 3.4 按[配置和种子](framework/adapters/README.md)保存执行证据。原有四个阶段和单模型初始化方式保留。

可用 `add-seeds` 在评审批准前追加种子。[独立评估](docs/assurance.md#独立评估)在冻结工程副本里试验 RTL 变异和不同版本的 RTL、TB 组合，报告单独保存，不改变交付结论。

## 飞书云文档

以下链接沿用飞书原有访问权限。

- [Block Harness 工程入口与使用说明](https://pcng0ddyhlxs.feishu.cn/wiki/KUAJweU9KiC4CFkH4HachPpTncd) 涵盖环境部署、配置、日常命令和故障恢复。
- [Block Harness 工程实现说明书](https://pcng0ddyhlxs.feishu.cn/wiki/WFiswMg9aiB7UVkQUhlcmKQBnab) 介绍调度逻辑、角色隔离、工具适配和验收机制。
- [Harness 工程新会话接续提示词](https://pcng0ddyhlxs.feishu.cn/wiki/OVwywt6u8ik6wIk3DFOcWINKn8g) 汇总项目背景、已确认的流程规则和版本演进，方便在新会话中接续工作。

## 从 GitHub 开始

```sh
git clone https://github.com/perfectpitch-ai/auto-chip.git harness-project
cd harness-project
python3 -m pip install -r framework/requirements.txt
python3 framework/harness.py --version
python3 -B -m unittest discover -s framework/tests -v
```

首次使用可先看 [本地模拟演示](#211-无环境体验跑一次本地模拟演示)。准备运行真实模块时，从下文第 2.2 节开始初始化。模型和凭据来源在 [`config/cli.yaml`](#agent-auth) 中选择，目前支持 Codex CLI。框架内部的调用关系和适配器规范见仓库内的 [工程实现说明书](IMPLEMENTATION.md)。

公开提交前请检查暂存文件，避免将内部 SPEC、认证文件、运行状态或交付数据上传到仓库。

---

## 1. 快速看懂 Harness

### 1.1 流程与步骤编号速查

**默认流程 `collab-direct`** 省去前置设计方案、验证方案和方案评审。保留 `paired_reviews: true`，配置出口评审用的 GPT。双方按 SPEC 并行实现并确认接口，`--until-stage 2` 停在 Ready。构建、自检、回归、场景和变异验证通过后，两个报告任务只读冻结版本，分别提交 `documents/设计报告.md` 和 `documents/验证报告.md`。独立功能点审查和出口校验使用本轮报告。返修后重新验证并更新两份报告。交付的 `workflow_id` 为 `collab-direct`，`flow` 为 `collab`。见[流程图](docs/flow-atlas.md#collab-direct)。

**保留方案评审的 `collab`** 将方案、实现和修复合并到两位作者的工作中。默认按需求与验收标准、设计与验证协作、工程验证、最终验收与交付四个阶段运行。命令 `status` 的 `phases` 按阶段返回进度，`tasks` 保留每个内部检查点。异步消息、共享白板和问题池均内置于此流程，沿用原来的 `run` 命令。

| 步骤 | 谁做什么 | 下一步 |
| --- | --- | --- |
| `1` | 程序验证已配置的原始文件、附图和批准范围，固定版本 | 默认进入 `2.criteria`。关闭独立评审时由输入检查 Agent 完成语义检查 |
| `2.criteria` | 独立角色核对输入语义，在 `criteria.json` 记录已审来源与结论，冻结场景并选出 1 到 5 个变异目标 | 验证作者收到清单，设计作者只读获准的原始材料和本侧工程 |
| `3.1`、`3.2` | 设计作者编写详细方案和 RTL。验证作者编写验证方案、验收矩阵、TB、参考模型与检查器。各自可同步调整方案和工程 | 仅需交流时可以只发消息、标记未就绪。标记 Ready 时提交完整成果 |
| `3.sync` | 调度器核对双方提交、消息已读位置、白板确认和本批问题认领情况 | 有未读的对方消息、未确认的新约定或未认领的问题时继续协作。各项满足且两份 Ready 凭据均有效后进入 `3.plan` |
| `3.plan.gpt` → `3.plan` | GPT 对照原文、双方方案、验收矩阵、RTL 和 TB，找出共同误解、漏实现或漏测的行为 | 程序核验报告和 GPT 身份，结论为 `PASS` 后进入 `3.3` |
| `3.3`、`3.4` | 构建、接口检查和自检通过后执行仿真回归 | 通过后按配置和种子逐项核对冻结场景。实测失败进入根因分析，工具或证据异常则先补跑 |
| `3.mutants`、`3.mutation` | 独立角色提出单点 RTL 故障。已有计划仍有效时复用出题结果，调度器对每个故障在独立副本运行 VCS，保留原 TB | 全部检出才进入独立审查。漏检会退回修复，编译异常、超时和工具失败不算检出 |
| `3.5.debug` | 能唯一定位的 VCS 语法错误直接归因。其他功能失败由 Debug Agent 只读分析 | 交由程序核对后纳入问题池，作者自行决定如何处理 |
| `3.5.audit` | 独立审查 Agent 按 SPEC 拆分功能点，逐点核对设计方案、RTL、验证测试点、TB 激励、Checker 和仿真证据 | 只读核验。发现缺口时整批进入问题池，下一次执行通过后重新审查全部功能点 |
| `3.5` | 程序复算执行门槛、核验审查报告并更新问题池 | 池中每项至少一侧认领，整批修复后重新同步和复验。执行、审查均通过且无未决问题才进入 `3.exit` |
| `3.exit.gpt` → `3.exit` | GPT 在新会话中核对全部适用条款、实际实现、刺激、判据、仿真记录和独立审查报告 | 出口通过、方案报告仍有效且实测证据一致才冻结交付 |
| `4` | 复核冻结快照、执行证据、独立审查和已启用的两次评审，生成交付包 | 查看 `acceptance.json` 的 `flow` 和 `acceptance_status` |

**哪些问题会阻塞**　评审只分必修和建议。必修包括严重功能错误、漏掉明确要求的功能、必测行为无法有效判定或缺少可信执行证据。建议包括额外组合、等效覆盖补强、命名和可维护性改进。建议汇总在 `documents/评审建议.md`，不派发给作者返修。只有建议时继续后续验收。方案中需要实测才能判定的具体错误假设，仍要经过[强制变异验证](docs/assurance.md#collab-scenarios)。

**最多三轮**　同一版工程的方案、独立功能审查和出口共用一轮。首轮计入上限，默认最多自动返修两次。调度器只把已确认的必修项合并进 `feedback/paired-review.json`。修订后重新同步，从方案评审开始复验。第三轮通过可以交付，仍有必修项则停在 `NEEDS_HUMAN`，`wait.category` 为 `review_limit`。查看 `runs/<run_id>/documents/人工介入说明.md` 中的必修清单。原运行保留现场，不能追加轮次、重试或改路由继续。处理后如需重新评审，请新建 Block。

**返修如何省掉重复调用**　归属明确时只调度责任方，另一侧保留已核验的原始提交。接口变化、归属争议或单侧未收敛会重新召集双方。GPT 按授权证据索引定位原始材料。增量复核、计划复用和退回全审的条件见[协作评审说明](framework/workflows/README.md#协作评审怎样收敛)。

**一次协作如何推进**

1. 验证作者在写检查器时询问复位释放后的首拍采样时机。设计作者可以在同一次调用中读到问题并回复。若两边的调用时间没有重叠，另一位作者可在下一次调用中读取消息。
2. 双方把需要共同遵守的时序约定写入白板。写入方更新条目后，对方须确认最新版本。旧版本的确认不能代替新确认。双方在 `3.sync` 通过后，验收矩阵保持不变。
3. 若回归仍出现首拍错位，Debug 将根因及证据提交给调度器。问题进入 Issue Pool 后，设计作者可以认领 RTL 修复，验证作者可以说明检查器无需改动。若两侧都需要改动，也可共同认领同一项。
4. 参与返修的作者逐项提交处理决定和理由。只要有问题无人认领或仍待讨论，就继续协作。整批修复提交并共同 Ready 后统一复验。消息、白板更新和临时认领不扣修复次数，调试问题按原检查复验。
5. 即使仿真全过，审查员仍要从原文独立推导行为。例如 SPEC 要求无握手时计数保持，TB 却只在握手时比较。审查员会把漏检作为单独的功能点缺口反馈。修复后，即使同一检查再次通过，也要在复审中看到该点通过才能关单。

`3.5.audit` 每次使用新的独立会话和普通角色的 `model`，只读本轮获授权的材料。框架校验条款与检查映射、引用和复审清单。原文的语义拆分和证据是否足以证明该行为仍需审查员判断。若原文歧义或必须修改验收范围，流程暂停等待人工决策。

[查看作者可用的协作命令](#collab-commands)。

**原流程 classic** 保留以下四阶段和三组独立评审。

| 阶段 | 步骤编号 | 做什么事 | 谁执行 |
| --- | --- | --- | --- |
| **阶段 1：输入检查** | `1` | 检查规格说明书及已启用的可选文档是否完整、无冲突，锁定本轮基线 | 输入检查 Agent |
| **阶段 2：方案与接口** | `2.1` | 编写或增量修改详细设计方案，不读取独立验证约束 | 设计方案 Agent |
| | `2.2` | 编写或增量修改验证方案和机器验收矩阵 | 验证方案 Agent |
| | `2.3` | 收齐本轮方案后，验证提出功能与观测需求，设计回应，验证确认。有分歧就返修并重新对齐 | 设计、验证方案 Agent |
| | `2.3.judge` | 判断是否仍需修改，决定评审设计、验证或双方，涉及 SPEC 决策时转人工 | 独立判断 Agent |
| | `2.4` | 设计侧独立评审、计票和反馈 | 方案评审 Agent × 3 |
| | `2.5` | 验证侧独立评审、计票和反馈，可与 `2.4` 并行 | 方案评审 Agent × 3 |
| | `2.6` | 对照原始输入逐条核对双方终稿、接口和验收矩阵，通过后才进入阶段 3 | 独立一致性检查 Agent |
| **阶段 3：实现与验证** | `3.1` | 编写或修复硬件设计代码（RTL） | 设计实现 Agent |
| | `3.2` | 编写或修复验证环境（Testbench、参考模型、检查器等） | 验证实现 Agent |
| | `3.3` | 编译工程、检查接口连接，并运行验证环境自检（含错误注入） | EDA 工具（容器内） |
| | `3.4` | 跑全量仿真回归，采集代码覆盖率与功能覆盖率 | EDA 工具（容器内） |
| | `3.5` | 3 位独立评审员审阅结果并归因：决定验收通过、打回哪侧修复、重跑或人工介入 | 结果评审 Agent × 3 |
| **阶段 4：冻结交付** | `4` | 核对已批准的冻结成果，生成《Block 验收报告》和可复现交付包 | 调度器自动完成 |

**常见后缀怎么读**：
- **`.r1` / `.r2` / `.r3`**：同一组评审里的第 1、2、3 位独立评审员（例如 `2.4.r1` 表示设计方案评审的第 1 位评审员）。
- **`a1` / `a2`（attempt）**：同一个步骤的第几次尝试（例如 `3.1-a2` 表示设计实现的第 2 次尝试，通常是第 1 次修复）。

### 1.2 常见术语大白话对照

| 术语／缩写 | 大白话含义 |
| --- | --- |
| **Block** | 单个待设计、验证的芯片功能模块（如一个 DMA 控制器）。每个 Block 有自己独立的工程目录。 |
| **SPEC** | 功能规格说明书（`BlockSPEC.md`），是唯一必须提供的原始输入文档。 |
| **EDA / VCS / simv** | EDA 指芯片设计仿真工具链；VCS 是常用商业仿真器，`simv` 是它编译出来的仿真可执行程序。 |
| **RTL** | 硬件设计源代码（如 Verilog / SystemVerilog）。 |
| **CLI** | 命令行工具，这里专指唯一入口脚本 `framework/harness.py`。 |
| **基线（baseline）** | 本轮运行锁定下来的“原始输入 + 配置文件 + 框架代码”快照。运行中途改动其中任何一项，都算基线变更。 |
| **硬门槛** | 连评审多数票都不能绕过的死标准，包括：必要工具已执行、验证自检（含错误注入）命中、代码与功能覆盖率达标、无未解决失败项。 |
| **问题池（Issue Pool）** | Debug 根因和独立审查发现的缺口经调度器核对后入池。任一侧或双方可认领，按原检查或功能点复验。 |
| **共同 Ready** | `collab` 双方就绪提交均有效，`3.sync` 已核对消息、白板和本批问题。启用评审时须再通过方案评审才能构建。 |
| **有效多数**（`classic`） | 3 人独立评分，每维 0～2 分，总分 ≥ 5 且各维均非零才计票。自动归因要求同一问题至少两张有效票确认相同责任方。单人发现的具体疑点需要复核。 |
| **受控反馈** | 按问题传回原始条款号、现象分类和约定的信号数值。RTL 实现问题可附有效的编码条款号。验证源码、参考模型和完整测试计划不得传给设计侧。 |

### 1.3 使用前先记这 5 条铁律

1. **输入文档：SPEC 必填，其余三份按需提供**。《Block 需求》《设计约束》《验证约束》三份文档可不提供（在配置中填 `null` 或直接省略），不需要建空文件。但**文件可选不等于必要信息可缺失**——比如覆盖率门槛、关键功能行为如果没在 SPEC 里写清，流程仍会报错并请你补进 SPEC，Agent 不会替你拍板。
2. **用 YAML 编写配置**。`config/` 中的配置都支持缩进、列表和 `#` 注释。运行时生成的 JSON 文件由框架维护。
3. **操作入口：一切走 `framework/harness.py`**。不要直接运行内部阶段脚本，也不要手动修改 `state/`、`runs/`、`history/` 里的文件。
4. **认清两层“通过”**：`doctor` 显示 `ready: true` 只代表静态配置没漏项，不代表镜像能起、账号能登或 EDA 许可证可用；流程变成 `COMPLETE` 或命令返回 `0` 只代表流程跑完了，**电路到底合不合格，必须看 `delivery/<run_id>/acceptance.json` 里的 `acceptance_status`**。
5. **严守设计与验证隔离**：人工排查时可以看全部文件，但往设计侧回传信息时必须走受控反馈格式，不能把验证代码或测试计划贴给设计侧。

---

## 2. 从零上手：跑通一个 Block

本章用虚拟模块 **`dma_demo`** 演示完整部署与运行路径：

> 放好框架 → `init` 初始化 → 放入 SPEC → 准备外部镜像与适配器 → 填写 CLI 和部署配置 → `doctor` 静态体检 → `isolation-probe` 容器探测 → 单步试跑 → 连续跑完 → 查看交付。

> **还没准备好真实 Agent 或 EDA 环境？** 可以直接跳到 [2.11 无环境体验：跑一次本地模拟演示](#211-无环境体验跑一次本地模拟演示)，用 Python 3.9+ 和 PyYAML 在本地观察一遍“失败 → 自动修复 → 回归 → 交付”的完整控制流程。

下面假设你在 Linux 开发机（用户名 `chip`）上，把工程放在 `/home/chip/harness-project/`。实际使用时换成你自己的路径即可；除第 1 步复制工程外，后续所有命令都在工程根目录执行。

### 2.1 第 1 步：放好共享框架 `framework/`

假设工程包已解压在 `/home/chip/Downloads/harness-project/`，把它复制到目标目录并检查环境：

```sh
cp -R /home/chip/Downloads/harness-project /home/chip/harness-project
cd /home/chip/harness-project
pwd
ls framework/harness.py framework/config
python3 --version
python3 -m pip install -r framework/requirements.txt
python3 framework/harness.py --version
```

确认以下三点：
- `pwd` 为 `/home/chip/harness-project`；
- Python 版本 ≥ 3.9，宿主机已安装 PyYAML 6.x。升级旧版框架时也要执行上面的依赖安装命令。Agent 和 EDA 容器无需为此安装 PyYAML。
- `harness.py --version` 输出 `0.3.0`。

工程根目录由共享框架 `framework/` 和模块目录 `blocks/` 同级组成。以后新建多个 Block 时，都共用同一份 `framework/`；配置某个模块时，只改该模块自己的 `blocks/<模块名>/config/`，不要改共享模板 `framework/config/`。

### 2.2 第 2 步：用 `init` 初始化模块目录

按部署环境选择一条初始化命令，两个示例使用同一个目标目录。

```sh
# Fastone 上使用 GPT 评审方案和最终交付
python3 framework/harness.py init --block blocks/dma_demo --name dma_demo --flow collab --cli-profile ppaibb-gpt

# Docker 或 Podman 直连部署，按下文配置并关闭独立评审
python3 framework/harness.py init --block blocks/dma_demo --name dma_demo
```

`--cli-profile` 是 `init` 的选项。省略它会生成空白凭据模板，评审开关仍然默认开启。已有 Block 请按[模型路由说明](docs/reviewer-routing.md)更新私有配置。

- `--block`：决定文件夹建在哪里（相对当前目录）；
- `--name` 指定模块名，写入配置文件的 `block_id`。
- 可选的 `--flow` 设置新 Block 的流程。普通初始化默认 `collab-direct`，`--assured` 固定使用 `classic`。

命令会返回 `block_id: dma_demo`、绝对路径和 `status: INITIALIZED_NOT_READY`，并自动生成以下目录骨架（如果目录已存在，会拒绝覆盖）：

```text
blocks/dma_demo/
├── config/                  # 本地 CLI 配置和 5 份部署配置
│   ├── cli.yaml             # API 网关、密钥、CLI 和可选模型，禁止提交
│   ├── project.yaml
│   ├── agents.yaml
│   ├── tools.yaml
│   ├── workflow.yaml
│   └── retention.yaml
├── inputs/
│   └── BlockSPEC.md         # 唯一自动生成的输入占位文件
├── workspaces/              # 后续存放隔离执行工作区
├── state/                   # 后续存放运行状态、锁与探针日志
├── runs/                    # 后续存放每轮运行的文档、代码快照与证据
├── delivery/                # 后续存放最终冻结交付包
└── history/                 # 后续存放内容去重历史库
```

此时尚未创建正式运行（`run_id` 和 `state/state.json` 会在首次 `run` 时生成）。

### 2.3 第 3 步：放入规格文档 `BlockSPEC.md`（按需启用可选文档）

先把人工确认好的规格说明书整理成 UTF-8 编码的 Markdown 文件（飞书文档需先导出为完整正文，工具不会自动下载链接或转换 Word/PDF），然后复制到 `inputs/`：

```sh
cp /home/chip/spec-source/dma_demo/BlockSPEC.md blocks/dma_demo/inputs/BlockSPEC.md
ls -l blocks/dma_demo/inputs
```

**如果只提供 SPEC**，请保留 `blocks/dma_demo/config/project.yaml` 中默认的 `inputs` 字段。其余三项设为 `null` 或省略都表示不提供。

```yaml
inputs:
  requirements: null
  spec: inputs/BlockSPEC.md
  design_constraints: null
  verification_constraints: null
```

> 注意：上面只是 `project.yaml` 里的 `inputs` 字段片段，不要用它覆盖整个 `project.yaml`。

**如果额外提供其他文档**：把对应文件复制到 `inputs/`，并把 `project.yaml` 中对应键的 `null` 改成相对 `blocks/dma_demo/` 的路径。例如额外启用《设计约束》：

```sh
cp /home/chip/spec-source/dma_demo/设计约束.md blocks/dma_demo/inputs/设计约束.md
python3 -B - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, 'framework')
from capabilities.artifacts import read_config, write_config
path = Path('blocks/dma_demo/config/project.yaml')
data = read_config(path)
data['inputs']['design_constraints'] = 'inputs/设计约束.md'
write_config(path, data)
PY
```

四类输入文档的启用规则一览：

| 文档类别 | 配置键 | 推荐路径 | 不提供时的处理方式 |
| --- | --- | --- | --- |
| **Block SPEC** | `inputs.spec` | `inputs/BlockSPEC.md` | **必填**，缺少无法启动 |
| **Block 需求** | `inputs.requirements` | `inputs/Block需求.md` | 按 SPEC 验证；报告中明确标注“未提供独立上游需求”，不宣称已验证上游需求 |
| **设计约束** | `inputs.design_constraints` | `inputs/设计约束.md` | 执行 SPEC 中已写的约束，不凭空编造额外约束 |
| **验证约束** | `inputs.verification_constraints` | `inputs/验证约束.md` | 按 SPEC 制定验证方案；自检和两类覆盖率仍需有明确标准，缺门槛时会上报人工 |

**踩坑提醒**：
- **只拷贝文件不改配置，文件不会生效**（`doctor` 会在 `ignored_unconfigured_files` 里提醒你）；反过来，配置里写了路径但文件丢失、为空或仍含“待填写”占位符，会直接报输入错误。
- **首次 `run` 之前**，随时改文档和路径再跑 `doctor` 即可；**首次 `run` 之后**再增删或修改输入文档，属于基线变更，需要按 [5.4 场景 A](#场景-a修改原始输入文档后继续) 重新确认基线。

#### 输入文档的本地附图

可在 `project.yaml` 里添加与 `inputs` 同级的 `input_images`。只为已启用的来源列出附图。

```yaml
input_images:
  spec: [spec-01.png]
  requirements: [requirements-01.jpg]
```

将图片放在 `inputs/assets/`，在相应 Markdown 中用 `![示意图](assets/spec-01.png)` 引用。文件名以来源键和短横线开头，余下部分用英文字母、数字、下划线或短横线，扩展名为 `.png` 或 `.jpg`。框架只读取显式列出的文件，按正文的角色授权分发，图片内容参与输入基线校验。未配置时维持纯文本输入。

### 2.4 第 4 步：准备外部运行环境（镜像、网络、认证与适配器）

Fastone 用户请先看 [Singularity 与 Slurm 部署说明](IMPLEMENTATION.md#fastone-runtime)。GPT 评审依赖 Singularity 宿主代理核对模型身份。下面的 Docker 示例使用直连部署。

`init` 只建骨架。跑真实任务前，先确认本机容器服务正常（`docker version` / `docker info`），并准备好下表 6 项外部依赖（若团队已有现成部署，直接向运维获取对应镜像摘要、网络名、认证方式和适配器即可）：

| 准备项 | 填到哪里 / 放到哪里 | 就绪条件 |
| --- | --- | --- |
| **Agent 容器镜像** | `agents.yaml` 的 `image` | 内含 Python 3 与匹配架构的 Linux Codex CLI；配置必须写 `镜像名@sha256:64位摘要` 且已在本机存在（不能只写 tag） |
| **EDA 容器镜像** | `tools.yaml` 的 `image` | 内含 Python 3、VCS 等实际仿真工具与运行库；同样须写 `镜像名@sha256:摘要` 且已在本机存在 |
| **Agent 受控网络** | `agents.yaml` 的 `network` | 事先建好并限制出口只通模型服务；配置文件里的 `network_reviewed: true` 只是人工确认标记，不会自动建网或配防火墙 |
| **EDA 受控网络** | `tools.yaml` 的 `network` | 能访问所需许可证服务；如果工具完全离线，直接填 `none` |
| **Agent 认证** | [`config/cli.yaml`](#agent-auth) | 宿主机保存私有网关凭据，框架负责启动所选 CLI |
| **EDA 工具适配器** | `framework/adapters/vcs_adapter.py` | 内置适配器执行 VCS 编译、仿真、自检和 URG 覆盖率采集 |

四个工具共用入口 `["python3", "/adapters/vcs_adapter.py"]`。选择该入口后，框架会向相应角色说明工程交付格式，自动将本轮仿真目录只读挂载给覆盖率任务。适配器要求独立的 Verilog/SystemVerilog 源文件和 `engineering/verification/vcs.json`。自定义工具请使用独立文件名，避免触发内置适配器专用约定。

宿主机上的 `framework/adapters/` 会以只读方式挂载到 EDA 容器里的 `/adapters/`，因此下面配置里的命令统一写 `/adapters/vcs_adapter.py`。需要自己构建镜像或编写适配器时，分别参考 `framework/containers/` 下的 Dockerfile 和 [工程实现说明书 · 第 6 章](IMPLEMENTATION.md#6-eda-执行与工具适配合同)。

### 2.5 第 5 步：配置本 Block 的 CLI 和运行环境

需要修改的文件都在 `/home/chip/harness-project/blocks/dma_demo/config/`（每个字段的完整解释见 [第 4 章](#4-配置文件参考手册)）：

| 配置文件 | 这一步改什么 |
| --- | --- |
| `project.yaml` | 填好 `max_agent_calls`（最大 Agent 调用次数）和 `max_storage_bytes`（总存储上限）；`block_id`、版本号和默认 `inputs` 保持不变 |
| `cli.yaml` | 用户填写 CLI、API 网关和凭据来源。可选填模型 ID |
| `agents.yaml` | 部署者填写容器运行时、镜像摘要、受控网络、超时时间和资源配额 |
| `tools.yaml` | 填入容器运行时、镜像摘要、网络、4 个基础工具的适配命令与超时时间；如需许可证服务器环境变量，填在 `environment` 里 |
| `workflow.yaml` | `flow` 默认 `collab-direct`，保留 `paired_reviews: true`。关闭评审的 Docker 示例须显式选择 `collab` |
| `retention.yaml` | 首次运行保持默认策略（保留已引用证据，不自动删证据） |
| `scope.yaml` | 启用[严格条款验收](docs/assurance.md)时，由项目负责人确认必验条款、覆盖率门槛和回归组合 |

<a id="agent-auth"></a>
#### 配置 CLI 和网关

新建 Block 时，`init` 会生成权限为 `0600` 的 `blocks/<模块名>/config/cli.yaml`。使用 ppaibb 双密钥模板时，两把密钥都在仓库外保存。下例为兼容的单密钥配置。

```yaml
cli: codex
api_base_url: https://gateway.example.com/v1
api_key: "YOUR_API_KEY"
```

| 字段 | 用法 |
| --- | --- |
| `cli` | 必填，当前只支持 `codex`。其他值会在启动前报错 |
| `api_base_url` | 必填，使用支持 Bearer 认证和流式 Responses API 的 HTTPS 网关。可保留路径前缀，缺少 `/v1` 时自动补齐。不要加 `/responses`、查询参数或凭据 |
| `api_key` | 使用个人文件时设为 `null`。其他配置填写网关密钥正文，省去 `Bearer ` 前缀 |
| `api_key_source` | `ppaibb_personal` 使 ppaibb 的 GPT 角色读取仓库外的 `~/.config/auto-chip/ppaibb-api-key`。不能同时填写密钥正文 |
| `model` | 可选。省略或填 `null` 时由框架指定 `gpt-6.3-astra`。要切换模型，可添加 `model: gpt-5.4`，填写网关支持的实际 ID |
| `reviewer_models` | 独立 `collab` 评审只需列出一个 GPT。旧列表按顺序选首个 GPT。`classic` 严格三模型使用三个不同的模型 ID |
| `reviewer_api_key_env` | 仅 `classic` 多模型模板中的 Gemini 评审需单独绑定凭据。GPT 单席模板省略此字段 |
| `response_model_prefix` | 可选。仅当网关给响应模型 ID 固定增加命名空间时填写，详见[身份核验](docs/reviewer-routing.md)。默认精确匹配请求 ID |
| `response_model_prefixes` | 可选。按请求模型 ID 单独设置响应前缀，与统一前缀二选一 |

使用 [`ppaibb-gpt` 模板](docs/reviewer-routing.md)时，普通角色和 GPT 评审都读取 `~/.config/auto-chip/ppaibb-api-key`。文件留在仓库外，权限为 `0600` 或 `0400`。使用旧 `ppaibb-gemini` 配置运行独立 `collab` 也只派发首个 GPT。严格三模型 `classic` 的凭据配置见[路由说明](docs/reviewer-routing.md)。

框架会启动 `codex exec`，配置 Responses 接口、角色会话、沙箱、超时和提交格式。无需安装 `aicli`、运行 `aicli init` 或改动 `agents.yaml` 的认证设置。容器内仍需有 Linux 版 Codex CLI。运行真实项目还要配好镜像、受控网络和 EDA 环境。

**从旧项目升级**时可继续使用 `config/cli.json`。需要改用 YAML 时，将同一份私有配置改名为 `cli.yaml`，保留原权限，再按需改写内容。两种文件同时存在会报错。以下命令仅在两种配置都不存在时创建空白模板。

```sh
dir=blocks/dma_demo/config
if [ ! -e "$dir/cli.yaml" ] && [ ! -L "$dir/cli.yaml" ] &&
   [ ! -e "$dir/cli.json" ] && [ ! -L "$dir/cli.json" ]; then
    install -m 600 framework/config/cli.yaml.example "$dir/cli.yaml"
fi
```

**凭据保护。** `cli.yaml` 在宿主机上以明文保存，须由当前用户持有且只允许本人访问。共享仓库只保留[无密钥的模板](framework/config/)。本项目的 `.gitignore` 已排除实际配置文件。不要把它用作 SPEC、放进容器镜像、复制到其他仓库或发到聊天里。框架不把密钥写进基线快照、启动参数、作业签名或交付配置。

**优先级。** 填好的 `cli.yaml` 指定网关、凭据来源和模型。填写不完整、权限过宽或 CLI 不支持会报错。仅在文件缺失或保留初始空模板时，框架沿用 `agents.yaml` 的原有认证方式，见 [4.4 节](#44-agentsyaml-专有字段)。

`doctor` 只进行静态检查，不请求网关。密钥有效期、网关可达性和模型权限还需通过真实任务验证。

#### 批量配置部署环境

下列脚本仅用于 Docker 单模型部署，使用上面的单密钥配置。它会修改 `project.yaml`、`agents.yaml`、`tools.yaml`，并在 `workflow.yaml` 关闭评审。Fastone 的 GPT 评审部署请跳过本示例。脚本会重写这些文件，手写注释会丢失。如需保留注释，可直接编辑对应字段。请在部署环境中设置镜像和网络参数。

```sh
export HARNESS_AGENT_IMAGE='替换为Agent镜像名@sha256:真实摘要'
export HARNESS_EDA_IMAGE='替换为EDA镜像名@sha256:真实摘要'
export HARNESS_AGENT_NETWORK='替换为已配置出口限制的模型网络'
export HARNESS_EDA_NETWORK='替换为许可证网络；完全离线时填none'

# 确认两个镜像均已存在于本机
docker image inspect "$HARNESS_AGENT_IMAGE"
docker image inspect "$HARNESS_EDA_IMAGE"
```

确认网络限制与认证方式已落实后，在同一个终端、工程根目录下运行写入脚本（预算和超时数值按团队批准额度调整）：

```sh
# DEMO_REAL_CONFIG_BEGIN
python3 -B - <<'PY'
import os
import sys
from pathlib import Path
sys.path.insert(0, 'framework')
from capabilities.artifacts import read_config, write_config

config = Path('blocks/dma_demo/config')
def update(name, edit):
    path = config / (name + '.yaml')
    data = read_config(path)
    edit(data)
    write_config(path, data)

update('project', lambda d: d.update(max_agent_calls=200, max_storage_bytes=20 * 1024**3))
update('workflow', lambda d: d.update(paired_reviews=False))
update('agents', lambda d: d.update(
    runtime='docker', image=os.environ['HARNESS_AGENT_IMAGE'],
    network=os.environ['HARNESS_AGENT_NETWORK'], network_reviewed=True,
    timeout_seconds=1800,
    memory='4g', cpus='2', pids_limit=256))

def set_tools(d):
    d.update(runtime='docker', image=os.environ['HARNESS_EDA_IMAGE'],
             network=os.environ['HARNESS_EDA_NETWORK'],
             network_reviewed=os.environ['HARNESS_EDA_NETWORK'] != 'none',
             memory='8g', cpus='4', pids_limit=512)
    # 若需要，在 d['environment'] 填写经确认的许可证服务器环境变量。
    # 此处不猜测许可证变量名，也不写认证密钥。
    for tool in ('build', 'verification_selftest', 'simulate', 'coverage'):
        d['tools'][tool] = {
            'enabled': True,
            'command': ['python3', '/adapters/vcs_adapter.py', '--tool', tool,
                        '--job', '{job}', '--result', '{result}'],
            'timeout_seconds': 1800,
        }
update('tools', set_tools)
PY
# DEMO_REAL_CONFIG_END
```

> 使用 Docker/Podman 时，如果 EDA 工具需要许可证环境变量，必须写进 `tools.yaml` 的 `environment` 字段，仅在宿主机终端里 `export` 不会透传进容器。

下一步用 `doctor` 统一检查 Block 的 YAML 配置。

### 2.6 第 6 步：运行静态体检（`doctor`）

```sh
python3 framework/harness.py doctor --block blocks/dma_demo
```

重点看返回 JSON 中的三个字段：
- `ready`：为 `true` 才表示静态准备完成；为 `false` 时根据 `problems` 逐条修改后重跑 `doctor`（尚未首次 `run`，无需 `resume`）。
- `input_scope`：核对四类文档的启用状态（`provided` / `not_provided`）是否符合预期。
- `ignored_unconfigured_files`：如果这里列出了文件，说明你把它放进了 `inputs/` 却忘了在 `project.yaml` 里配路径。

| `doctor` 报错类别 | 去哪里修 |
| --- | --- |
| 原始输入待准备 | 检查 `blocks/dma_demo/inputs/` 下的文档及 `project.yaml` 的 `inputs` 路径 |
| 资源预算未配置 | `blocks/dma_demo/config/project.yaml` |
| Agent 镜像 / 网络 / 认证 / 资源未配置 | `blocks/dma_demo/config/agents.yaml` 及宿主机外部环境 |
| EDA 镜像 / 网络 / 工具命令 / 超时未配置 | `blocks/dma_demo/config/tools.yaml` 及宿主机外部环境 |
| 容器运行时不可用 | 宿主机 Docker / Podman 服务状态与当前用户权限 |

### 2.7 第 7 步：探测容器隔离边界（`isolation-probe`）

```sh
python3 framework/harness.py isolation-probe --block blocks/dma_demo --target both
cat blocks/dma_demo/state/probes/agent/probe.stdout
cat blocks/dma_demo/state/probes/eda/probe.stdout
```

**合格标准**：不要只看命令行退出码，必须确认 `agent` 和 `eda` 两个目标的 `exit_code` 都是 `0`，且各自 `probe.stdout` 里都打印了 `BOUNDARY_PROBE_PASS`。失败时查看同目录的 `probe.stderr`，排查方式见 [5.3 节](#53-容器异常与认证失效排查方法)。

> 探针只验证“容器能启动且读写权限被正确锁死”，不会真正请求大模型或编译仿真电路。

### 2.8 第 8 步：先单步启动（`run --max-steps 1`），核对输入检查结果

```sh
python3 framework/harness.py run --block blocks/dma_demo --max-steps 1
python3 framework/harness.py status --block blocks/dma_demo
```

首次 `run` 会锁定本轮基线、生成 `run_id`，并只执行 1 个内部任务——阶段 1 的输入检查。从 `status` 输出拿到 `run_id` 后，可以查看以下文件：

| 路径（相对 `blocks/dma_demo/`） | 看什么 |
| --- | --- |
| `state/state.json` | 全局状态、任务进度与等待原因 |
| `runs/<run_id>/config.snapshot.json` | 本轮运行实际锁定的配置快照 |
| `runs/<run_id>/documents/共同输入基线.md` | 阶段 1 整理出的本轮输入范围与基线说明 |
| `runs/<run_id>/documents/输入问题清单.md` | SPEC 等输入中的缺项、歧义、冲突及需要人工修改的位置 |
| `runs/<run_id>/tasks/` | 任务定义与 Agent 原始提交；如果上面两份文档没生成，来这里查失败原因 |

如果阶段 1 报出输入问题，必须直接修改 `inputs/` 下的原始文档，再按 [5.4 场景 A](#场景-a修改原始输入文档后继续) 恢复；不能只在 `--resolution` 里口头解释而不改原文。

### 2.9 第 9 步：连续推进设计、验证与修复

确认状态为 `READY` 后，可先在同步、对齐或方案终检后暂停，检查双方材料。

```sh
python3 framework/harness.py run --block blocks/dma_demo --until-stage 2 --max-steps 100
python3 framework/harness.py status --block blocks/dma_demo
```

`--until-stage 2` 只对这一次命令生效。`collab` 在 `3.sync` 通过后返回，尚未开始方案评审或构建。此时消息、白板、问题认领和双方就绪状态都已核对。`classic` 停在 `2.6` 完成后。`hierarchical` 停在 `2.units` 汇合后，所有模块均已通过，顶层尚未启动。若用尽步数，可重复上面的命令。去掉阶段限制后继续运行。

```sh
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

<a id="collab-commands"></a>
#### `collab` 作者怎样交流和认领问题

下列命令由设计或验证 Agent 在各自的任务容器内运行。操作者在宿主机照常使用 `framework/harness.py`。调度器负责传递消息，两位作者各自保留独立的工程目录，无需增加网络连接或共享可写目录。消息、白板和问题处理说明可由另一侧读取，仅填写需要共享的工程约定与判断依据，避免贴入源码、完整测试计划、凭据或私有说明。

| 作者在任务内执行的命令 | 用途 |
| --- | --- |
| `python3 /input/collab.py show` | 查看当前消息、白板条目和问题池 |
| `python3 /input/collab.py wait` | 等待新事件，默认最多 10 秒。可加 `--after 12 --timeout 20`，表示等待编号大于 12 的事件，最多等 20 秒 |
| `python3 /input/collab.py send TEXT` | 给另一位作者发消息。带空格的正文请加引号 |
| `python3 /input/collab.py put KEY TEXT --version N` | 写入白板。新建条目时传 `0`，首版编号为 1。修订已有条目时传当前版本，发现版本冲突时先 `show` 重读 |
| `python3 /input/collab.py confirm KEY VERSION` | 确认对方写入的指定版本。条目有新版本时要重新确认 |
| `python3 /input/collab.py claim ISSUE` | 认领问题池中的一项，双方可以共同认领 |
| `python3 /input/collab.py release ISSUE` | 撤回本侧认领，保留另一侧的认领 |

例如，设计作者先提议一种采样约定，由验证作者核对 SPEC 后确认。

```sh
# 设计作者在自己的任务内执行
python3 /input/collab.py send '复位释放后的第一个上升沿是否就可以采样？'
python3 /input/collab.py put reset_sample '复位释放后的第一个上升沿采样 valid' --version 0

# 验证作者在自己的任务内执行，先核对当前内容与版本
python3 /input/collab.py show
python3 /input/collab.py confirm reset_sample 1
```

双方在一次调用内可以多次读写。写入命令会等待调度器回执，超时后请求仍可能生效，请先用 `show` 核对最新状态。`wait` 到时也会返回快照，检查其中的 `seq` 就能判断是否有新事件。

如果还在等对方回复，可提交 `ready: false` 和问题说明，在下一轮继续。准备提交前再次执行 `show`，阅读最新消息，并在同步文件的 `seen_seq` 填写已读快照的 `seq`。若其后有新的对方消息，调度器会让双方继续同步。

认领时请使用问题池实际返回的 `issue_id`。可以先用 `claim` 表示正在处理，也可以在本轮同步文件中直接用 `fix` 认领并提交。`no_change` 表示本侧不认领并撤回本侧此前的认领。若本侧全部选择 `no_change`，提交时须保持上次仿真所用的本侧工程。若同期方案评审另有指向本侧或双方的阻塞问题，可单独修复，须在同步消息中说明对应条款或场景编号与改动。该修复不改变原调试问题归属。`discuss` 表示需要继续讨论，此时将 `ready` 设为 `false`。调度器会等到所有问题都有作者认领并提交修复，才组织整批复验。详见[协作协议与执行条件](IMPLEMENTATION.md#collab-protocol)。

#### `classic` 的方案修改与评审

1. 设计和验证可以同时修改。框架在同一基线下沿用各自的作者会话，提供本侧上一版完整稿和可编辑副本。作者只改受影响的章节，提交完整文件。
2. 收齐本轮的完整稿后再对齐功能与接口。单侧返修时，另一侧沿用最近的完整稿。若设计重新组合了功能，即使端口不变，验证也要核对组合场景并按需更新方案和验收矩阵。
3. `2.3.judge` 独立读取双方材料，发现遗漏就发回对应侧。对齐后首轮两组都评。复评时，只有本侧材料、共享功能和接口仍匹配有效的通过记录，且判断 Agent 确认不受影响，才可沿用该组结论。
4. `2.4`、`2.5` 可并行评审，各组三人独立投票。复评时每组收到本侧完整材料和自该组上次送审以来的累计差异。先收到修改意见的一侧可先改。`AWAITING_PEER` 表示还在等待另一组结论，下一轮对齐仍要等双方交齐。
5. 两组结论都有效后，`2.6` 对照全部原始输入进行一致性检查。偏差发回 `2.1`、`2.2` 或双方。需要改变 SPEC 时等待用户决定，见第 5.4 节。

#### `classic` 的实现修复

`3.1` 与 `3.2` 可并行，`3.5` 的三位评审员也可同时审阅同一版材料。调度器收齐独立提交后，逐项核对事实与归因。若有争议，先复核再派发。例如 `3.5` 确认两项 RTL 问题和一项验证问题后，`3.1` 一次收到两项，`3.2` 只收到本侧一项。两侧提交完整快照后统一构建、自检、回归和复评。三个问题各计一次修复，分别核对进展与关闭依据。

#### 查看本次运行状态

`--max-steps` 按任务计数。`collab` 的每次作者调用、同步检查和程序裁决分别计步，实测失败时调用 Debug，执行通过时调用独立审查员。方案和出口各需一次 GPT 评审和一次程序裁决，每项各占一步。发送消息或修改白板不会单独占用一步。`classic` 的三位评审员各占一步，程序裁决另占一步。省略该参数或设为 `1` 时只跑一个任务。连续运行时，`config/workflow.yaml` 中的 `max_parallel_agents` 限制同时运行的 Agent 数量。

根据 `status` 返回的状态决定下一步：

| 返回状态 | 下一步怎么做 |
| --- | --- |
| `READY` | 检查是否已到 `--until-stage` 指定的阶段或步数上限，按目标继续 `run`，无需重新初始化 |
| `NEEDS_HUMAN` | 遇到需要人工拍板或修环境的问题，按 [第 5 章](#5-人工介入与故障排查) 处理后先 `resume` 再 `run` |
| `PAUSED` | 之前触发了暂停，先 `resume` 再 `run` |
| `COMPLETE` | 流程全部跑完，去第 10 步查看验收结果 |

<a id="monitor"></a>
#### 打开执行监控网页

在能读取 Block 目录的机器上另开终端，从仓库根目录启动服务。监控服务使用 Python 3.9+ 和 PyYAML。端口可改，默认 8765。

```sh
python3 monitor/server.py --block blocks/dma_demo --port 8088
```

打开 [http://127.0.0.1:8088/](http://127.0.0.1:8088/)。可以在 `init` 后启动，按 Ctrl+C 关闭网页服务不会中断调度。要看第 2.11 节的模拟结果，将路径换成 `blocks/demo_synthetic`。

**先看进度，再查依据**

- 首页打开[流程画布](http://127.0.0.1:8088/#space)。多个模块先看总览，单个模块直接看阶段。点模块名展开阶段，再点阶段展开任务图。点任务查看责任方、每次执行、逐步审批、文件和直接依赖。顶栏「进度看板」可回到[原有总览](http://127.0.0.1:8088/#home)。
- 用滚轮或双指连续缩放，拖空白处平移，点右下角导航图定位。`1`、`2`、`3` 切换总览、阶段和任务图，`0` 适配，`/` 查找模块、阶段、任务号或角色，`Esc` 逐层返回。在任务图拖动卡片可调整位置，手机上先长按。布局只留在当前标签页，点「整理」恢复。移动卡片不改任务依赖。
- 沿连线看先后关系。悬停任务会显示直接依赖，包括主图中省略的重复路径。并排的任务可以并行，执行回放只会把有重叠时间记录的独立任务合并展示。紫色回线指向实际派发的返修任务。点回线看该次退回，也可从「执行回放」选择完整路径或其他轮次。用左右方向键逐步核对，退出回放后恢复同步。
- 在任务图左下角切换「累计耗时」或「Token 用量」，柱长按当前模块已知的最大值比较。「耗时与 Token」可进一步查看执行时间轴、角色、模型、阶段和返修成本。超过 6 个模块时，总览先加载任务索引，选中模块后再加载它的详细报告。
- 打开模块先看当前任务和下一步。计数只含已完成或沿用结果的步骤，跳过的步骤不计入总数。验收通过须有明确的 PASS 结论。独立外测异常单列提醒。选阶段和步骤可以查看执行详情，打开一次交接可按来源筛选材料，只有能核对版本的文件可预览。
- 选一次退回，先看问题、实际分工和复评结论，点「本轮依据」查看原始记录和前后版本。回放按阅读节奏展示，实际历时另列。可暂停、选择任一节点，在节点上按左右方向键切换。回放期间固定同一份记录，返回模块重新同步。减少动态效果可在右上角菜单设置，默认遵循系统偏好。
- 监控只读。完整工作流、协作、评审停机通知设置、质量、用量和画布保留在[工程视图](http://127.0.0.1:8088/inspect#overview)。在模块右上角菜单可以带着当前运行进入。原有 `#canvas`、`#atlas`、`#agents` 等链接仍然可用。

**在结构图和循环展开之间切换**

- 顶部「结构图」保留原有的流程画布，适合从全局查看依赖和返修方向。点[循环展开](http://127.0.0.1:8088/#cards)看同一模块按实际启动时间排开的卡片。点模块名旁的箭头可以换模块。切回结构图再回来，会记住当前标签页中同一次运行的阅读位置。
- 每次进入阶段都有一张卡。退回后重新执行、跨轮、同一任务重新尝试都会留下新记录。比如一个四阶段流程，只在第一轮做需求确认，后两轮都从设计开始，就会排成 4 + 3 + 3 张卡。未启动的候选和跳过的工作不会占位。仅当独立任务的计时区间确实有共同交集时才同一步展示，仍能分别点开。
- 卡内按顺序点亮步骤，交接时卡片向左切换。点标题看本次经过的任务和计量，点小步骤核对当次审批、派发包、用时和 Token。点底部缩略卡从阶段开头看，点紫色「退回」直接看当次裁决。长路径可以按 `/` 查任务名、角色、退回或编号，例如 `#62`。也可以直接打开 `#cards/<模块键>/62`。
- 用空格播放或暂停，左右键逐步看，上下键换卡。可左右滑动卡片、滚动、拖进度条或切换 0.75× 到 3× 的播放速度。已完成的记录第一次进入时从头播放，系统或页面开启「减少动态效果」时保持静止。回放速度只决定阅读节奏，实际耗时见计量记录。
- 正在运行时，页面默认跟随实际派发。手动查看历史不会中断工程执行，点「跟随最新」回到当前步骤。回放、切换视图、查看审批都只读，不会发起任务或批准步骤。

**分析 Infinity 或 Collab 运行**

- [Infinity](#infinity) 在运行中生成阶段。顶部进度、任务图和执行时间轴按实际派发归档。需要查看固定验收依赖时进入工程视图。

- 阶段来自本次运行冻结的工作流。[Collab](framework/workflows/collab.yaml) 有需求与验收标准、设计与验证协作、工程验证、最终验收与交付四个阶段。自定义流程按实际定义展开。历史记录缺少完整阶段表时，画布按任务依赖分组并明确标注。点击阶段标题可看阶段用时和每次派发。
- 「逐步审批」按记录显示双方确认、评审席意见、裁决、复评、转人工和最终验收。切到「所有步骤」可看每一次派发。单审和历史双审按实际报告显示。检查点就绪和恢复调度都不代表人工批准，页面不会提交人工决定。
- 「耗时与 Token」按任务区间合并重叠时间。点时间轴左侧的阶段可展开每次尝试。按角色、模型或阶段查看输入与输出，`≥` 表示仅有部分上报，`—` 表示没有可核对的计量或此步骤不涉及调用。CLI 自报值单列。返修成本已计入总量。
- 「验证质量」可按条款、场景或检查项搜索独立审查依据。「协作记录」可查看双方约定与各轮回复。「任务与文件」保留任务、文件、报告、暂停原因和返修入口。打开详情时保留该次记录，底层有新检查点时会提示更新。

**同时看多条工作流**

同一台机器能读取多个 Block 时，可以重复指定 `--block`，然后打开[流程画布](http://127.0.0.1:8088/)。

```sh
python3 monitor/server.py --block blocks/dma_demo --block blocks/router_demo --port 8088
```

也可以用 `python3 monitor/server.py --blocks-file blocks.txt --port 8088`。UTF-8 清单每行一个已初始化的 Block 目录，相对路径从清单所在目录解析。用单独一行 `[存储系统]` 这样的项目名为后续目录分组。每个分区最多 25 条流。改清单后重启监控即可。每个能访问此服务的人都能查看清单中各 Block 的监控资料，按访问范围分开启动服务。共享主机继续使用下方的私有套接字和 SSH 转发。

需要按工程编号检索和置顶工作流时，打开[多流画布](http://127.0.0.1:8088/#atlas)。

- 缩小看每条流的进度，放大看任务、动作与上下游依赖。点击流程或使用目录进入详情。按 `/` 搜索名称、运行号、阶段、`W001` 流程号或 `A0001` 节点号，按 `0` 回到全图。置顶记录保存在当前浏览器。
- 每个 Agent 或独立评审任务对应一个节点。进度按已结束任务数占非跳过任务数计算，包含工具、调度和已匹配子模块的任务。失败结论和验收状态单独显示。失联或缺报的来源会标记告警。全局画布每 3 秒刷新，聚焦后最多读取附近 20 个运行作业的动作类型。
- 单流详情按登记目录、运行标识和步骤打开，子模块跳转到协作空间。重试保留节点编号。编号只在当前布局内有效。

**查看单条工作流**

执行流程和无限画布读取同一检查点，支持 `classic`、`collab`、`infinity` 和 `hierarchical`，旧检查点保留只读视图。点节点查看步骤、关联任务和公开文件。

- [无限画布](http://127.0.0.1:8088/#canvas) 支持拖动空白处平移、滚轮或双指缩放、拖动节点重新排布。按住 Alt 拖动可解除网格吸附。布局按运行和横竖排布分别保存在本标签页的会话中。「整理」恢复默认布局。右下小地图可拖动定位。聚焦画布后用方向键平移、`+` 和 `-` 缩放、`0` 适配全图。
- 有返修记录时，在画布上选择轮次，用「回放」查看该轮实际经过的步骤。紫色虚线表示退回，金色光点沿交接方向移动。回放不切换文件版本或验收结论。
- 可用 `/` 搜索步骤、角色或公开文件名。「跟随执行」自动定位当前步骤，手动选择后可固定查看。用右上角的专注模式扩大视野，按 Esc 退出。视图操作不影响实际调度。只有带 `DEMO_ONLY.txt` 且已完成的示例可使用「播放动效」。

- 执行时前台页面每秒刷新，其他时候约每 3 秒刷新。`collab` 根据本次运行是否开启评审显示相应节点。`classic` 显示 14 个节点，更早的检查点保留 12 个节点。返工时进度可能回退，流程结束后单独显示验收结论。
- `collab` 的 `3.1`、`3.2` 显示两侧当前工作和认领进度。`3.sync` 显示同步轮次和 Ready 状态。开启评审时，`3.plan` 汇总构建前的方案评审。`3.5.debug` 仅在有实测失败时分析根因，执行通过后启动 `3.5.audit`，由 `3.5` 裁决通过后再进入已启用的 `3.exit` 出口检查。
- 在 `collab` 顶部导航打开 [协作空间](http://127.0.0.1:8088/#collab)。[聊天](http://127.0.0.1:8088/#collab/chat) 按发送顺序显示消息，[白板](http://127.0.0.1:8088/#collab/board) 显示当前约定的版本和确认记录，[问题池](http://127.0.0.1:8088/#collab/pool) 可按批次查看根因、建议处理方、实际认领人和复验状态。
- [独立审查](http://127.0.0.1:8088/#collab/audit) 可按轮次、结论和关键字筛选功能点，查看每个点的依据及关联批次。只有本轮可公开预览的文件提供行号跳转，历史记录保留原定位。
- 协作空间只读。页面会标明「实时记录」或「检查点记录」。若双方都已提交却未开始仿真，先看「待协调」列出的原因，再展开「版本与确认历史」或「认领与复验历史」核对发生了哪些变化。
- `classic` 收齐两份方案后，2.3 卡片依次显示验证提需、设计回应、验证确认。`classic` 的独立判断位于 2.3 出口，卡片显示调度器最终确定的评审范围。2.4 与 2.5 并排显示，复用批准的组计入完成进度，蓝色虚线表示该组沿用已核对的原票。复用不会产生本轮评审调用。
- `classic` 两组结论有效后进入 2.6 全量一致性检查。终检通过且停在阶段边界时显示「方案已冻结 · 待继续」。需要用户决定是否修改 SPEC 时，页面标明暂停原因，处理方式见第 5 章。
- 蓝色波形表示正在处理，紫色跳点表示思考，绿色对勾表示完成。金色光点沿流程线表示任务交接，流向右侧时表示发布了新文件。点评审节点可以看各个在执行席位的状态。
- 紫色虚线从对齐、独立判断、评审或终检指向退回的步骤。出现回路后，流程图顶部显示轮次和本轮实际走过的路径。用左右箭头切换轮次，点「回放路径」逐步点亮卡片。回放时进度和文件保持当前版本，悬停卡片可查看所选轮次的路径。
- 回路依据裁决和目标任务的启动事件识别。同批退回两侧记为一轮，未启动的决定不画线。复核和追加种子显示为自环，人工回退需要原等待检查点可读。这里的轮次统计回退过程，各问题的整改次数由调度器单独计算。「已复评」表示再次作出裁决，仍可能继续返工。
- 每张卡片第二行显示本轮进度。方案阶段显示材料、需求和评审收件数，工程阶段显示文件和自检数。3.4 的“已测”按验收矩阵中的必测检查点去重统计，失败也算已测。点开卡片可查看通过数。功能覆盖率和代码覆盖率来自覆盖率工具，缺数据时显示 `—`。
- 多配置、多种子运行中，“上报”统计各组合的检查记录。一个检查点在全部组合都有结果才算已测。覆盖率取各目标和组合中的最低值。追加种子时先显示增量，结束后显示合并结果。
- 执行中的数量仅供观察。监控读取当前尝试的工具结果和 VCS 日志里完整的 `HARNESS_CHECK` 行。每次每步最多采样前 128 个组合、共 4 MiB，大日志仅读取开头和末尾。工具尚未写出、日志缓冲或超出采样范围时，进度可能滞后。结束后改用完整检查点中的执行报告。
- Fastone 上只按本次作业状态和 CLI 输出中已写完的事件类型细分活动。只有明确的推理开始事件才会显示“思考中”，缺少事件时显示“处理中”。页面不返回 Agent 日志、推理内容或工具参数。交接动效依据检查点变化，不能用来判断网络请求何时发出。
- 运行完成的合成示例可以点击“播放动效”，或在网址后加 `?replay=1` 自动播放。对包含修复的合成示例，加 `?replay=loop` 可直接从首次退回前的结果评审开始。演示按预设节奏展示各类活动，真实 Block 不提供模拟播放。
- 将鼠标悬停在卡片上，或用 Tab 键聚焦，可查看当前步骤的职责、运行摘要和关键文件。摘要随进度更新，移开鼠标或按 Esc 收起。
- 点击顶部 [Agent 交互](http://127.0.0.1:8088/#agents) 查看交接时间线，也可点流程卡片后选「查看交互」。可按收发步骤筛选。`collab` 可按查因、审查和批次筛选，`classic` 可查评审。点记录查看各方提供的材料、任务摘要和需提交的成果。右侧「+N」表示还有 N 个来源，评审席位使用相同材料时合并显示。新记录到达时保留手动选中的交接。
- 交接按任务启动时间排列。服务核对本次任务包与启动检查点，用材料名和版本匹配当时的提供方。记录反映调度器下发的授权材料，不能证明 Agent 何时读取。只展示可公开给监控人员的材料名、受控反馈摘要和裁决结果。历史文件保留名称，带箭头的当前版本可预览。缺失或无法核实的任务包会提示并略过。合成示例可以用 `?replay=loop#agents` 查看返工时的交接。
- 点击顶部 [用量与耗时](http://127.0.0.1:8088/#metrics) 查看本次运行的 Token 总量、各模型的输入与输出、调用次数和占比。两组评审的重叠时间按两组实际调度区间的交集计算。评估整体提速还需比较相同任务的总耗时。悬停流程卡片也能看到该步骤的累计用量和耗时。展开时间轴中的步骤，可查看每轮任务、评审席位、模型、起止时间和作业耗时。
- Token 按网关上报的输入和输出累计，通常在作业结束后更新。同一作业的副本只计一次，返工和重试分别计入。缺失值显示为 `—`，`≥` 表示只统计到部分用量。模型身份无法核实时单独归类。直连 CLI 的单次自报值只在步骤详情中供参考，不计入总量。
- 总历时从运行启动算起，包含等待。暂停、等待人工或分步停止时，计时停在最近检查点，恢复后计入中间间隔。2.6 冻结后单列第二阶段历时，从本版输入首次启动 2.1 或 2.2 算到终检通过，包含返修和等待。表内执行耗时按调度记录合并重叠区间，含同批任务等待收件的时间。单个作业的起止时间由执行环境记录，两者可能不同。
- 点流程节点筛选右侧文件，点文件预览方案、RTL、验证代码、报告或交付清单。只展示当前轮已发布的选定文本，单份预览最多 256 KiB。原始日志、波形、私有配置和工作区不通过网页提供。
- 在执行流程面板点 [RTL 关系图](http://127.0.0.1:8088/#rtl)，按信号或名称前缀查看端口，点声明或引用行号定位源码。存在实例时可切换到「实例层次」，选中上下级查看端口接线。端口分组仅用于浏览。按当前已发布设计的 Verilog / SystemVerilog 声明提取结构，不展开宏和生成循环，不进行综合。单个文件最多 256 KiB，最多读取 64 份文件、合计 2 MiB，每个端口最多列 20 处引用。
- 独立 `collab` 的监控页显示当前评审轮次、必修项和建议。达到上限时页面会保留暂停提醒。使用支持通知的浏览器，在 localhost 或 HTTPS 页面点击「开启停机通知」并允许通知，保持监控页打开即可收到桌面提醒。浏览器未授权或页面关闭时不会推送。
- `collab` 可打开 [协作时间轴](http://127.0.0.1:8088/#reviews) 查看设计、验证、Debug 和独立审查任务的执行时间。单次任务中的消息收发不会增加 Agent 调用次数。
- `classic` 可在用量与耗时中打开 [评审时间轴](http://127.0.0.1:8088/#reviews)，可按设计方案、验证方案和结果评审分别查看三席调度记录。点时间条可查单次起止、模型、Token 与作业耗时。评审历时合并重叠区间，包括返工与重试，排除本地裁决及复用。调度区间无法直接推断模型推理时间或并行可节省时间。
- 点开「运行健康度」查看当前任务、Slurm 作业号、作业最近信号、上次收件、人工等待、失败重试和 Agent 额度。运行完成后此入口收进顶部摘要。没有可核实的信号时显示未知。页面刷新或日志写入均不能证明任务已完成。重试与评审要求的返工分开统计。
- 在流程图上选中一轮后点「前后对比」，或打开 [最近一轮](http://127.0.0.1:8088/#loop)。查看退回原因、两次裁决、全流程未决问题的变化、该轮任务发布的文件变化、历时和 Token。轮次有重叠时不可直接相加。未复评或缺失历史检查点时不会用最终数据替代。
- 点「文件变化」下的文件名，左侧红色为变更前，右侧绿色为变更后。用顶部下拉框切换同轮文件，用上下箭头跳转变更段，点省略行可局部展开，也可切到「全文」。链接可直接打开该轮该文件。对比只读取已结束轮次中允许预览的历史文件，逐份校验内容摘要。单侧限 UTF-8 文本 2 MiB、16,000 行。超限、缺失或校验失败时不会截断比较或用当前版本补齐。
- 自动报告的差异默认折叠只有执行编号、时间、证据路径中的轮次、内容摘要发生变化的行。「显示原始变更」与「全文」均能还原这些行。增删计数保留原始值，源码和报告中的指标变更始终可见。
- [质量与收敛](http://127.0.0.1:8088/#quality) 在总览顶部单列独立故障实验的漏检样本，汇总需求和检查点的通过情况、实测映射、覆盖目标和问题。`collab` 还显示同步、调试、独立审查和批次返修情况，`classic` 在评审裁决后显示各席结论。冻结 URG 报告中的其他覆盖指标作为观察项展示。
- [需求追踪](http://127.0.0.1:8088/#requirements) 可按编号、验证方案摘录、检查点和问题编号搜索。展开检查项可看配置、种子及测试台上报的激活次数。点关联问题查看派发、修复记录、文件差异、复评和整轮开销。只有历史文件版本与原评审一致，才定位到左侧原行号。右侧修复记录只关联明确引用该问题编号的改动。复验报告和投票反映整轮结果。
- [Loop 投入与收益](http://127.0.0.1:8088/#returns) 可按复核、修订与修复等类型查看裁决变化和问题关闭情况。合计历时合并时间区间，Token 以任务启动事件去重，仅计已上报的作业。文件按每轮可见的变动次数统计，未决数来自全流程。
- [独立故障注入](docs/assurance.md#独立评估)完成后，启动时可加 `--benchmark /path/to/assessment/report.json`，只作用于第一个 Block。质量页核对单工程的运行号、输入、范围和冻结快照。只由其他检查器报错的样本计入目标检查器漏检，等价与证据不足的样本单列。
- [RTL8 独立测评](benchmarks/rtl8/README.md)生成的 `scores.json` 用 `--scores /path/to/result/scores.json` 传入。每个 Block 单独匹配运行号、正式流程、SPEC、批准快照和设计文件摘要。多流画布会标出需要复核的外测结果，点击流程详情可跳转到质量页查看题号、评分器版本、端口比对结论和 RTL 得分。自检、无状态交付包、重复记录和过期数据不能充当本次成绩。两种报告都在启动时读取，换报告后重启监控即可。外部实验不修改验收结论。
- 页面供获准同时查看设计与验证材料的人员使用。服务只监听本机，不提供调度操作。若 Block 在远程服务器上，在服务器启动上述命令，然后在本机执行 `ssh -N -L 8088:127.0.0.1:8088 user@server`，把 `user@server` 换成实际 SSH 地址，再打开同一网址。

在 Fastone 等多人共享的主机上，建议用私有 Unix 套接字。先在远端创建仅本人可用的目录，然后启动服务。

```sh
runtime=$(mktemp -d /tmp/auto-chip.XXXXXXXX)
echo "$runtime/monitor.sock"
python3.12 -B monitor/server.py --block blocks/dma_demo --socket "$runtime/monitor.sock"
```

将下方示例中的套接字路径替换为上一步输出的绝对路径，在本地执行转发命令并访问 [本地监控](http://127.0.0.1:8877/)。

```sh
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:8877:/tmp/auto-chip.XXXXXXXX/monitor.sock fastone
```

网页服务独立放在 `monitor/`，不会改变 `framework/` 的版本哈希。已有部署可以单独复制该目录。独立部署时请在运行监控的 Python 环境中执行 `python3 -m pip install "PyYAML>=6.0,<7"`。运行监控测试用 `python3 -B -m unittest discover -s monitor -v` 和 `node --test monitor/test_*.cjs`。
### 第三轮停机时接收飞书私信

在已登录本人飞书账号且机器人具有私信权限的电脑上运行 `python3 -B framework/feishu_review.py --enable`。命令只预演收件人和消息，绑定信息保存在本机 `~/.config/auto-chip/feishu-review/`，不保存飞书密钥。换账号后会停止发送。用 `--disable` 解除绑定。

本机 `harness.py run` 在独立 `collab` 第三轮仍有必修问题、保存 `review_limit` 停机记录后，由机器人私信本人。消息只含停机提示、运行编号和查看说明的指引。仅有建议、正常交付、技术故障、演示和提前暂停均不发信。`status` 和网页查询只读。

Fastone 运行时可保留上面的 SSH 转发，在本机另开一个终端执行以下命令。把示例运行编号换成目标监控页的编号。无需在远端配置飞书，也无需保持浏览器打开。

```sh
python3 -B monitor/feishu_watch.py --port 8877 --run-id run-0123456789abcdef
```

保持本机转发和监听进程运行。监听器只读取指定运行，正常完成或尝试发信后退出。连续 5 次连接失败会退出，恢复转发后可重新启动。加 `--dry-run` 可预演。单个运行使用同一份本机回执和飞书幂等键。`sent` 表示请求成功，`already_sent` 表示已发送，`disabled` 表示本机未启用，`account_changed` 表示账号不匹配，`failed` 或 `unconfirmed` 时请查看监控页。发信失败不会重启评审，也不会自动重复发信。


### 2.10 第 10 步：查看报告、代码与最终交付包

从 `status` 获取 `run_id`，主要成果都在这里：

| 想看什么 | 文件位置（相对工程根目录） |
| --- | --- |
| **最终验收结论（机器可读）** | `blocks/dma_demo/delivery/<run_id>/acceptance.json`（重点看 `acceptance_status`） |
| **Block 验收报告（人读）** | `blocks/dma_demo/delivery/<run_id>/Block验收报告.md` |
| **完整冻结交付包与复现入口** | `blocks/dma_demo/delivery/<run_id>/` |
| 方案、接口约定、执行与覆盖率、修复记录 | `blocks/dma_demo/runs/<run_id>/documents/` |
| `collab` 独立审查 | `runs/<run_id>/interface/spec-audit.json` 保存本轮审查提交。通过后在 `runs/<run_id>/documents/独立功能点审查报告.md` 查看每轮结论与定位 |
| `collab` 评审 | `runs/<run_id>/interface/` 下的 `3.plan.*.json` 和 `3.exit.*.json` 保存本轮报告。`batches/pair-*/result.json` 按次保留汇总，每次汇总时更新 `documents/评审记录.md` 和 `interface/paired-reviews.json`，含中途暂停的轮次。`status` 的 `paired_reviews.latest_issues` 单独列出最近一次评审意见，和原有 Debug 问题池分开。交付时在 `Block验收报告.md` 的“必要检查与自检”中查看 `assurance.paired_reviews` |
| `collab` 协作记录 | 执行中可查看 `state/state.json` 的 `collab` 段。通过后在 `runs/<run_id>/documents/协作与根因分析报告.md` 查看异步消息与变更记录、共享白板、问题池、根因批次和最终复验结果 |
| `classic` 的对齐记录 | `blocks/dma_demo/runs/<run_id>/interface/` 下的 `alignment.json`。`classic` 另有 `plan-judge.json` 和 `plan-audit.json` |
| 正式设计与验证工程代码 | `blocks/dma_demo/runs/<run_id>/engineering/` |
| `classic` 的三席独立投票记录 | `blocks/dma_demo/runs/<run_id>/reviews/` |
| 工具日志、波形与冻结证据 | `blocks/dma_demo/runs/<run_id>/evidence/` |

再次提醒：`COMPLETE` 不等于芯片达标，务必核对 `acceptance.json` 的 `acceptance_status` 以及验收报告里的遗留问题、覆盖率与输入范围。

做下一个 Block 时，只需换新的 `--block` 和 `--name`，重复 2.2～2.10 步即可继续复用同一份 `framework/`。

### 2.11 无环境体验：跑一次本地模拟演示

如果手头还没有容器、大模型账号或商业 EDA 工具，可以先用框架自带的合成后端在本地完整走一遍控制流程。

**1. 跑框架单元测试（确认本地环境正常）**：

```sh
python3 --version
python3 -m pip install -r framework/requirements.txt
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s framework/tests -v
```

看到 `OK` 即表示调度、隔离参数、证据冻结与恢复逻辑的单元测试全部通过。

**2. 本地演示两个问题如何合成一批修复**

默认 [`collab` 演示](framework/tests/collab_demo.py) 使用框架自带的协作命令，工程和仿真数据由合成后端生成。两位作者各调用三次，Debug 调用一次，独立审查员调用两次。演示还模拟三次 GPT 方案评审和一次 GPT 出口评审，评审报告预设通过，不调用真实模型。

| 环节 | 可观察的结果 |
| --- | --- |
| 首次协作 | 双方确认复位释放、采样时刻和计数回卷三项约定。验证作者修改采样时刻，设计作者确认第 2 版 |
| 首次回归 | 首拍计数滞后导致 `CHK-001` 失败。缺少回卷边界激励，代码覆盖率为 78%，低于演示门槛 90% |
| 问题认领 | Debug 一次提交两个根因，调度器把它们放入问题池。设计作者认领首拍问题，验证作者认领覆盖缺口 |
| 批量复验 | 两项合并复验一次，检查通过、代码覆盖率达到 100% |
| 首次审查 | 审查员发现 `ready=0` 时 TB 未比较计数值。第二批问题由验证侧认领并修复 |
| 全量复审 | 第三次仿真通过后重新核对全部功能点，确认无握手时也会比较，关单并进入阶段 4 |

下方脚本默认创建 `blocks/demo_synthetic/`，不会覆盖已有目录。比较其他流程时，在执行前通过 `export HARNESS_DEMO_FLOW=classic` 选择流程，并用 `export HARNESS_DEMO_BLOCK=blocks/demo_classic` 等指定新的输出目录。`classic` 沿用原来的单问题修复示例。

```sh
# DEMO_SYNTHETIC_BEGIN
PYTHONDONTWRITEBYTECODE=1 python3 - <<'PY'
import json
import os
import sys
from pathlib import Path

root = Path.cwd()
framework = root / 'framework'
sys.path.insert(0, str(framework))
sys.path.insert(0, str(framework / 'tests'))
from engine.controller import Controller
from capabilities.artifacts import read_config, write_config, lock
from test_harness import SyntheticBackend
from collab_demo import DemoBackend

block = Path(os.environ.get('HARNESS_DEMO_BLOCK', str(root / 'blocks/demo_synthetic'))).resolve()
if block.exists():
    raise SystemExit('Demo 目录已存在，请使用新目录：' + str(block))
backend = SyntheticBackend(fail_rounds=1) if os.environ.get('HARNESS_DEMO_FLOW') == 'classic' else DemoBackend()
with lock(block):
    controller = Controller(block, framework, backend.agent, backend.eda)
    controller.initialize('demo_synthetic')
    (block / 'DEMO_ONLY.txt').write_text('仅为合成控制流程演示；所有电路、评审和覆盖率结果均非真实验证。\n')
    inputs = {
        'BlockSPEC.md': 'SPEC-001 复位后首拍握手即计数，无握手时保持，计至 255 后再握手回卷到 0。代码覆盖率门槛90%，功能覆盖率95%。正反例及端到端错误注入自检。此文仅为合成示例。',
    }
    for name, text in inputs.items():
        (block / 'inputs' / name).write_text('# ' + Path(name).stem + '\n\n' + text + '\n')
    project = read_config(block / 'config/project.yaml')
    project.update(max_agent_calls=200, max_storage_bytes=128 * 1024 * 1024)
    write_config(block / 'config/project.yaml', project)
    summary = controller.run(max_steps=100, flow=os.environ.get('HARNESS_DEMO_FLOW'))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    assert summary['status'] == 'COMPLETE', summary
    rounds = 3 if summary['flow'] == 'collab' else 2
    assert controller.state['tasks']['3.1']['attempt'] == rounds
    assert backend.regressions == rounds
    if summary['flow'] == 'collab':
        assert backend.agent_calls.count('3.plan.gpt') == 3
        assert backend.agent_calls.count('3.exit.gpt') == 1
        assert not any(key.endswith('.gemini') for key in backend.agent_calls)
        assert backend.agent_calls.count('3.5.debug') == 1
        assert controller.state['tasks']['3.sync']['status'] == 'DONE'
        assert backend.agent_calls.count('3.5.audit') == 2
        assert [row['verdict'] for row in controller.state['collab']['audits']] == ['FAIL', 'PASS']
        print('DEMO_ONLY collab  两项根因同批修复 → 仿真通过 → 审查发现漏检 → 再修复 → 仿真与复审通过 → 交付')
    else:
        print('DEMO_ONLY', summary['flow'], '首次回归失败 → 设计修复 → 再次回归通过 → 交付')
    print('输出目录：', controller.run_dir)
    print('交付目录：', block / 'delivery' / summary['run_id'])
PY
# DEMO_SYNTHETIC_END
```

**3. 查看协作记录与复验结果**

在工程根目录启动只读监控。若改过输出目录，请将 `--block` 改为对应路径。

```sh
python3 monitor/server.py --block blocks/demo_synthetic --port 8088
```

默认 `collab` 演示可打开 [协作空间](http://127.0.0.1:8088/#collab) 查看异步聊天和白板版本，再到 [问题池](http://127.0.0.1:8088/#collab/pool) 展开两批问题的「认领与复验历史」。在 [独立审查](http://127.0.0.1:8088/#collab/audit) 对照两次审查的 `POINT-002`，并在 [协作时间轴](http://127.0.0.1:8088/#reviews) 查看各次任务。

也可以从命令行和交付文件核对结果。

- 运行 `python3 framework/harness.py status --block blocks/demo_synthetic` 只读查看状态。
- `state/state.json` 记录当前流程、任务状态和 `3.1` 的两次尝试（`attempt: 2`）。
- `collab` 可在 `runs/<run_id>/documents/协作与根因分析报告.md` 查看三轮同步、白板、异步事件、两批问题的认领与复验结果。`classic` 可查看 `runs/<run_id>/documents/设计修复记录.md`。
- `runs/<run_id>/evidence/` 保存本轮工具记录。两次 `3.4` 的执行历史可在监控页查看。
- `delivery/<run_id>/Block验收报告.md` 与 `DEMO_ONLY.txt` 标明这是合成演示，不能作为真实电路的验收依据。

> 生产 CLI 没有 `--mock` 开关；合成后端仅在上面的 Python 演示脚本中注入，不要对未跑完的 Demo 执行生产 `run`。

---

## 3. 日常命令与状态速查

### 3.1 执行前提

所有命令都在包含 `framework/` 和 `blocks/` 的工程根目录执行，要求 Python 3.9+ 和 PyYAML。同一模块的所有命令，`--block` 必须始终指向同一个目录。

### 3.2 常用命令

| 命令 | 干什么用 | 常用写法 |
| --- | --- | --- |
| `init` | 新建模块目录、私有 `cli.yaml`、5 份部署配置和 `BlockSPEC.md` 占位（已有目录不覆盖） | `python3 framework/harness.py init --block blocks/dma_demo --name dma_demo` |
| `doctor` | 静态检查配置格式、必填项、容器环境和输入文档状态 | `python3 framework/harness.py doctor --block blocks/dma_demo` |
| `scope-draft` | 将[验收范围草稿](docs/assurance.md)输出到终端，默认使用 YAML，可加 `--format json` | `python3 framework/harness.py scope-draft --block blocks/dma_demo` |
| `isolation-probe` | 实际拉起容器探测读写隔离边界（`--target` 可选 `agent` / `eda` / `both`） | `python3 framework/harness.py isolation-probe --block blocks/dma_demo --target both` |
| `run` | 从当前状态继续推进，默认只跑 1 个内部任务 | `python3 framework/harness.py run --block blocks/dma_demo --max-steps 1` |
| `run --flow` | 首次运行时选 `infinity`、`collab`、`classic` 或 `hierarchical` | `python3 framework/harness.py run --block blocks/dma_review --flow classic` |
| `run --max-steps N` | 在预算内连续推进最多 N 个任务（每位评审员也算 1 个任务） | `python3 framework/harness.py run --block blocks/dma_demo --max-steps 100` |
| `run --until-stage N` | `1` 在输入检查后返回，`2` 在双方 Ready、对齐或终检通过后返回，仍受单次步数上限约束 | `python3 framework/harness.py run --block blocks/dma_demo --until-stage 2 --max-steps 100` |
| `status` | 只读查看当前 `run_id`、全局状态、各步骤进度、问题计数和验收结论 | `python3 framework/harness.py status --block blocks/dma_demo` |
| `pause` | 等当前一批任务结束并保存结果后暂停，不强杀工具 | `python3 framework/harness.py pause --block blocks/dma_demo` |
| `resume` | 解除暂停或提交人工处理决定，把状态切回 `READY`（不会自动启动 `run`） | `python3 framework/harness.py resume --block blocks/dma_demo` |
| `archive` | 预览已完成运行中可清理的 EDA 临时工作目录 | `python3 framework/harness.py archive --block blocks/dma_demo` |
| `archive --apply` | 正式清理上述 EDA 临时目录，保留所有正式证据、历史对象和交付包 | `python3 framework/harness.py archive --block blocks/dma_demo --apply` |

### 3.3 `resume` 的常用参数

`collab` 要求双方共同确认就绪。遇到同步分歧可用 `--route replan-both` 重开协商。`replan-design`、`replan-verification` 和 `replan-interface` 同样会通知双方。`retest` 仅能用于双方已同步就绪的工程。`repair-design` 和 `repair-verification` 仅供 `classic` 使用。

| 参数 | 作用 | 什么时候用 |
| --- | --- | --- |
| `--resolution '说明'` | 记录人工处理原因与依据（写进审计历史） | 处于 `NEEDS_HUMAN`、指定路由或追加修复次数时**必填** |
| `--accept-changes` | 承认输入文档、配置或框架代码已修改，锁定新基线 | 从阶段 1 重新检查。`collab` 的旧消息、白板和问题批次保留在历史检查点。原始文档、附图或批准范围变更时重新建立问题账本，其他配置或框架变化时保留修复计数与功能点清单 |
| `--retry` | 给当前卡住的任务开新尝试。同批多席执行失败时重试这些席位，卡在汇总裁决时重跑整组评审 | Agent 认证、超时或格式问题已修好时用。**不会重跑 EDA 仿真** |
| `--route replan-design` | `collab` 重新协作，其他流程退回 `2.1` 修改设计方案 | 设计方案有缺陷 |
| `--route replan-verification` | `collab` 重新协作，其他流程退回 `2.2` 修改验证方案和验收矩阵 | 验证方案有缺陷 |
| `--route replan-both` | `collab` 重开协商，其他流程退回 `2.1` 和 `2.2` 再对齐 | 双方都需要修订 |
| `--route replan-interface` | `collab` 重开协商，其他流程从 `2.3.request` 重新对齐功能与接口 | 功能组合、观测信号或采样约定有问题 |
| `--route retest` | 退回 `3.3`（编译自检），随后按结果跑 `3.4`（回归）和 `3.5`（结果裁决） | EDA 许可证、构建环境或证据采集恢复后重跑工具 |
| `--route repair-design` | 退回 `3.1` 做设计修复 | 仅适用 `classic` 的 `3.5` 等待点 |
| `--route repair-verification` | 退回 `3.2` 做验证修复 | 仅适用 `classic` 的 `3.5` 等待点 |
| `--issue ID --extra-repairs N` | 给指定未关闭问题额外批准 N 次修复额度（旧计数不清零） | 人工有了新定位依据，决定允许再试几轮 |
| `--feedback PATH` | 传入受控格式的反馈 JSON（只支持规定结构，不能塞任意文字或代码补丁） | 配合 `repair-design` / `repair-verification` 使用 |

> **不要把 `--accept-changes` 和 `--route` 混在一起用**：只要存在输入、配置或框架变更，系统会优先按新基线从阶段 1 重新检查，同时传入的 `--route` 不会生效。

### 3.4 状态与退出码速查

**全局运行状态**：

| 状态 | 含义 | 下一步 |
| --- | --- | --- |
| `NOT_STARTED` | 刚初始化，尚未跑过第一次 `run` | 准备好输入和配置后执行 `run` |
| `READY` | 可以继续，可能已达到 `--max-steps` 或 `--until-stage` 限制 | 直接继续 `run`，不需要 `resume` |
| `RUNNING` | 记录了任务进行中（CLI 意外崩溃也可能残留此状态） | 先确认没有另一个调度进程在跑，再执行 `run` 接续原任务 |
| `PAUSED` | 已在两批任务之间安全暂停 | 先 `resume`，再 `run` |
| `NEEDS_HUMAN` | 遇到必须人工处理的卡点 | 按 [第 5 章](#5-人工介入与故障排查) 排查并带 `--resolution` 执行 `resume`，再 `run` |
| `COMPLETE` | 流程正常结束 | 查看 `delivery/<run_id>/acceptance.json`；不能再对本运行 `resume` |

**命令行退出码**：
- `0`：命令执行成功；
- `2`：需要人工介入（`NEEDS_HUMAN`）或 `doctor` 检查未就绪；
- `1`：命令用法错误、配置非法或文件读写出错。

---

## 4. 配置文件参考手册

### 4.1 填写前必读的 4 条规则

1. **配置集中在 `blocks/<模块名>/config/`**。`init` 从 [配置模板](framework/config/) 生成私有 `cli.yaml` 和 5 份部署配置。严格条款验收另需人工确认 [scope.yaml](docs/assurance.md)。
2. **用 YAML 编写配置**。支持缩进、列表和注释。注意给数字形式的字符串加引号，例如 `cpus: "2"`。旧文件中的 JSON 写法可直接沿用。旧版 `cli.json` 和 `scope.json` 也可继续使用，同名的 `.yaml` 与 `.json` 只能保留一份。任务交接数据、运行状态、配置快照和 Base 通信协议继续使用 JSON。
3. **`null` 的两种含义**：在 `project.yaml` 的 `inputs` 里，`null` 表示“明确不提供这份可选文档”；在其他资源/预算字段里，`null` 表示“还没填”或“当前版本不支持”，**不是无限额度**。框架不会替你猜测模型名、镜像、许可证或预算。
4. **优先使用仓库外的个人密钥文件**。5 份部署配置会进入快照，请勿在其中保存密钥正文。详见 [CLI 配置](#agent-auth)。

### 4.2 `project.yaml`：模块信息、输入与资源预算

| 参数 | 默认值 / 类型 | 说明 |
| --- | --- | --- |
| `block_id` | 字符串 | 模块名称，由 `init --name` 写入 |
| `framework_version` | `"0.3.0"` | 绑定的框架版本，不要手动改状态文件绕过版本校验 |
| `inputs.spec` | `"inputs/BlockSPEC.md"` | **必填**，规格说明书路径（相对 Block 根目录） |
| `inputs.requirements` | `null`（可省略） | 可选，《Block 需求》路径 |
| `inputs.design_constraints` | `null`（可省略） | 可选，《设计约束》路径 |
| `inputs.verification_constraints` | `null`（可省略） | 可选，《验证约束》路径 |
| `max_submission_bytes` | `16777216`（16 MiB） | 单次 Agent 提交文件的总大小上限 |
| `max_evidence_bytes` | `268435456`（256 MiB） | 单个工具结果采集的证据大小上限（异常残留文件仍可能占工作区空间） |
| `max_storage_bytes` | `null`（需填正整数） | 整个 Block 目录的总存储上限（含工作区与历史库） |
| `max_agent_calls` | `null`（需填正整数） | 本轮允许调用 Agent 的总次数上限（崩溃接续同一次尝试不重复计数） |

### 4.3 `agents.yaml` 与 `tools.yaml` 共用的容器字段

Agent 容器与 EDA 容器各自独立配置、互不共用会话和网络权限：

| 参数 | Agent 默认 / EDA 默认 | 说明 |
| --- | --- | --- |
| `runtime` | `"docker"` / `"docker"` | 容器运行时，支持 `docker`、`podman` 和站点专用的 `singularity` |
| `image` | `null` / `null` | 本机已存在的镜像摘要（`镜像名@sha256:64位摘要`），运行时不会自动拉取 |
| `network` | `"none"` / `"none"` | 容器网络名。禁止 `host`、默认 `bridge`/`default` 及共享网络；Agent 须指向只放行模型服务的受控网络，离线 EDA 可填 `none` |
| `network_reviewed` | `false` / `false` | 人工确认该网络已落实出口限制（设为 `true` 不会自动建网） |
| `memory` | `"4g"` / `"8g"` | 单容器内存上限 |
| `cpus` | `"2"` / `"4"` | 单容器 CPU 配额（正数字符串） |
| `pids_limit` | `256` / `512` | 单容器最大进程数 |

### 4.4 `agents.yaml` 专有字段

使用 [`cli.yaml`](#agent-auth) 时，下面的认证、模型和可执行文件字段均由框架管理。只需配置部署环境、超时和角色。下表同时说明未启用 `cli.yaml` 时的兼容行为。

旧项目可继续使用专用 `auth_file`，或通过 `auth_mode: api_key` 读取环境变量。`auth_mode: aicli` 仅兼容旧的凭据读取方式，按网关匹配宿主机 `~/.cshrc` 中的初始化区块，找不到区块时才检查 `ANTHROPIC_BASE_URL` 和配对的 Token 或 API Key。

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `model` | `null` | 容器内 CLI 实际可用的模型名称 |
| `codex_binary` | `"codex"` | 容器内 Agent CLI 可执行文件名或路径 |
| `auth_mode` | `"auth_file"` | 兼容旧配置。也可选 `"api_key"` 或 `"aicli"` |
| `auth_file` | `null` | 仅在文件模式下填入宿主机专用认证文件的绝对路径（须为普通文件） |
| `api_key_env` | `null` | 仅用于 `api_key` 模式。OpenAI 默认读取 `OPENAI_API_KEY`，也可指定 `CODEX_API_KEY`。自定义网关默认读取 `HARNESS_API_KEY`，也支持 `HARNESS_*_API_KEY` |
| `api_base_url` | `null` | `api_key` 模式默认 `https://api.openai.com/v1`。`aicli` 模式必须显式指定与凭据绑定的网关 |
| `allow_secret_mount` | `false` | 明确授权 Agent 使用所选凭据，仅使用旧版认证方式时设置为 `true` |
| `timeout_seconds` | `null` | 单次 Agent 任务超时秒数（正整数） |
| `role_files` | 7 类可配置角色的路径映射 | 对应 `input_check`、`design_plan`、`verification_plan`、`design_impl`、`verification_impl`、`plan_reviewer`、`result_reviewer`，路径相对 `framework/`。`plan_judge`、`plan_auditor`、`verification_check`、`collab_design`、`collab_verification`、`collab_debug`、`collab_audit`、`collab_plan_review` 和 `collab_exit_review` 固定使用内置角色文件 |

> **文件模式的认证刷新提醒**　专用认证文件首次复制到角色会话目录（`workspaces/<role>/session*/auth.json`）后会保留。更换宿主机认证内容时不会自动覆盖已有会话副本，更新方式见 [5.3 节](#53-容器异常与认证失效排查方法)。

### 4.5 `tools.yaml` 专有字段与工具适配接口

| 参数 | 说明 |
| --- | --- |
| `environment` | 传给 EDA 容器的环境变量字典（如许可证服务器地址），模板默认为空对象 `{}` |
| `tools.<name>.enabled` | 是否启用该工具；验收所需的必要工具未启用时无法通过 |
| `tools.<name>.command` | 调用适配器的参数数组（`argv` 列表，**不是**一整条 shell 命令字符串） |
| `tools.<name>.timeout_seconds` | 单个工具执行的超时秒数（正整数） |

- **4 个基础工具**：`build`（编译）、`verification_selftest`（验证自检）、`simulate`（仿真）、`coverage`（覆盖率）。
- **5 个扩展检查工具**默认关闭，包括 `check_lint`、`check_cdc`、`check_rdc`、`check_formal`、`check_synthesis`。它们是可选工具能力，没有增加额外流程阶段；最终回归必须跑哪些工具，以通过流程检查的验收矩阵为准。

下面是 `tools.yaml` 中 `simulate` 的配置片段，使用内置 VCS 适配器。保留其余工具配置，并给花括号占位符加引号。

```yaml
tools:
  simulate:
    enabled: true
    command: [python3, /adapters/vcs_adapter.py, --tool, simulate, --job, "{job}", --result, "{result}"]
    timeout_seconds: 1800
```

命令数组支持 `{source}`（`/source`）、`{work}`（`/work`）、`{job}`（`/job/job.json`）、`{result}`（`/work/result.json`）四个占位符。适配器也可以直接读取环境变量 `HARNESS_SOURCE`、`HARNESS_JOB`、`HARNESS_RESULT`。完整的适配器开发与结果格式规范见 [工程实现说明书 · 第 6 章](IMPLEMENTATION.md#6-eda-执行与工具适配合同)。

<a id="workflow-config"></a>
### 4.6 `workflow.yaml` 的流程、同步与止损规则

| 参数 | 当前值 | 说明 |
| --- | --- | --- |
| `plugins` | 缺省为空 | 按名称加载知识包，例如 `[dc]`。执行工具要另行绑定[工具插槽](docs/architecture.md#启用-dc) |
| `flow` | `collab` | 可选 `infinity` 动态规划、`collab` 协作、`classic` 四阶段独立评审或 [`hierarchical` 分层交付](docs/hierarchical.md) |
| `unit_flows` | 省略 | 仅在 `hierarchical` 中按模块名固定子工作流，例如 `{arb: classic, fifo: collab}`。没有指定的模块由拆分计划选择，缺省用 `collab` |
| `paired_reviews` | `true` | 独立 `collab` 的历史字段名。默认在方案和出口分别启用 GPT 单席评审。设为 `false` 时同时关闭这两次评审、场景冻结和变异验证，保留 `3.5.audit` |
| `required_scenarios` | `[]` | 评审模式下随基线冻结的项目必测项。结构见 [criteria.schema.json](framework/schemas/criteria.schema.json) 的 scenarios |
| `max_review_rounds` | `3` | 独立 `collab` 的评审总轮数，含首轮，可设为 1 到 3。未就绪讨论与同一版工程的技术补跑不另计 |
| `max_sync_rounds` | `6` | `collab` 连续未通过 `3.sync` 达到此次数时转人工。一次调用内收发多条消息仍属同一轮 |
| `sequence` | 旧项目可读 | 仅保留符合所选流程的并发偏好。新项目直接选择 YAML 工作流 |
| `handoffs` | `[]` | [追加阶段之间必须交接的文件与格式](#workflow-handoffs)，与内置要求一起生效 |
| `max_auto_steps` | `100` | 每次 `run` 的自动任务数上限（与命令行 `--max-steps` 取较小值） |
| `max_parallel_agents` | `3` | 并发上限为整数 `1` 至 `6`，设为 `1` 时串行执行，GPT 评审仍生效 |

可按需调整 `max_sync_rounds`、`max_auto_steps` 和 `max_parallel_agents`。`collab` 最多并发两位作者。`classic` 设为 `1` 时仍须串行收齐三席提交。每个 Agent 任务分别占用调用额度、容器资源和独立工作区。大日志评审时应预留多份输入副本的空间，网关或机器资源有限时可调低并发数。运行中修改配置需要按基线变更流程重新检查。

**调整编排与并发**　每条流程的操作和阶段顺序由 `framework/workflows/*.yaml` 的 `phases` 定义，`repair_from` 标明返修入口。下面的 `framework/workflows/classic-small.yaml` 示例限制方案评审并发为 2，结果评审逐席执行。Block 的 `config/workflow.yaml` 只需选择 `flow: classic-small`，全局并发上限仍然生效。

```yaml
profile: classic
phases:
  需求检查: [input]
  方案制定与评审:
    - parallel: plans
    - align
    - {parallel: plan_review, limit: 2}
  工程实现与验证:
    - parallel: implement
    - eda
  结果评审与交付: [result_review, delivery]
```

继承的权限、必经评审和交接规则不可删除。只改返修策略时无需复制步骤，参见[派生工作流示例](framework/workflows/README.md)。生效配置写入运行快照。旧版 `sequence` 由同一份编排导出供监控和恢复使用。运行期间更改流程或框架需重新固定基线。

<a id="workflow-handoffs"></a>
#### 4.6.1 定义阶段之间必须交接的文件

在 [_handoffs.yaml](framework/workflows/_handoffs.yaml) 的 `handoffs` 中维护公共规则，用 `flows: [classic, collab]` 这样的列表选择适用流程。单个 Block 直接在 `config/workflow.yaml` 的 `handoffs` 中追加规则，省略 `flows`。自定义 `sequence` 仍会执行公共规则。

启用评审时，框架要求以下两份 JSON 报告，各自按 [`collab-review`](framework/schemas/collab-review.schema.json) 校验。

| 程序裁决 | GPT 评审任务 | 必交文件 |
| --- | --- | --- |
| `3.plan` | `3.plan.gpt` | `contracts/3.plan.gpt.json` |
| `3.exit` | `3.exit.gpt` | `contracts/3.exit.gpt.json` |

每份报告绑定本次任务、尝试序号和输入摘要，须列全条款与检查 ID 的映射，引用授权材料中的有效行。出口报告还须引用独立审查和本轮仿真证据。阻塞项全部解决才可通过，P2 建议可保留。关闭独立评审时这两份内置交接要求一并停用。

例如，下面的完整配置要求验证侧 `3.2` 在构建 `3.3` 前交齐检查表和验证方案。检查表必须含 `checks` 和 `coverage` 两个顶层字段，验证方案必须写明验收条件。

```yaml
flow: collab
max_auto_steps: 100
max_parallel_agents: 3
handoffs:
  - from: "3.2"  # 验证侧
    to: "3.3"    # 构建
    files:
      engineering/verification/checklist.json:
        format: json
        required_keys: [checks, coverage]
      docs/验证方案.md:
        format: markdown
        sections: [验收条件]
```

`from` 和 `to` 使用已有任务编号，前者必须是后者的上游。**给任务编号加引号**，以免 YAML 把 `"1"` 或 `"3.2"` 这样的字符串解析成数字。文件名使用正式产物的逻辑路径，避免填入宿主路径。文件名部分可以含一个 `*`，例如 `engineering/design/*.sv`。每个模式至少匹配一个上游文件，所有匹配文件均需通过校验。

| `format` | 检查内容 |
|---|---|
| `json` | JSON 语法。可用 `required_keys` 指定必需顶层字段，或用 `schema: observation` 引用 [observation.schema.json](framework/schemas/observation.schema.json)。两项可以同时使用 |
| `markdown` | UTF-8 Markdown，至少有一个标题。可用 `sections` 指定必须带正文的二级标题 |
| `text` | 非空 UTF-8 文本，不含 NUL 字符。RTL 语法交给后续工具检查 |
| `nonempty` | 至少有一个非空白字节，适用于混合文件或二进制产物 |

- 文件须落在上游的授权输出范围内，下游须已有读取权限。`check_only: true` 仅由调度器核对，不增加接收方可见的文件。阶段 1 的审计文档和阶段 4 的冻结验收采用此方式。
- `doctor` 列出有效规则，首次运行写入 `runs/<run_id>/config.snapshot.json`。提交方在自己的 `/input/task.json` 中看到本侧的交接要求。
- 下游实际启动前，调度器核对本轮发布记录、内容摘要、正式文件和格式。协作讨论期间可先提交同步文件，双方 Ready 后再检查工程。未通过时 `wait.category` 为 `handoff`，原因会列出双方编号、路径和失败原因。恢复已发布文件后用 `resume --resolution "恢复说明"` 重新核对。如需上游重新生成，使用 `resume --retry --resolution "补交说明"`，再执行 `run`。阶段 4 只检查冻结版本，交接失败记入验收报告并以 `COMPLETE / FAIL` 结束。

**固定验收规则。** 三席评审每票至少 5 分且各维度均非零，至少 2 张有效票一致才形成多数。最多定向补证 1 轮。同一问题连续 2 次修复无进展或累计 3 次修复仍未解决时转人工。旧配置中的固定值仍会核对。需要追加轮次时使用 `resume --issue ... --extra-repairs ...`。

### 4.7 `retention.yaml` 的归档与清理策略

框架始终保留正式产物和关联证据。新配置只需设置一个开关。旧文件的固定值仍然有效，冲突值会被拒绝。

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `cleanup_completed_eda_work_only` | `true` | 允许 `archive --apply` 在流程 `COMPLETE` 后清理 EDA 临时目录；设为 `false` 则禁止清理 |

---

## 5. 人工介入与故障排查

### 5.1 每次卡住时，先按这个顺序查

先跑 `python3 framework/harness.py status --block blocks/<模块名>`，记下 `run_id`、`wait.task_id`、`wait.category` 和 `wait.reason`。并行任务遇到执行故障时，查看 `wait.failed_tasks` 中的失败任务，区分评审席位和返修作者。建议按下表顺序排查。

| 排查顺序 | 查看位置 | 看什么 |
| --- | --- | --- |
| 1 | `runs/<run_id>/documents/人工介入说明.md` | 为什么停下来、系统已经试过什么、现在需要你做什么 |
| 2 | `state/state.json` | 当前步骤、尝试次数、基线哈希、问题 ID、修复/停滞计数（**只读，别手改**） |
| 3 | `runs/<run_id>/tasks/<task_id>-a<attempt>/task.json` 与 `submission.json` | 这一步到底派了什么活、给了哪些输入、Agent 交了什么 |
| 4 | `collab` 看 `state/state.json` 的 `collab` 段。其他流程看 `runs/<run_id>/reviews/<group>-a<attempt>/` | `collab` 看同步状态、审查历史和问题批次，`classic` 看三席原始评审和程序裁决 |
| 5 | `runs/<run_id>/documents/` 与 `evidence/` | 方案文档、问题清单、执行/覆盖率报告、修复记录及工具日志/波形 |
| 6 | `state/jobs/agent/` 与 `state/jobs/eda/` | 容器名、运行状态与标准输出/错误日志（查认证、启动、超时等环境问题） |
| 7 | `workspaces/<role>/...` 与 `workspaces/eda/...` | 异常中断时留下的原始执行现场（仅用于查错，不等于正式产物） |

> 如果报错发生在首次启动之前，还没有 `state.json` 或《人工介入说明》，直接以命令行返回的 JSON 错误、输入文档和配置文件为排查起点。

### 5.2 常见问题速查表

| 遇到什么情况 | 重点看哪里 | 怎么处理 | 怎么恢复继续 |
| --- | --- | --- | --- |
| **输入读不到、为空、还是占位符或版本冲突** | CLI 报错、`inputs/` 文件、`project.yaml` 路径 | 修正原文或路径 | 还没首次 `run`：修好直接 `run`；已运行过：用 `--accept-changes`（见 5.4A） |
| **原始输入有误**（`wait.category=input`） | 输入问题清单、原文位置与条款号 | 修改 `inputs/` 原文 | `resume --accept-changes --resolution ...` 后 `run`，从阶段 1 重查 |
| **需要用户决定是否更改 SPEC**（`wait.category=spec`） | `wait.reason`、相关原文与建议变更 | 决定维持原要求或修改原文，见 5.4A | 维持原要求时指定一侧或双方返修，改原文时用 `--accept-changes` |
| **`collab` 多轮交流后仍未共同就绪** | `3.sync` 的阻塞原因、未读消息、白板待确认版本、尚未认领的问题及双方 Ready 状态 | 先确认是否要修改 SPEC，再决定如何恢复 | 输入要求不变用 `--route replan-both`，已改原文用 `--accept-changes` |
| **设计或验证方案有缺陷** | 双方方案、验收矩阵、对应的评审或一致性检查意见 | 按责任范围返修 | `--route replan-design`、`replan-verification` 或 `replan-both` |
| **观测接口有缺陷** | 观测请求、导出约定与接口问题清单 | 从验证请求开始重新对齐 | `--route replan-interface` |
| **Agent 报错退出、认证失败、超时或提交格式不对**（常卡在 `.rN` 评审点） | `state/jobs/agent/` 日志、`task.json`、`submission.json` 与 Schema 报错 | 先修外部环境；若要改超时/镜像/角色说明，属于基线变更 | 未改配置/框架：`--retry`；改了配置/框架：`--accept-changes` |
| **`classic` 的设计或验证代码实现受阻**（已转入 `3.5`） | 本侧实现问题清单、工程清单、修复记录 | 退回对应实现 Agent 修复；需改需求则先改原文 | `--route repair-design` 或 `repair-verification`（可配受控 `--feedback`） |
| **`classic` 编译、连接、自检或采样语义出错**（卡在 `3.5`） | 构建与接口检查记录、自检记录、编译日志、预期/实际 checker、波形 | 代码错交对应实现侧；接口约定错退回接口；工具适配错修适配器 | 分别用 `repair-design`、`repair-verification`、`replan-interface` 或 `retest` |
| **EDA 许可证、容器或环境临时不可用**（卡在 `3.5`） | `tool-result.json`、`state/jobs/eda/` 日志，确认哪个工具先挂 | 恢复服务或环境，不要篡改失败记录 | 未改配置：`--route retest`（从 `3.3` 重跑）；改了配置：`--accept-changes` |
| **功能 Bug 或覆盖率多次修复仍不达标**（卡在 `3.5`） | 失败复现、波形、覆盖率目标与各轮修复差异 | 定位根因后交对应侧修复（不能把缺失采集当成低覆盖，也不能擅自降门槛） | 有新依据：按 5.4C 追加修复次数；确需调标准：改原文后 `--accept-changes` |
| **`classic` 评审无有效多数或事实冲突**（卡在 `2.4`/`2.5`/`3.5`） | 三份独立评审提交、无效票原因、少数意见与缺失证据 | 补齐缺失的方案或执行证据，不要靠反复重投碰运气 | 方案问题用 `replan-*`；执行缺证据用 `retest` |
| **调用次数、存储或超时预算不够** | `state.json` 计数、目录占用、作业耗时与对应配置 | 人工批准后调大配置里的对应预算 | `--accept-changes` 从阶段 1 重查（当前不支持只热更新预算） |
| **调度器崩溃、Ctrl-C、容器状态不明或锁冲突** | 先查是否还有另一个调度器在跑；读 `job.json` 里的容器名，用 `docker inspect` 查真实状态 | 恢复运行时或明确停掉旧容器；**别通过删 `state.json` 或 `lock` 文件强行解锁** | 普通中断直接 `run` 接续；需重来时确认旧容器已停再重试/重跑 |
| **阶段 4 已 `COMPLETE`，但验收报告是 `FAIL`** | 验收报告里的缺口项、哈希不一致记录与冻结清单 | 保留本轮记录作为审计事实，修好源头或存储问题 | 已 `COMPLETE` 不能 `resume`，按 5.4D 建新 Block 目录重跑 |

### 5.3 容器异常与认证失效排查方法

**1. 查真实容器状态**（从 `state/jobs/.../*.json` 读出真实的 `name`，不要猜）：

```sh
# 把变量值换成 job.json 里的实际容器名
HARNESS_JOB_CONTAINER='替换为记录中的name'
docker inspect "$HARNESS_JOB_CONTAINER"
docker logs "$HARNESS_JOB_CONTAINER"
```

容器原始输出也保存在相邻的 `.stdout` 和 `.stderr` 文件中。如果作业状态是 `RUNNING` 或 `STOP_UNCONFIRMED`，先确认工具进程是不是还在干活；确定必须中止并获得授权后再停止该容器。**容器还在跑时，绝对不要删除它挂载的 `input/`、`work/` 或 `outbox/`。**

**2. 刷新 Agent 凭据**

- **本地 CLI 配置**。使用 ppaibb 个人文件时，分别更新对应密钥文件。内联密钥可直接更新私有 `config/cli.yaml` 的 `api_key`，旧项目编辑原有的 `config/cli.json` 即可。新作业将读取新密钥，同一网关仅换密钥无需重建基线。更改 CLI、网关或模型需按基线变更处理。
- **旧版环境变量或 aicli**。更新宿主机环境变量或重新运行 `aicli init`，在调度器的运行环境里执行 `doctor`。新作业会重新读取密钥。仅轮换密钥时无需修改基线，已结束的失败任务可用 `resume --retry`。切换认证方式、变量名、网关或模型时，按基线变更处理。已启动的作业不会收到新密钥。
- **专用认证文件**。认证失效时，核对宿主机 `auth_file`、模型权限和出口网络。更新宿主机认证文件后，须在**该角色容器已停止**的前提下，由授权维护者同步更新对应会话的 `workspaces/<role>/session*/auth.json`。切勿把认证文件放进 `inputs/`、证据、反馈或交付目录。更改 `auth_file` 路径、模型或镜像时，按基线变更处理。

**3. 重跑隔离探针**：修改环境后想重跑 `isolation-probe`，先确认旧探针容器已退出，把旧的 `state/probes/<target>/` 移走留存后再重跑，避免把旧日志误当成本次结果。

### 5.4 典型恢复示例

#### 场景 A：修改原始输入文档后继续

例如阶段 1 指出 SPEC 的复位行为写得含糊。直接修改 `inputs/BlockSPEC.md` 并保存，然后执行：

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --accept-changes --resolution '已在 SPEC 对应条款明确复位行为，并核对约束一致性'
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

> 任何对 `inputs/`、`config/` 或 `framework/` 内容的改动都会改变基线哈希，系统会保守地从阶段 1 重新检查并使下游旧结论失效。

**等待 SPEC 决策时**，先看 `status` 的 `wait.category` 和 `wait.reason`。若类别为 `spec`，决定批准新机制时，先修改原文并同步受影响的必验范围，再按上例接受变更。若决定维持现有要求，例如不增加仲裁机制，可把双方方案都退回修改。

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --route replan-both --resolution '维持原 SPEC，不增加仲裁机制，双方按原条款修改'
python3 framework/harness.py run --block blocks/dma_demo --until-stage 2 --max-steps 100
```

`collab` 的 `replan-design` 和 `replan-verification` 也会同时通知双方。`classic` 可按需选择单侧返修，范围须覆盖所有仍在等待的方案作者。`--retry` 无法代替 SPEC 决策。若类别为 `input`，必须修改原文。

#### 场景 B：环境恢复后重跑 / 评审任务故障后重试 / 取消暂停

- **EDA 许可证恢复，卡在 `3.5`，配置没改**（用 `--route retest` 从 `3.3` 重跑工具；只用 `--retry` 只会拿旧证据再评一次，不会重跑仿真）：

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --route retest --resolution '许可证服务已恢复，已确认旧 EDA 作业结束'
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

- **某位评审 Agent 认证失败或超时（例如卡在 `2.4.r1`），环境已修好且配置没改**。单席重试会保留同组已成功锁定的提交。若汇总裁决任务 `2.4` 执行失败，使用 `--retry` 会重跑整组评审。若等待的是 SPEC 决策，请按场景 A 处理。

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --retry --resolution '评审 Agent 认证已恢复，旧容器已结束，重新提交该评审任务'
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

- **只是之前手动 `pause` 了，没有异常或变更**：

```sh
python3 framework/harness.py resume --block blocks/dma_demo
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

#### 场景 C：有新定位证据，给某个问题追加一次修复次数

先从 `status` 输出的 `issues` 找到未关闭的问题 ID。`collab` 在 `3.5` 因修复次数达到上限而等待时，批准追加额度后直接继续裁决。调度器会把新批次发给双方。

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --resolution '已核实首拍采样时机，批准双方再协作修复一次' \
  --issue '替换为未关闭的问题ID' --extra-repairs 1
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

`classic` 可在 `3.5` 等待点指定修复侧。若需附带受控反馈，先新建一个反馈 JSON（例如 `blocks/dma_demo/manual-feedback.json`）。

```json
{
  "requirement_ids": ["替换为原始输入中存在的条款编号"],
  "symptom": "mismatch",
  "observations": []
}
```

- `symptom` 必须使用 `framework/schemas/review.schema.json` 里定义的枚举值；
- `observations` 可选，每项含 `event_id`、`cycle` 和 `fields`（`name` / `value`），事件和字段必须在已批准的观测接口约定中定义过，`value` 只允许布尔或整数，不能贴参考源码或测试计划。

然后带上真实问题 ID 恢复运行：

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --resolution '已有新的边界条件定位证据，批准该问题再修复一次' \
  --issue '替换为未关闭的问题ID' --extra-repairs 1 \
  --route repair-design --feedback blocks/dma_demo/manual-feedback.json
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

> 追加次数不会清零旧修复记录，改完仍须重新通过自检、回归和所选流程的验收检查。另外，当前版本不支持“人工手改 RTL 或验证代码后强行导入跳过流程”；改需求请改 `inputs/` 原文，改实现请走对应的修复流程。

#### 场景 D：保留旧结果，新建目录从头跑一轮

已经 `COMPLETE` 的运行不能再 `resume`，也没有 `reset` 命令。确认需要完整重开一轮时，新建一个 Block 目录，只复制经过确认的输入文档和配置文件（不复制 `state/`、`runs/`、`workspaces/`、`history/`、`delivery/`），旧目录保留追溯：

```sh
python3 framework/harness.py init --block blocks/dma_demo_r2 --name dma_demo_r2
python3 -B - <<'PY'
import shutil
import sys
from pathlib import Path
sys.path.insert(0, 'framework')
from capabilities.artifacts import read_config, write_config

old = Path('blocks/dma_demo')
new = Path('blocks/dma_demo_r2')
project = read_config(old / 'config/project.yaml')
for relative in project['inputs'].values():
    if relative is None:
        continue
    target = new / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(old / relative, target)
project.update(block_id='dma_demo_r2', framework_version='0.3.0')
write_config(new / 'config/project.yaml', project)
for name in ('agents', 'tools', 'workflow', 'retention'):
    relative = 'config/' + name + '.yaml'
    shutil.copyfile(old / relative, new / relative)  # 保留 YAML 的缩进和注释
(new / 'restart-note.md').write_text('来源：blocks/dma_demo。请补充原 run_id、重新运行原因及批准依据。\n')
PY
# 按需重新配置新 Block 的 cli.yaml。严格条款验收还需重新确认 scope.yaml。
python3 framework/harness.py doctor --block blocks/dma_demo_r2
```

> - 0.1 / 0.2 旧版本的运行请保留原目录，用上面的方法建新目录按 0.3.0 重跑，不要迁移旧状态或沿用旧验收结论。
> - 如果只是同一个未解决的 Bug 达到了修复上限，不要靠建新目录来“清零次数”，请按场景 C 继续在原问题账本上记录人工审批。

---

## 6. 附录：目录结构与正式产物地图

### 6.1 全景图与目录树

下图以 `classic` 为例。`collab` 的任务与报告见下方产物表和[流程图](docs/flow-atlas.md#collab)。图中，**蓝色**代表人工维护的输入与配置，**橙色**代表隔离工作区，**红色**代表运行输出、交付与历史归档；左列是所有模块共用的框架，右列是单个 Block 独有的数据。

[工作流目录和新建流程示例](framework/workflows/README.md) · [三层代码边界](framework/contracts/README.md)

**1. 工程根目录（共享框架 + 文档）**：

```text
harness-project/
├── README.md                         # 架构与工作流总览
├── GUIDE.md                          # 工程使用手册（本文）
├── IMPLEMENTATION.md                 # 工程实现说明书
├── docs/assets/                      # 两份说明书使用的 PNG / SVG 图表
│   ├── directory-map.png / .svg
│   ├── execution-flow.png / .svg
│   └── script-calls.png / .svg
├── framework/                        # 所有 Block 共用的核心框架
│   ├── harness.py                    # 唯一 CLI 入口
│   ├── workflows/                    # L3 五条设计流程、四条专项流程和交接规则
│   ├── extensions/                   # 可移除的工具与知识
│   ├── engine/                       # L2 调度、执行、状态、授权和节点实现
│   ├── capabilities/                 # L2 agents、eda、review、verification 公共能力
│   ├── base/                         # L1 Python Base 服务和持久化
│   ├── contracts/、sdk/              # v1 接口、报文样例与宿主客户端
│   ├── base-launch.yaml              # 受信的后端构建清单
│   ├── maintenance/                  # 停点迁移工具
│   ├── tools/collab.py               # collab 作者容器内的消息、白板和问题认领命令
│   ├── tools/tool_driver.py          # EDA 容器内工具驱动脚本
│   ├── plugins/                      # 宿主专用执行插件，不挂入 EDA 容器或回放包
│   ├── adapters/                     # 内置 VCS/URG 适配器和工程格式说明
│   ├── containers/                   # Agent / EDA 容器构建参考 Dockerfile
│   ├── config/                       # 5 份部署模板和 CLI 配置示例
│   ├── roles/                        # Agent 任务说明
│   ├── schemas/                      # JSON Schema 校验合同
│   ├── templates/                    # 21 份过程文档模板与 sections.json
│   ├── tests/                        # 单元测试与隔离测试
│   ├── AGENTS.md                     # 给 Agent 看的任务执行约束
│   ├── VERSION / requirements.txt
│   └── file-manifest.json            # 工程文件哈希清单
└── blocks/
    ├── block_template/inputs/        # SPEC 占位示例，部署配置统一由 init 生成
    └── <block_name>/                 # 每个 Block 独立的运行目录
```

**2. 单个 `blocks/<block_name>/` 内部结构**：

```text
inputs/                                 # [人工维护] 原始输入文档
  BlockSPEC.md                          #   必填（init 自动建占位）
  Block需求.md                          #   可选
  设计约束.md                           #   可选
  验证约束.md                           #   可选
config/                                 # [人工维护] Block 配置统一使用 YAML
  cli.yaml                              # 仅保存在本地，不提交到 Git
  project.yaml / agents.yaml / tools.yaml / workflow.yaml / retention.yaml
  scope.yaml                            # 严格条款验收时由项目负责人确认
workspaces/                             # [隔离工作区] 运行现场，不手工拼装正式产物
  <agent_role>/<task_id>-a<attempt>/
    input/                              #   只读授权输入、task.json、角色规则与 Schema
    work/                               #   本任务可写工作区，collab 作者的协作请求写入此目录
    outbox/                             #   本任务提交区
  <agent_role>/session*/                #   按角色和认证方式隔离的会话（不进交付包）
  eda/<run_id>/<task_id>-a<attempt>/    #   EDA 输入与工具临时目录
state/                                  # [调度器私有] 严禁手改
  state.json                            #   全局运行状态的只读视图
  base/                                 #   后端绑定、执行日志、快照、作业及回执
  evidence.sqlite                       #   可重建的证据查询索引
  lock                                  #   防并发调度文件锁
  pause-request.json                    #   有暂停请求时生成
  checkpoints/<sequence>.json           #   可恢复检查点
  jobs/agent/<job_id>.json              #   Agent 容器记录及 .stdout / .stderr
  jobs/eda/<job_id>.json                #   EDA 容器记录及 .stdout / .stderr
  probes/agent/、probes/eda/            #   隔离探针现场与日志
runs/<run_id>/                          # [本轮正式产物]
  config.snapshot.json                  #   本轮锁定的配置快照
  manifest.json                         #   有效产物与版本清单
  tasks/<task_id>-a<attempt>/           #   task.json、submission.json、tool-result.json、decision.json
  issues/                               #   各阶段问题清单及跨轮次账本 ledger.json
  interface/                            #   请求、导出、确认、对齐、评审范围和一致性检查记录
  reviews/<group>-a<attempt>/           #   锁定的诊断或评审记录与 decision.json
  feedback/                             #   任务反馈，collab 还保存 thread.json、workspace.json、batch.json 等
  collab/live.json                      #   collab 运行期协作记录，由调度器维护
  batches/<batch_id>/                   #   collab 按批次保存的问题和关联证据
  documents/                            #   正式 Markdown 文档与机器验收矩阵 acceptance.json
  engineering/design/                   #   当前正式设计工程快照
  engineering/verification/             #   当前正式验证工程快照
  evidence/                             #   integration/regression.json、原始工具日志 raw/、异常残留 partial/、
                                        #   交接快照 handoff-*.json、批准冻结快照 approved-snapshot.json
delivery/<run_id>/                      # [最终冻结交付]
  Block验收报告.md
  acceptance.json                       #   流程状态、验收结论、input_scope 与遗留问题
  manifest.json / replay.json
  replay/tool_driver.py、replay/adapters/  # 冻结的工具入口与适配器源码
  replay/plugins/                       # 已绑定工具插件的执行文件（如有）
  documents/、interface/、engineering/、evidence/ 等冻结材料
history/                                # [不可变历史库]
  index.json
  objects/sha256/<prefix>/<hash>        #   按内容哈希去重的只读历史对象
  cleanup-<id>.json                     #   显式清理记录
```

日常使用中，你只需要编辑 `inputs/` 和 `config/`，并阅读 `runs/<run_id>/documents/` 与 `delivery/<run_id>/`。容器挂载边界由执行器强制落实，并不依赖目录命名本身。

### 6.2 正式文档与模板去向表

框架内置[过程文档模板](framework/templates/)和 [JSON Schema](framework/schemas/)。运行时由 Agent 或调度器生成产物并自动校验。

| 生成的正式文档 | 保存位置与用途 |
| --- | --- |
| 共同输入基线、输入问题清单 | `runs/<run_id>/documents/`；记录本轮输入范围、缺项与原文修改点 |
| 详细设计方案、验证方案 | 同上。`collab` 两侧可随工程一起更新，`classic` 终检通过后用于实现 |
| 设计方案问题清单、验证方案问题清单、接口对接问题清单 | 同上。`classic` 按权限独立记录阶段 2 问题及本轮对齐结果 |
| 验证观测接口约定 | 同上；记录双方采样和事件语义约定（机器可读版在 `interface/`） |
| 设计方案评审报告、验证方案评审报告 | 仅 `classic` 生成三人独立评分的汇总报告（原始评分在 `reviews/`） |
| 设计实现问题清单、验证实现问题清单 | `classic` 记录 `3.1`/`3.2` 遇到的阻塞问题，交 `3.5` 裁决 |
| 设计修复记录、验证修复记录 | `classic` 记录每次修复的原因、改动范围、影响与验证证据 |
| 构建与接口检查记录、验证环境自检记录 | `3.3` 输出的两份检查记录 |
| 执行结果报告、覆盖率报告 | `3.4` 输出，代码覆盖率与功能覆盖率分开列示并分别验收 |
| 独立功能点审查报告 | `collab` 在 `3.5` 通过后汇总每轮从原文到实测的逐点核对结果及返修批次 |
| 协作与根因分析报告 | `collab` 在 `3.5` 通过时生成。汇总同步轮次、共享白板、异步事件、问题认领、根因批次和最终复验结果 |
| 验证结果评分与归因报告 | `classic` 记录三席评审、投票与归因 |
| 人工介入说明 | 仅在需要人工介入时生成 |
| Block 验收报告 | `delivery/<run_id>/Block验收报告.md`（同时在 `runs/<run_id>/documents/` 留存一份） |

文档只保留当前有效正文；历史版本全部通过 `history/` 中的不可变内容对象和检查点完整追溯。
