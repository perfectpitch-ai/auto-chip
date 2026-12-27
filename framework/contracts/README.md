# Harness 三层架构和 base/v1

用户仍通过 [harness.py](../harness.py) 操作 Block。三条[设计流程](../workflows/README.md)沿用原任务编号、交付检查和模型通过条件，默认协作流程在场景清单中增加输入核对记录。Block 人工配置和内置流程使用 YAML，兼容旧版 JSON 内容。任务交接、运行快照和 Base 通信继续使用 JSON。单机部署需要 Python 3.9+ 和 PyYAML，在仓库根目录执行 `python3 -m pip install -r framework/requirements.txt` 安装依赖。执行真实作业仍需原有工具和容器环境。

| 层次 | 代码入口 | 负责的决定 |
|---|---|---|
| L3 工作流 | [工作流 YAML](../workflows/)、[角色指令](../roles/)、[交接规则](../workflows/_handoffs.yaml) | 声明阶段、并行、交接、回退和检查点 |
| L2 引擎与能力 | [调度](../engine/scheduler.py)、[执行与恢复](../engine/)、[公共能力](../capabilities/) | 编译依赖，检查授权、版本和证据，安排 Agent 与工具作业，冻结交付 |
| L1 Base | [服务进程](../base/server.py)、[存储实现](../base/store.py) | 按发布清单启动受信插件，以任务键去重，保存不可变字节、作业事实、快照和协作回执 |

上层通过 [BaseClient](../sdk/client.py) 调用 Base。[JSON Schema](contract.schema.json) 与[字段校验](./__init__.py)独立于 Base。旧的 `core/` 兼容入口已删除。脚本迁移时使用 `engine.controller`、`engine.scheduler`、`capabilities.artifacts`、`capabilities.eda.execution_matrix` 和 `capabilities.agents.collab_workspace`。配置模板在 `framework/config/`。部署前请从新的发布目录运行，避免旧文件参与框架摘要。工作区授权由引擎显式注入，执行插件启动前再次核对。生产 CLI 的 `run`、`resume` 和 `add-seeds` 在 Block 锁内打开运行作用域。只读命令、部署探针和不启用作用域的内部测试入口保留原调用方式。

[插件与证据存储](../../docs/architecture.md)说明包版本、知识注入、`/job/plugin` 的只读投递、Python Base 的 `job_changes` 和每 Block 可重建的 `state/evidence.sqlite`。[四条专项工作流](../../docs/workflows.md)只按回执推进，不向 Base 增加 RPC，不写正式交付结论。

## 从任务到结论

1. 引擎用 `run_id / epoch / task_id / attempt` 指定任务，另传 `basis_hash` 绑定输入版本。每个实际作业再加一个 `slot`。Agent 使用 `agent`，EDA 使用工具、配置和种子的原有组合名。
2. L2 的 `advance(task, facts, reader, pack)` 首次返回 `PLAN`。只读材料按逻辑名和 SHA-256 登记，Agent 使用 `input`，EDA 使用 `source` 与 `job`。动态 `live.json` 单独走协作通道。指令、角色文件、模板、Skill、任务单和工具输入在插件启动前再次校验。
3. 引擎先把计划写入 `state.commit.active`，再按键查询作业。只在已登记且尚未提交时调用 `job.submit`。并行角色可以并行执行，快照和事件游标由同一运行驱动串行提交。
4. Base 只执行宿主发布的 `agent@1` 和 `eda@1` 模板。受信 [worker](../plugins/runtime_worker.py) 从已准备的工作区和原始受信配置复核任务、挂载与凭据。worker 通过 stdin 接收 `spec / bundle / payload`，stdout 返回 JSON 收据。容器不获得 Base 控制通道。
5. 进程正常退出只能产生候选结果。L2 校验 Agent 提交、EDA 聚合、任务版本和证据。工作流按原有流程裁决并复算交付门槛。用户核对验收时仍以 `acceptance_status` 为准。

