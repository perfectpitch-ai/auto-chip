# Auto-Chip 三层架构、可拆插件与证据存储

这次保留现有 Python 引擎、YAML 编排、base/v1 和单机部署。原架构已经能冻结工程、隔离执行、按作业键恢复和重算验收。最值得改的是跨层重复、只为一条流程写判断，以及调试时难把分散的执行记录串起来。

## 每一层改了什么

| 层 | 原来已有 | 这次补上 | 继续守住的边界 |
|---|---|---|---|
| L3 工作流 | [四条正式设计流程](workflows.md)、阶段、并发、交接和返修 | [四条专项流程](../framework/workflows/_strategies.yaml)、插件知识、有限重试和同组比较 | 正式 Block 只能经 `run` 和交付检查。新流程先以独立 `case` 验证，回执无法指定程序路径 |
| L2 能力与引擎 | 权限、基线、评审、工具、回归与交付 | [六张方法卡](../framework/capabilities/methods.yaml)、[度量检查](../framework/capabilities/closure.py)、[插件发现](../framework/plugins/catalog.py)、[可重建索引](../framework/capabilities/evidence.py) | 模型负责提出设计、归因和解释，程序负责核对版本、统计、分派及停止 |
| L1 Base | 内容寻址、单写者、快照、通道、提交幂等、按键恢复 | [重复字节校验复用和逐次作业变更记录](../framework/base/store.py)。沿用只读作业包交付插件文件 | 不增加 DC 专属 RPC。Base 只执行受信发布的 profile，不解析 PPA 或判断芯片通过 |

```text
L3   run 与设计 YAML                         case 与四条专项 YAML
       │                                       │
L2   原控制器、角色、验收矩阵          ⇄        方法卡、插件清单、确定性计算、回执
       │                                       └─ 外部执行器或人工提供实测证据
       │  agent@1 / eda@1
L1   base/v1 → 作业包 → 受信 worker → 隔离容器
       └─ 提交快照与作业事实 → 发布检查点和文件 → 派生证据索引
```

未增加常驻服务或调度框架依赖。原设计链路继续使用 [9 个 Base 操作](../framework/contracts/README.md)。跨 Block 的资源租约、全局许可证队列和跨团队索引需要部署侧的权限与并发策略，这版保持每个 Block 独立。带旧流程的检查点仍应在原发布目录查阅或收尾，不能把旧结论套用到其他流程。

## 加一个能力

将一个受信目录放到 `framework/extensions/`。参考 [DC 清单](../framework/extensions/dc/plugin.yaml) 和[知识](../framework/extensions/dc/KNOWLEDGE.md)。`framework/plugins/` 保存宿主侧的基础设施。新能力只需放在 `extensions`，无须在宿主注册任意 Python 入口。

```text
extensions/dc/
  plugin.yaml             身份、版本、适用方法、可选工具插槽和执行文件
  KNOWLEDGE.md            何时用、如何调、去哪里看报告、哪些结果不能接受
  adapter.py              可选的容器内入口
  synth.tcl               清单列明的执行资源
```

```yaml
api: 1
id: dc
version: 1.0.0
summary: Design Compiler 单场景 RTL 综合、约束核对与时序面积报告
methods: [design, verification, debug, optimization, closure]
tool: check_synthesis
runtime: [adapter.py, synth.tcl]
```

- **只提供知识**时省去 `tool` 和 `runtime`。`methods` 从 `contract/design/verification/debug/optimization/closure` 选择。按当前角色匹配到的卡注入 `AGENTS.md` 或专项任务的 `guidance`。用途与限制要写进包内，不能放授权码、客户数据和私有配置。
- **自带工作流**时添加 `workflows/<id>.yaml`，按[专项合同](cases.md)写输入、步骤和出口。安装即发现，自动绑定所属包，重名拒绝。可复用已有计算和校验，新增受信计算需审查宿主代码。不能靠 YAML 新增宿主命令。
- **接工具**时从 `check_lint / check_cdc / check_rdc / check_formal / check_synthesis` 中选一个已有静态检查插槽。工具包需有 `adapter.py`，最多 16 个扁平执行文件，后缀为 `.py / .tcl / .json`，单文件上限 512 KiB。适配器读取 `HARNESS_JOB`、`HARNESS_SOURCE`，按[工具结果协议](../framework/schemas/tool-result.schema.json)写到 `HARNESS_RESULT`。新增工具协议或全新类型的签核仍需显式扩展引擎。
- **版本与权限**按目录名和清单 `id` 一致、API 版本、文件类型、受控路径、内容摘要核实。发现时只读数据。清单、知识、执行文件和包内流程共同决定包摘要。未引用的包独立于 Block 核心摘要。已引用包变更会使冻结版本失效。SHA-256 绑定字节，来源和发布者仍由部署方确认。

