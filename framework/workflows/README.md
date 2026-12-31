# 工作流配置

[九条内置工作流](../../docs/workflows.md)分两类。`run` 加载本目录的五份正式设计 YAML。`case` 加载 [_strategies.yaml](_strategies.yaml) 中的四条专项流程，支持在 `case.yaml` 中用 `plugins` 选择工具知识。两种入口的验收权限分开，扩展方式见[回执和编排合同](../../docs/cases.md)。

每个正式设计流程对应一个 YAML 文件。发布包中的文件名决定 CLI 的 `--flow` 参数，`profile` 决定作者、材料权限与最低验收要求。任务记录中的 `1`、`3.plan`、`4` 等编号用于对齐历史证据、监控和恢复。执行顺序来自命名节点的编排及其依赖。

| 文件 | 适用场景 | 关键检查 |
|---|---|---|
| [collab-direct.yaml](collab-direct.yaml) · 默认 | 从 SPEC 直接并行实现 RTL、TB | 冻结场景、EDA、变异、两份实测报告、独立功能审查、出口评审 |
| [collab.yaml](collab.yaml) | 两位作者共享白板，独立完成设计和验证 | 冻结场景、方案评审、EDA、变异、独立功能审查、出口评审 |
| [infinity.yaml](infinity.yaml) | AI 按本轮证据自行规划阶段与并行分工 | 继承协作验收，加查 RTL 编译或 lint 证据、每组代码与功能覆盖率 100% |
| [hierarchical.yaml](hierarchical.yaml) | 按接口拆成同级子模块，每个模块可选不同工作流 | 子模块独立验收、版本冻结、顶层黑盒验证、问题回派 |
| [classic.yaml](classic.yaml) | 设计与验证分开出方案 | 对齐、三席评审、实现、结果评审 |
| [_strategies.yaml](_strategies.yaml) | `parallel` 并行检查、`test-first` 测试先行、`critic` 独立评审、`ablation` 单变量对照 | 独立保留集评估，只返回专项结论 |

## 读懂流程

[`hierarchical` 的 `foreach: collab`](hierarchical.yaml) 定义子模块的默认流程。拆分计划的 `units[].flow` 可选 `classic`、`collab` 或 `infinity`，父 Block 的 `config/workflow.yaml` 可用 `unit_flows` 按 RTL 模块名预先固定。父级的 `--until-stage 2` 停在所有子模块已验收且版本锁定时。详见[分层配置与恢复](../../docs/hierarchical.md)。

派生的分层流程可以把 `foreach` 的默认值改成上述三种流程之一。嵌在 `foreach` 内的 `sequence` 和 `handoffs` 只影响采用该默认流程的子模块。其余子模块按各自流程编排，不能借用父级配置跳过原有检查。

默认 `collab-direct` 复用 collab 的白板、问题池和验收规则。保留 `paired_reviews: true`。双方 Ready 后直接构建，省去 `plan_pair`。实测通过后，`3.report.design` 和 `3.report.verification` 只读冻结工程与证据，各交一份报告。调试不依赖报告，返修后重新验证并重写两份报告。出口保留 GPT 校验。

独立运行的 `collab` 默认使用 `paired_reviews: true`。`plan_pair` 和 `exit_pair` 保留旧配置名，各自包含一个 GPT 任务和一个程序裁决。旧 YAML 中这两个步骤的 `parallel` 写法也按单席执行。分层内的 `collab` 和顶层集成保留回归与独立功能审查，省略这两次 GPT 评审。`infinity` 子模块仍须完成两次评审。

