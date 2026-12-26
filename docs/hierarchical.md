# 大模块的分层协作流程 `hierarchical`

适合能把接口、时序、环境假设写清楚，且各部分能独立激励和判定的模块。一次拆成一层同级子模块。子模块之间只通过约定的端口交互，顶层负责连接、必要的适配和跨模块行为。独立 `collab` 默认开启的 GPT 与 Gemini 双审仅适用于单个 Block。`hierarchical` 的子模块和顶层均沿用下图中的 `3.5.audit` 独立审查流程，`paired_reviews` 对它们不生效。

## 从 SPEC 到交付

```mermaid
flowchart TD
    S["1 原始 SPEC 与输入检查"] --> P["2.split 拆分 Agent 定义职责、接口、条款和黑盒场景"]
    P --> A["子模块 A · 设计和验证协作"]
    P --> B["子模块 B · 设计和验证协作"]
    P --> N["其余子模块 · 独立协作"]
    A --> UA["A 回归与一致性审查"]
    B --> UB["B 回归与一致性审查"]
    N --> UN["各模块回归与一致性审查"]
    UA -- 失败 --> A
    UB -- 失败 --> B
    UN -- 失败 --> N
    UA -- 通过 --> J["2.units 全部通过，锁定各版本"]
    UB -- 通过 --> J
    UN -- 通过 --> J
    J --> D["3.1 集成设计"]
    J --> V["3.2 顶层黑盒验证"]
    D --> R["3.sync 共同就绪，构建、自检和集成回归"]
    V --> R
    R -- 实测失败 --> X["3.5.debug 根因分析"]
    R -- 实测通过 --> Q["3.5.audit 独立总审查"]
    X --> I["Issue Pool 按批分派"]
    Q -- 发现缺口 --> I
    I -- 顶层修复 --> D
    I -- 顶层修复 --> V
    I -- 以 A 为例，回派原作者 --> A
    I -- 以 A 为例，集成提交局部补丁 --> UA
    Q -- 逐项通过 --> F["3.5 裁决并冻结 → 4 复核和交付"]
```

| 阶段 | 谁做什么 | 通过条件 |
| --- | --- | --- |
| 拆分 | 一位拆分 Agent 从 SPEC 提取顶层、模块名、职责、端口及时序、条款归属和黑盒场景，提交 [module-plan.json 格式](../framework/schemas/module-plan.schema.json) | 必验条款不能遗漏。允许多模块共享条款，也可以只在集成层验证。拒绝未知编号、重复模块名和空场景 |
| 模块协作 | 每个子模块独立运行 `collab`。本线设计与验证作者可异步交流、确认白板、更新自己的方案和工程。实测失败由 Debug 归因，按批认领修复 | 本线回归达标，独立新会话逐点核对本线 SPEC、设计方案、RTL、验证点、TB 和仿真证据。通过阶段 4 后冻结本线版本 |
| 汇合与黑盒验证 | 集成设计读取计划和冻结 RTL，编写顶层。集成验证读取原始输入和顶层场景，独立生成 TB。验证侧不挂载子模块源码、方案或 TB | 每个计划场景都要映射到验收矩阵中已有的检查。双方 Ready 后由调度器装配模块并执行构建、自检和完整回归 |
| 总审查与交付 | 对照原始 SPEC 重新拆分功能点，一并检查跨模块行为。把每个场景关联到审查功能点和对应检查 | 总审查通过且问题关闭。阶段 4 重算证据，核对各子模块的验收、快照、审查和实际合入的源码摘要 |

拆分时优先使用已确认范围中的 SPEC 条款，否则识别原文的正式编号。每个子模块至少要有一个可追溯的编号。没有可用编号时会停下，避免静默遗漏。子模块收到本线接口约定、所分配的原文与行号、已授权 SPEC 附图。公共条件应写入模块约定。跨模块场景应说明外部输入序列、观测时刻和独立判据，例如反压叠加复位、握手停顿、错误传播、异常恢复。

## 发现问题后如何选择修复人

Debug 依据首个出现偏差的检查定位根因，审查员依据未通过的功能点定位缺口。每个问题都有处理路径、责任模块、难度和依据，记录在 [integration/routing.json](../framework/schemas/integration-routing.schema.json)。共同根因先合并，一批可涉及多个模块。同一批中同一个模块只走一种路径。

| 情况 | 分派 | 必须重跑的检查 |
| --- | --- | --- |
| 顶层接错、适配时序或外部判据错误 | `integration`，`unit` 留空。由集成设计或黑盒验证作者认领 | 集成回归与总审查 |
| 模块内部局部 RTL 错误，接口及原有方案、TB 仍适用 | `integration`、`simple` 并指定模块。集成设计通过 `patches/<模块>/<已有文件>` 提交改动单独署名，不能覆盖冻结源码 | 目标模块重新回归、审查和验收，再汇合并做集成回归与总审查 |
| 需更新模块方案或 TB、疑难状态机或时序问题，也可选择把简单问题交还原作者 | `module` 并指定模块。原子线保留会话、历史版本和验收矩阵，收到复现条件后重新协作 | 目标模块重验后重新汇合。无变化的兄弟模块复用原通过版本 |

例如，计数器在 `valid=1, ready=0` 时错误加一，原有模块测试又没覆盖反压，就应该回派计数器设计和验证一起修。若只缺少解除屏蔽首拍的输出比较，则由集成验证补判据。退回模块后，顶层 Issue 必须由新一轮集成结果复核，模块通过本身不关单。

## 启动和恢复

以下命令在 `harness-project` 目录运行。真实项目先按 [README](../README.md) 配置原始输入、Agent、EDA 和资源预算。初始化只用于新目录。首次 `run` 也可显式选 `--flow hierarchical`。正在运行的其他流程不会自动迁移。三模型 `--assured` 仍仅支持 `classic`。