可对照 [MCP 工具发现和结构化输入](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)。这里采用本地清单和既有的容器边界，没有引入 MCP 服务、动态主机导入或后台下载。

### 启用 DC

```sh
python3 -B framework/harness.py plugins
python3 -B framework/harness.py plugins --id dc
python3 -B framework/harness.py workflows --flow ablation
```

**只读知识**可在 Block 的 `config/workflow.yaml` 或专项的 `case.yaml` 加 `plugins: [dc]`。只有匹配方法的任务会收到知识。内置流程保持不变，这项设置不会启动综合。**正式综合检查**则在 `config/tools.yaml` 中合并下面的插槽，其余工具、镜像和资源配置保留。绑定工具时已自动加载相应知识。示例时限仅用于说明格式。

```yaml
tools:
  check_synthesis:
    enabled: true
    plugin: dc
    command: []
    timeout_seconds: 3600
```

项目要求必须综合时，把 `check_synthesis` 合并进 `config/project.yaml` 的 `assurance.rtl_checks`，并要求验收矩阵 `required_tools` 包含它。启用只是提供能力，是否排入 3.4 由批准的矩阵决定。可把 `plugins --id dc` 输出的 `sha256` 写为同一插槽的 `plugin_sha256`，拒绝意外替换，省略时在创建基线时自动计算。`doctor --block BLOCK` 检查部署配置，不能据此认定 DC 或许可可用。

**执行链路**由 `catalog.bind` 校验插槽，固定命令 `python3 -I -B /job/plugin/adapter.py`。调度器仅把清单中的执行文件暂存到本次作业的 `job/plugin/`，随源文件和 `job.json` 一起进入 Base 输入包。worker 重验输入，容器只读挂载 `/job` 和 `/source`。验收重查插件 ID、摘要、命令、时限、工程指纹和结果，交付时将执行文件保存在 `replay/plugins/<id>/`。

**站点准备**在固定的 EDA 镜像内安装 `dc_shell`、许可证环境和 `/opt/autochip/dc/site.tcl`。由部署者在其中配置库搜索路径、`target_library`、`link_library` 及下列变量。示意值必须替换成项目批准值，不在此提供 PDK 或许可证。

```tcl
set ac_top my_top
set ac_files [list pkg.sv submodule.sv my_top.sv]
set ac_sdc /opt/autochip/dc/my_top.sdc
set ac_time_to_ns 1.0
set ac_area_limit 100000.0
set ac_min_wns_ns 0.0
```