## 跨进程协议

启动参数为 `--stdio`，工作目录是 `framework/`。每帧是以换行结束的 UTF-8 JSON，控制帧上限 1 MiB。请求、响应按 `v / id / op` 关联，标准输出仅承载协议。可参考[丢失响应与仿真失败的示意报文](example.json)，其中的引用和作业记录为说明数据。

| 方法 | 约定 |
|---|---|
| `run.open` | 每条连接绑定一个运行和一个 epoch，核对 `release_ref`、`build_id` 和所需特性 |
| `state.load`、`state.commit` | 检查 `expected_rev`，以 `commit_id` 去重，原子保存快照引用、游标、活动计划和回执 |
| `job.submit`、`job.get`、`job.cancel` | 作业键不可绑定第二份输入。提交重放返回原作业 ID。不可确认终止的作业保留 `UNKNOWN` |
| `artifact.put`、`artifact.get` | 文件通过运行专用 `in/`、`out/` 一次性票据交接，双方校验长度和原始字节的 SHA-256 |
| `events.read` | 返回游标之后的有序事实。`job.changed` 提示重新查询，`channel.request` 需要对应回执 |

`HARNESS_BASE_HOME` 指定本次运行的目录。宿主在启动前提供 `release.json`，包含运行身份、发布摘要和 profile。执行插件需继承 `HARNESS_BASE_BLOCK`、`HARNESS_BASE_OWNER`、`HARNESS_BASE_CWD` 及受信部署环境。Base 内部存储格式由后端自定，宿主只使用发布文件与约定的交换区。

协作插件保留容器侧 `/work`、`/input/live.json` 的原协议。宿主根据实际任务确定通道身份，将请求写入 `in/req-<key_sha256>-<n>`，其中键按 [dumps](./__init__.py) 规范编码。Base 仅接收已授权活动作业的下一条请求。引擎将协作日志、回复引用和消费位置一起提交。Base 落盘后写入 `out/reply-<key_sha256>-<n>`，重开运行时补送，宿主核对后再发布给双方。

## 恢复与切换后端

- 新运行使用 [base-launch.yaml](../base-launch.yaml) 的默认构建。原有部署可继续单独使用 `base-launch.json`。升级时保留原有后端和摘要，避免两份配置同时存在。每个 Block 的 `state/base/current.json` 保存绑定。确认新基线会开启新 epoch，沿用原运行的后端。
- `state/state.json`、`state/checkpoints/`、`history/`、`runs/` 和 `delivery/` 保留原有布局。Base 提交成功后再发布兼容视图，最后写 `state.json`。若导出中断，下次写命令会从已提交快照恢复检查点。旧式 Block 在没有 Base 记录时按原版本规则读取。框架摘要变更仍需按原流程确认与重查。
- 如外部状态不明，程序会暂停。核实原作业已经终止后，使用 `resume --retry --resolution "核对依据"`。不要删除运行入口、会话、作业收据或锁文件来强行恢复。备份时保留完整 Block，受信插件仍使用原有工作区、会话与证据文件。
- 后续接入 Rust 时，提供相同的 9 个操作、交换区和 `jobs.v1 / state.v1 / artifacts.v1 / events.v1 / channel.v1` 特性。部署方在 `builds` 添加与服务握手一致的构建标识，填写 `executable` 绝对路径与文件 `sha256`，再修改 `default`。保留原构建供旧运行继续使用。启动清单和 L1 实现独立于上层框架摘要。切换测试使用独立可执行文件模拟第二个构建，尚未验证真实 Rust 实现或跨后端移交在途作业。
- 本地回归从仓库根目录运行 `python3 -B -m unittest discover -s framework/tests -v`。实际进程协议见 [Base 测试](../tests/test_base_server.py)，两条正式工作流恢复和后端切换见[集成测试](../tests/test_runtime_flows.py)，模拟 Docker 的 CLI 验证见 [worker 测试](../tests/test_base_worker.py)。