```sh
python3 framework/harness.py init --block blocks/dma_top --name dma_top --flow hierarchical
# 配好 inputs/BlockSPEC.md 和 config 后
python3 framework/harness.py doctor --block blocks/dma_top
python3 framework/harness.py run --block blocks/dma_top --max-steps 100
python3 framework/harness.py status --block blocks/dma_top
python3 monitor/server.py --block blocks/dma_top --port 8088
```

- `--until-stage 2` 在所有子线通过并锁定后、顶层作者启动前返回。用尽本次步数后，状态为 `READY` 可继续 `run`。
- `workflow.max_parallel_agents` 控制并发，范围 1 到 6，默认 3。各子线分波推进，设计与验证各占一个名额。子线和顶层共享父级调用预算，项目存储上限计入子目录和历史版本。
- 对于 N 个子模块，仅考虑一次就绪、全部首轮通过的路径，Agent 调用下限为 `4N + 5`。每个模块有输入检查、设计、验证、独立审查四次。父级另有输入检查、拆分、集成设计、黑盒验证和总审查。实际应留出多轮讨论、Debug、返修及复审额度。
- 一个子模块等待时，其他可运行模块可继续。需要恢复时在父级操作。下面仅用于 `mask` 子线的临时执行故障。输入变更须从父级 `resume --accept-changes --resolution ...` 重新拆分，旧版本仍可追溯。

```sh
python3 framework/harness.py resume --block blocks/dma_top --unit mask --retry --resolution "审查服务已恢复"
python3 framework/harness.py run --block blocks/dma_top --max-steps 100
```

## 追踪结果

[执行流程](http://127.0.0.1:8088/#overview) 显示拆分、子模块通过数和顶层节点。[协作空间 · 子模块](http://127.0.0.1:8088/#collab/units) 可按职责、编号和状态筛选，查看版本、调用次数、审查结果以及关联的 Batch 和 Issue。[总审查](http://127.0.0.1:8088/#collab/audit) 可核对失败点与复审结果。

| 相对父 Block 的位置 | 内容 |
| --- | --- |
| `units/<父运行号>/e<基线号>/<模块>/` | 各自的输入、工作区、检查点、问题池及运行记录 |
| 子目录内的 `delivery/<子运行号>/r<版本>/` | 该版完整交付，包含局部 RTL、TB、方案、证据及审查 |
| `delivery/<父运行号>/modules/<模块>/` | 本次选用的模块 SPEC、RTL、方案、审查和验收材料 |
| `delivery/<父运行号>/integration/modules.json` | 集成版本与模块运行号、验收快照和源码摘要的对应关系 |
| `delivery/<父运行号>/documents/分层集成报告.md` | 子模块验收、黑盒场景到检查与审查点的映射、问题去向 |

### 当前边界

第一版按同级模块拆一次，全部通过后再启动顶层。没有递归分解或多层依赖调度。模块交付使用自包含的 Verilog / SystemVerilog 源文件，跨模块的模块名和工程文件名必须唯一。内置黑盒约束会检查顶层例化、明显层次访问、替代 DUT、`bind` 与 `force` 等。直修会保守比较模块头和端口声明。静态检查无法覆盖所有宏、复杂语法和行为语义，仍需编译、仿真和独立审查。独立审查使用新会话，模型由普通角色配置决定。

## 本地合成演示

此示例走实际调度、收件、冻结和报告逻辑，Agent 和 EDA 返回值由[合成后端](../framework/tests/hierarchical_demo.py)提供。不消耗模型和 EDA 额度，不能作为真实设计验收依据。默认使用新目录 `blocks/demo_hierarchical`，可通过 `HARNESS_DEMO_BLOCK` 改为其他空闲路径。

```sh
# HIERARCHICAL_DEMO_BEGIN
python3 -B - <<'PY'
import json,os,sys
from pathlib import Path
root=Path.cwd()
framework=root/'framework'
sys.path[:0]=[str(framework), str(framework/'tests')]
from engine.controller import Controller
from capabilities import artifacts as a
from hierarchical_demo import DemoBackend, SPEC
block=Path(os.environ.get('HARNESS_DEMO_BLOCK','blocks/demo_hierarchical')).resolve()
if block.exists():
    raise SystemExit('请指定新的演示目录')
demo=DemoBackend()
with a.lock(block):
    c=Controller(block,framework,demo.agent,demo.eda)
    c.initialize('demo_hierarchical',flow='hierarchical')
    (block/'DEMO_ONLY.txt').write_text('合成演示，非真实电路验收。\n')
    (block/'inputs/BlockSPEC.md').write_text(SPEC)
    project=block/'config/project.yaml'
    a.write_config(project,dict(a.read_config(project),max_agent_calls=100,max_storage_bytes=512*1024*1024))
    result=c.run(100)
    print(json.dumps(result['hierarchy'],ensure_ascii=False,indent=2))
    print(result['status'], result['wait'], result['counters'])
    assert result['status']=='COMPLETE', result['wait']
    assert result['acceptance']['acceptance_status']=='PASS',result['acceptance']
    assert [r['route'] for r in result['hierarchy']['routes']]==['module','integration']
    print(c.run_dir)
PY
# HIERARCHICAL_DEMO_END
python3 monitor/server.py --block "${HARNESS_DEMO_BLOCK:-blocks/demo_hierarchical}" --port 8088
```

预期结果为 `counter` 第 2 版、`mask` 第 1 版，顶层进行了三次回归。第一次失败回派计数器，第二次仿真通过但审查发现黑盒漏检，第三次补测后通过。集成侧直接提交模块补丁及越权修改接口的拒绝路径见[调度测试](../framework/tests/test_hierarchy_scheduling.py)。