文件名相对 `/source/engineering/design/`，顺序来自站点配置。SDC 在 `/opt/autochip/dc/` 内。`ac_time_to_ns` 是工具时间单位换算到 ns 的正系数，面积为库 cell area 单位。站点脚本、库、SDC、顶层与实际工程必须在部署端匹配。不要让作者的工程带入启动脚本。命令和报告流程可参考 [DC 产品说明](https://www.synopsys.com/implementation-and-signoff/rtl-synthesis-test/design-compiler.html)及[公开 Tcl 工程示例](https://github.com/StanfordVLSI/dragonphy2/blob/master/designs/dragonphy_top/synopsys-dc-synthesis/dc.tcl)。

[适配器](../framework/extensions/dc/adapter.py)执行 `dc_shell -f /job/plugin/synth.tcl`。脚本分析、展开、链接、加载约束、确认存在时钟、运行设计检查与 `compile_ultra`，保留 `check_timing / report_qor / report_timing / report_area / report_constraint` 及日志。`dc/metrics.json` 归一化单场景英文报告中的 setup 最差裕量、各路径组 TNS 之和、违例路径数、总 cell 面积、时钟数及门槛结果。组间可能重复端点，因此不能把路径数当唯一端点数。

适配器以完成标志、报告齐全、必要字段、设计及时序检查告警等为准。缺许可证、解析失败、缺报告均不会以进程正常退出冒充成功。仍须人工核对本站实际 DC 版本的报告格式、库、约束完整性和路径覆盖。真实 DC、正式等价、物理签核都没有在本轮跑过。多版本对照使用 `ablation`，由站点执行器按相同条件收集两份报告并判定准入。`power` 和 `sta` 提供知识，当前不启动 PowerArtist、PrimePower 或 PrimeTime。

### 拿掉 DC

1. 新项目不使用该功能时，去掉 `workflow.plugins` 中的 `dc`、对应强制检查和验收矩阵要求，将该工具插槽还原成 `{enabled: false, command: [], timeout_seconds: null}`。用这个配置建立新基线。不可为解除一次失败而放宽原验收。
2. 将 `extensions/dc/` 移出扫描目录，重查 `plugins` 与 `workflows`。插件列表会减少一项，内置流程仍为八条。未引用该包的 Block 保持原摘要。安装回相同字节即可重新发现。
3. 已引用 DC 的活动基线或专项缺少插件会停止。改变专项所用的插件时，请用新目录重新评估。保留旧发布目录供旧运行继续，或按原流程接受新基线并重新验证。Base 的代码摘要也属于运行绑定，升级 L1 时同样保留旧发布。移走包不会删除历史证据。

## 日志究竟存在哪里

原来已有 SQLite 执行日志和按内容寻址的文件。主要缺口是难按任务、轮次、工具或错误类型查到跨检查点的证据，且旧作业事件只告知某个键变了。现在增加时序记录和一个可重建的查询库。

| 位置，相对 Block 根目录 | 保存什么 | 哪些信息可信 |
|---|---|---|
| `state/base/<run_id>/e<epoch>/journal.sqlite` | Python Base 的身份、提交、作业、事件、通道请求。新增 `job_changes` 与 `events` 按 `seq` 关联，包含纳秒时间、状态、退出码和输出引用 | 执行恢复依据。作业 EXITED 只说明进程结束 |
| 同一 Base 目录的 `objects/` | 不可变请求、输入、输出和快照字节。相同摘要命中时复核两端内容，避免重复写盘 | Base 运行范围内的对象。与 Block 历史库的去重范围分离 |
| `state/state.json`、`state/checkpoints/`、`history/objects/sha256/<前两位>/<摘要>` | 已发布状态、检查点、原始提交、工程、报告及收集到的日志 | 派生索引的重建来源。恢复时仍以 Base 最新提交为准 |
| `runs/<run_id>/evidence/`、`delivery/` | 人和工具可读的当前证据与获批交付副本 | 证据必须与版本对应，正式结论看 `acceptance_status` |
| **`state/evidence.sqlite`** | 每 Block 一份查询库，跨尝试和基线。主表 `records` 保留事件与新增或改变的引用，`current_refs` 维护最新映射 | 只做检索，索引损坏不会更改已经提交的作业或放宽验收 |
| 独立 case 的 `receipts/` 与 `evidence/` | 外部回执和其引用的文件，重新执行 `case` 或 `compare` 时按摘要复核 | 不写原 Block 的库。需要单独留存 case 和原始输入 |

**形式为固定列加可选属性，原文按摘要引用。** `records` 的稳定列是 `run_id, epoch, seq, at, kind, task_id, attempt, name, sha256, tool, status`。`attrs` 是按允许字段生成的 JSON，按记录类型带流程、任务状态、输入摘要、配置、种子、错误类型或插件版本等。状态变化写 `event`，产物按 `artifact / submission / evidence / log` 分类。任务、工具和摘要有索引，配置和种子使用 SQLite 的 JSON 查询，需要 SQLite 支持 json_extract。类似 [OpenTelemetry 日志字段和属性](https://opentelemetry.io/docs/specs/otel/logs/data-model/) 与 [OpenLineage 作业、运行和数据关系](https://openlineage.io/docs/spec/object-model/) 的分工。未部署外部采集服务。

```sh
python3 -B framework/harness.py evidence --block BLOCK --kind event --limit 20
python3 -B framework/harness.py evidence --block BLOCK --task-id 3.4 --tool simulate --status FAIL --verify
python3 -B framework/harness.py evidence --block BLOCK --config default --seed 17 --kind log
python3 -B framework/harness.py evidence --block BLOCK --plugin dc --tool check_synthesis
python3 -B framework/harness.py evidence --block BLOCK --rebuild --verify --limit 1000
```

- 默认返回最近 50 条，单次 1–1000 条。`current` 比较最新事件和已发布状态，`--verify` 逐一按 1 MiB 分块读回**命中行**的原对象校验摘要。`--rebuild` 在 Block 锁下从检查点构造临时库，校验后原子替换。索引版本由 `PRAGMA user_version` 管理。损坏、缺文件、检查点不连续或旧格式不能静默当成最新。
- 数据库不复制完整通道内容、模型提示、私有说明、原始日志和波形。原始文件及路径、工具名等元数据仍有访问要求。日志应由工具列入证据清单。大波形不会自动入库，项目需按预算另行留存，建议同时留摘要、采样范围、时间单位、保留期限和失效位置。未建立全局收集服务或自动清理规则。
- 单写者、本地文件系统优先。未默认开启 WAL，尤其不要假定多台主机可以安全共享同一文件锁。参见 [SQLite WAL 限制](https://www.sqlite.org/wal.html) 和[网络文件系统注意事项](https://www.sqlite.org/useovernet.html)。备份仍应保留完整 Block，单独复制派生库无法恢复工程。

[工作流目录](workflows.md) · [方法与验收](methods.md) · [专项执行合同](cases.md) · [Base 协议](../framework/contracts/README.md)
