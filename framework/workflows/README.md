# 工作流配置

每个工作流对应一个 YAML 文件。发布包中的文件名决定 CLI 的 `--flow` 参数，`profile` 决定作者、材料权限与最低验收要求。任务记录中的 `1`、`3.plan`、`4` 等编号用于对齐历史证据、监控和恢复。执行顺序来自命名节点的编排及其依赖。

| 文件 | 适用场景 | 关键检查 |
|---|---|---|
| [collab.yaml](collab.yaml) | 两位作者共享白板，独立完成设计和验证 | 冻结场景、方案双审、EDA、变异、独立功能审查、出口双审 |
| [classic.yaml](classic.yaml) | 设计与验证分开出方案 | 对齐、三席评审、实现、结果评审 |
| [dual.yaml](dual.yaml) | 两位作者连续承担初稿和定稿 | 对齐、EDA、验证作者归因 |
| [hierarchical.yaml](hierarchical.yaml) | 子模块和集成分开验收 | 子线汇合后才做顶层验证 |

## 增加一条流程

例如在本目录增加 `small-ip.yaml`，沿用协作流程的步骤，方案或出口评审失败时直接暂停，变异存活最多自动修复一次。可以只写以下内容。

```yaml
profile: collab
on_failure:
  plan_pair: {return_to: pause}
  mutation: {return_to: authors, max_repairs: 1}
  exit_pair: {return_to: pause}
```

在工程根目录用 `python3 framework/harness.py init --block blocks/demo --name demo --flow small-ip` 选择。首次运行会固定工作流 ID、执行策略与框架摘要。对已启动的 Block，新增或修改发布文件会触发版本检查。需要保留旧运行时，使用原发布目录。

- **调整编排**时，从同一策略的文件复制完整 `sequence`。节点按声明展开，`parallel` 可用 `limit` 限制并发，`loop` 标记返修范围，`switch` 按执行结果选择 Debug 或独立审查，`foreach` 运行子模块。检查点 `"1"` 和 `"2"` 指向节点，供 `--until-stage` 使用。新增 YAML 不能指定 Python 路径、命令或挂载。
- **调整失败处理**时，`plan_pair`、`scenarios`、`mutation`、`exit_pair` 可回到 `authors` 或选择 `pause`。`invalid_mutant` 可回到 `mutants` 重新出题一次或暂停。使用 `max_repairs` 只能收紧既有上限。任何失败都不能直达交付。
- **增加交接要求**时，在单个流程或 Block 的 `handoffs` 中写 `from`、`to` 和 `files`。任务 ID 用引号标作字符串。文件可校验格式、JSON Schema、必填键、Markdown 章节等。公共要求由 [_handoffs.yaml](_handoffs.yaml) 管理。新增规则不得扩大材料授权或删除原要求。
- **兼容旧项目**时，原有 `config/workflow.yaml` 的 `sequence` 仍可覆盖发布模板。仅对完整旧版协作编排补齐新验收链。新流程文件缺失必经节点、交换成功与失败出口、伪造评审并发或旁路交付都会被拒绝。派生的协作流程必须启用双审。

## 协作评审怎样收敛

两席独立评审并各自提交结论，调度器生成外层版本信封，同时校验报告内的任务、尝试、输入摘要和模型身份。两席均通过才放行。任一席失败时，作者收到合并的发现和同类修复分组，按共用过程、调用点及相关场景一次核对。P2 建议可保留，实测疑点仍需用变异验证。

每席只能收到自己过往的发现摘要。跟踪依据包括条款、场景、失效机制和工程位置。重新打开已关闭问题或提高等级，需要说明新证据或反例。历史原文归档，最新状态和等级变化写入双审记录。

首次评审、上次失败、功能或依赖变化时全审。上次两席均通过，材料完全相同，或只改变可识别的 `$display` 时间参数精度及配套时间说明，才进入增量方案评审。两席仍需独立提交当前版本的完整映射，逐行引用改动。出口始终全审。增量规则不会跳过仿真、变异或独立功能审查。

新增流程示例的自动测试见 [test_custom_workflows.py](../tests/test_custom_workflows.py) 和 [test_recipe_routes.py](../tests/test_recipe_routes.py)。开发新的执行能力时，先实现 L2 合同和测试，再在 [registry.py](../engine/registry.py) 注册授权节点。