[Infinity 的用法](../../GUIDE.md#infinity)中，`planner: infinity` 仅供内置 `infinity.yaml` 使用。它复用 `collab` 的必要依赖、范围和审批，运行时由规划 Agent 提出单次行动。控制器验证权限和前置条件后生成实际阶段。用 `workflows --flow infinity` 查看可选动作，用 `status` 查看已经生成的阶段。运行前不会预填四个固定阶段。

静态流程用 `phases` 依次列出业务阶段和内部操作。查看 `status` 时，阶段下的任务编号可直接用于核对原始记录。以 [collab.yaml](collab.yaml) 为例，四个阶段共享同一份运行状态。

| 阶段 | 内部操作 | 放行依据 |
|---|---|---|
| 需求与验收标准 | `input`、`criteria` | 程序检查输入文件，场景编制 Agent 核查语义并冻结验收标准 |
| 设计与验证协作 | `authors`、`sync`、`plan_pair` | 两侧工程与方案同步完成，GPT 方案评审通过 |
| 工程验证 | `eda`、`mutants`、`mutation` | 记录构建、回归、场景与变异结果，失败时按对应策略处理 |
| 最终验收与交付 | `switch`、`resolve`、`exit_pair`、`delivery` | 失败交 Debug 归因，成功交独立审查。完成证据复核并取得 GPT 出口通过结论后冻结交付 |

`repair_from` 指定工程返修入口。`checkpoints` 将 `--until-stage 1` 和 `--until-stage 2` 指向具体操作。协作流程中，前者停在输入文件检查完成后，后者停在双方就绪后。两者都是可恢复的中间停点。

## 增加一条流程

在本目录新增 `small-ip.yaml` 即可继承协作流程，并把方案和出口评审失败设为暂停，把变异存活的自动返修限制为一次。

```yaml
profile: collab
on_failure:
  plan_pair: {return_to: pause}
  mutation: {return_to: authors, max_repairs: 1}
  exit_pair: {return_to: pause}
```

在仓库根目录执行 `python3 framework/harness.py init --block blocks/demo --name demo --flow small-ip`。首次运行固定工作流 ID、执行策略和框架摘要。新增或修改发布文件会触发运行版本检查，继续旧运行时请使用原发布目录。

- **编排**可继承同一策略的全部阶段，也可复制完整的 `phases` 调整分组和并发。用 `parallel` 的 `limit` 限制并发。引擎会核对组件权限、上下游依赖和必需的证据。删除检查、颠倒审查分支或指定 Python 路径、命令与挂载会被拒绝。
- **失败处理**可选 `pause` 或安全返修入口。方案评审、场景、变异存活与出口评审失败可回到 `authors`。`invalid_mutant` 可回到 `mutants` 重新出题一次。流程的 `max_repairs` 和工程上限取较小者。
- **交接**在流程或 Block 的 `handoffs` 中增加 `from`、`to` 和 `files`。任务编号须加引号。可要求 JSON Schema、必填键或 Markdown 章节。[公共交接规则](_handoffs.yaml) 始终保留，附加规则不能扩大角色权限。
- **迁移旧配置**时，在 Block 的 `config/workflow.yaml` 用 `flow` 选择文件。旧 `sequence` 仅在操作次序、返修入口和授权一致时保留兼容的并发偏好。早于评审的完整旧版 Block 启用评审时自动采用完整验收链。部分删除检查会被拒绝。新文件请直接使用 `phases`，不要同时写 `sequence`。

## 协作评审怎样收敛

每个阶段只派发一个 GPT 独立会话，调度器生成外层版本信封，同时校验报告内的任务、尝试、输入摘要和模型身份。报告有效且通过才放行。退回时，作者只收到必修项及同类修复分组，按共用过程、调用点及相关场景一次核对。调度器根据问题类别核验 `disposition`。`required` 表示功能或必需验证有缺口，`advisory` 表示仅记录的改进建议。`empirical` 必须实测，确实漏检才要求返修。独审在功能点的 `suggestion` 字段记录建议。

独立 `collab` 的 `config/workflow.yaml` 使用 `max_review_rounds` 控制总轮数，默认 3，可下调至 1 或 2。共同就绪并锁定工程时计一轮。关闭 `paired_reviews` 后只在进入独立功能审查时计一轮。方案、实测、独审和出口共用同一额度，单侧返修重新锁定工程也要计新一轮。未就绪讨论、技术补跑和无效变异重新出题不增加评审轮次。局部 `max_repairs` 可提前暂停，不能突破总上限。最后一轮若仍需返修，保存报告并转人工，调度器不会发起下次修复。

GPT 按阶段收到历史问题摘要。跟踪依据包括条款、场景、失效机制和工程位置。重新打开已关闭问题或提高等级，需要说明新证据或反例。历史原文归档，最新状态和等级变化写入评审记录。

每个评审席收到自己的 `feedback/review-context.json`。索引按场景关联原文、激励、判据，出口还指向当前回归日志、功能审查与变异。它只用于定位。报告必须引用获准的原文、工程和本轮证据，不能引用索引代替。

| 变化 | 调度行为 |
|---|---|
| 阻塞项归属明确 | 优先只唤起责任方，另一侧保留原始提交、尝试号和 Ready 凭据。重新校验依赖、全量文件、白板及收件记录 |
| 归属不明、双方有分歧、接口或编译文件清单变化 | 双方重新同步。单侧修复后同一关卡再次要求同一侧返修时也升级为双方处理 |
| 方案已通过，输入完全相同或只改可识别的日志时间精度 | GPT 按变动范围复审 |
| 上次方案失败，未关闭项均为验证侧 P1 漏检查 | 仅当改动可证明为已映射位置附近的局部新增常量比较且场景映射可追踪时增量复审。GPT 必须引用新增行及受影响的原文、激励和判据 |
| 变异目标和判定逻辑不变，只改映射的激励行或注释 | 核对已实测的变异计划和当前版本，复用时写入 `evidence/mutant-plan-reuse.json`，重新跑回归与每个变异 |
| 日志能唯一定位 VCS 语法错误文件 | 程序按本轮命令、源码清单和日志生成修复批次，其余功能失败交独立 Debug 归因 |
| 无法证明变更范围 | 全量复审。缺少有效版本凭据或发现文件被篡改时暂停 |

增量方案仍须由 GPT 提交完整条款映射。工程修改后保留全量回归、变异、独立功能审查和出口全审。可用 `status` 查看阶段，在交付的协作报告里核对每轮沿用的作者提交和版本。

新增流程示例的自动测试见 [test_custom_workflows.py](../tests/test_custom_workflows.py) 和 [test_recipe_routes.py](../tests/test_recipe_routes.py)。开发新的执行能力时，先实现 L2 合同和测试，再在 [registry.py](../engine/registry.py) 注册授权节点。
