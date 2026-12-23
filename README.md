# Auto-Chip · Block Harness

Block Harness 是面向单个芯片功能模块（Block）的设计与验证调度框架。它从一份规格说明书（SPEC）出发，组织 AI Agent 分别编写 RTL 和独立验证环境，调用配置好的 EDA 工具执行检查，并把每轮结果关联到对应的规格、代码版本和评审决定。

## 功能与用途

| 工程任务 | 框架如何协助 | 主要产物 |
| --- | --- | --- |
| 明确验收范围 | 检查 SPEC 和已启用的约束，记录缺失或冲突的条款，固定输入版本 | 共同输入基线、输入问题清单 |
| 独立设计与验证 | 设计侧制定微架构方案，验证侧独立定义预期行为和检查方法。双方约定观测事件与采样时机，分别接受评审 | 详细设计方案、验证方案、观测接口约定、验收矩阵 |
| 实现与回归 | 组织生成 RTL、Testbench、参考模型和检查器。通过工具适配器执行构建、注错自检、仿真和覆盖率采集 | 设计与验证工程、检查记录、执行日志、代码与功能覆盖率报告 |
| 定位失败并修复 | 三个评审实例分别审查执行证据，调度器按结论安排设计修复、验证修复、方案调整或补证。达到停止条件时转人工 | 归因报告、修复记录、问题账本 |
| 复核与交付 | 冻结获批版本，核对文件哈希与验收结果，保留检查点和历史记录 | Block 验收报告、工程快照、交付清单、重放配置 |

例如，验证 FIFO 在反压期间能否保持输出稳定时，设计侧负责实现握手逻辑，验证侧独立编写断言并通过注错检查断言能否发现故障。若回归失败，评审会结合采样时序和检查结果判断应修改 RTL、验证环境还是接口约定。修复后重新执行自检、回归和评审。

**v0.3.0** 支持在单机上并行运行多个独立 Agent。评审先汇总意见、逐项计票，再把同一任务要处理的问题合并派发。使用 Python 3.9+ 即可运行框架测试和合成演示。真实 Block 验证需要配置模型、容器、EDA 工具和许可证。工程包含[小型 Block 的 VCS/URG 适配器](framework/adapters/README.md)和[两位计数器测试](examples/fastone_counter/README.md)。流程结束后，请核对交付包中 `acceptance.json` 的 `acceptance_status`，以及报告中的验收范围和遗留问题。

运行时可打开[执行监控网页](#monitor)，查看四阶段流程、并行任务和已生成的文件。

### RTL 编码规范

设计 Agent 默认使用框架内的 [RTL 编码规范](framework/guidelines/rtl-coding-guidelines.md)。这份执行版按 [YouTheFreedom1999 的上游规范 b893e84](https://github.com/YouTheFreedom1999/verilog-asic-rtl-guidelines/blob/b893e84e87a9b449f63c5621281f0ae59f39a78d/docs/rtl-coding-guidelines.md) 整理，保留 37 条有效规则的 LE 编号、适用条件和建议项。无需联网或另设开关。

框架把规范写入相关任务的只读 `AGENTS.md`。设计侧在方案阶段核对接口和参数，首次编码和每轮修复都要自查完整 RTL。结果评审按条款复核，确认的设计问题可携带 LE 编号一起发回修复。建议项不单独阻塞，编码自查不代替 lint 或仿真。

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
python3 framework/harness.py --version
python3 -B -m unittest discover -s framework/tests -v
```

首次使用可先看 [本地模拟演示](#211-无环境体验跑一次本地模拟演示)。准备运行真实模块时，从下文第 2.2 节开始初始化。模型和凭据来源在 [`config/cli.json`](#agent-auth) 中选择，目前支持 Codex CLI。框架内部的调用关系和适配器规范见仓库内的 [工程实现说明书](IMPLEMENTATION.md)。

公开提交前请检查暂存文件，避免将内部 SPEC、认证文件、运行状态或交付数据上传到仓库。

---

## 1. 快速看懂 Harness

### 1.1 四阶段流程与步骤编号速查

命令输出、日志和恢复参数里经常出现 `2.1`、`3.5`、`2.4.r1`、`a2` 这类编号，含义如下：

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
| **有效多数** | 3 人独立评分，每维 0～2 分，总分 ≥ 5 且各维均非零才计票。自动归因要求同一问题至少两张有效票确认相同责任方。单人发现的具体疑点需要复核。 |
| **受控反馈** | 按问题传回原始条款号、现象分类和约定的信号数值。RTL 实现问题可附有效的编码条款号。验证源码、参考模型和完整测试计划不得传给设计侧。 |

### 1.3 使用前先记这 5 条铁律

1. **输入文档：SPEC 必填，其余三份按需提供**。《Block 需求》《设计约束》《验证约束》三份文档可不提供（在配置中填 `null` 或直接省略），不需要建空文件。但**文件可选不等于必要信息可缺失**——比如覆盖率门槛、关键功能行为如果没在 SPEC 里写清，流程仍会报错并请你补进 SPEC，Agent 不会替你拍板。
2. **配置文件：后缀叫 `.yaml`，但必须写标准 JSON**。不支持 YAML 缩进语法、注释和尾随逗号，写错会直接报错。
3. **操作入口：一切走 `framework/harness.py`**。不要直接运行内部阶段脚本，也不要手动修改 `state/`、`runs/`、`history/` 里的文件。
4. **认清两层“通过”**：`doctor` 显示 `ready: true` 只代表静态配置没漏项，不代表镜像能起、账号能登或 EDA 许可证可用；流程变成 `COMPLETE` 或命令返回 `0` 只代表流程跑完了，**电路到底合不合格，必须看 `delivery/<run_id>/acceptance.json` 里的 `acceptance_status`**。
5. **严守设计与验证隔离**：人工排查时可以看全部文件，但往设计侧回传信息时必须走受控反馈格式，不能把验证代码或测试计划贴给设计侧。

---

## 2. 从零上手：跑通一个 Block

本章用虚拟模块 **`dma_demo`** 演示完整部署与运行路径：

> 放好框架 → `init` 初始化 → 放入 SPEC → 准备外部镜像与适配器 → 填写 CLI 和部署配置 → `doctor` 静态体检 → `isolation-probe` 容器探测 → 单步试跑 → 连续跑完 → 查看交付。

> **还没准备好真实 Agent 或 EDA 环境？** 可以直接跳到 [2.11 无环境体验：跑一次本地模拟演示](#211-无环境体验跑一次本地模拟演示)，只需 Python 3.9+ 就能在本地观察一遍“失败 → 自动修复 → 回归 → 交付”的完整控制流程。

下面假设你在 Linux 开发机（用户名 `chip`）上，把工程放在 `/home/chip/harness-project/`。实际使用时换成你自己的路径即可；除第 1 步复制工程外，后续所有命令都在工程根目录执行。

### 2.1 第 1 步：放好共享框架 `framework/`

假设工程包已解压在 `/home/chip/Downloads/harness-project/`，把它复制到目标目录并检查环境：

```sh
cp -R /home/chip/Downloads/harness-project /home/chip/harness-project
cd /home/chip/harness-project
pwd
ls framework/harness.py framework/config-templates
python3 --version
python3 framework/harness.py --version
```

确认以下三点：
- `pwd` 为 `/home/chip/harness-project`；
- Python 版本 ≥ 3.9（框架只用 Python 标准库，无需安装第三方包）；
- `harness.py --version` 输出 `0.3.0`。

工程根目录由共享框架 `framework/` 和模块目录 `blocks/` 同级组成。以后新建多个 Block 时，都共用同一份 `framework/`；配置某个模块时，只改该模块自己的 `blocks/<模块名>/config/`，不要改共享模板 `framework/config-templates/`。

### 2.2 第 2 步：用 `init` 初始化模块目录

在工程根目录执行：

```sh
python3 framework/harness.py init --block blocks/dma_demo --name dma_demo
```

- `--block`：决定文件夹建在哪里（相对当前目录）；
- `--name`：给这个模块起的名字（会写入配置文件的 `block_id`）。

命令会返回 `block_id: dma_demo`、绝对路径和 `status: INITIALIZED_NOT_READY`，并自动生成以下目录骨架（如果目录已存在，会拒绝覆盖）：

```text
blocks/dma_demo/
├── config/                  # 本地 CLI 配置和 5 份部署配置
│   ├── cli.json             # API 网关、密钥、CLI 和可选模型，禁止提交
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

**如果只提供 SPEC**：直接保持 `blocks/dma_demo/config/project.yaml` 中默认的 `inputs` 字段不变即可（其余三项为 `null` 或省略都表示不提供）：

```json
{
  "requirements": null,
  "spec": "inputs/BlockSPEC.md",
  "design_constraints": null,
  "verification_constraints": null
}
```

> 注意：上面只是 `project.yaml` 里的 `inputs` 字段片段，不要用它覆盖整个 `project.yaml`。

**如果额外提供其他文档**：把对应文件复制到 `inputs/`，并把 `project.yaml` 中对应键的 `null` 改成相对 `blocks/dma_demo/` 的路径。例如额外启用《设计约束》：

```sh
cp /home/chip/spec-source/dma_demo/设计约束.md blocks/dma_demo/inputs/设计约束.md
python3 - <<'PY'
import json
from pathlib import Path
path = Path('blocks/dma_demo/config/project.yaml')
data = json.loads(path.read_text())
data['inputs']['design_constraints'] = 'inputs/设计约束.md'
path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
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

可在 `project.yaml` 里添加与 `inputs` 同级的 `"input_images": {"spec": ["spec-01.png"], "requirements": ["requirements-01.jpg"]}`。将图片放在 `inputs/assets/`，在相应 Markdown 中用 `![示意图](assets/spec-01.png)` 引用。文件名以来源键和短横线开头，余下部分用英文字母、数字、下划线或短横线，扩展名为 `.png` 或 `.jpg`。框架只读取显式列出的文件，按正文的角色授权分发，图片内容参与输入基线校验。未配置时维持纯文本输入。

### 2.4 第 4 步：准备外部运行环境（镜像、网络、认证与适配器）

Fastone 用户请先看 [Singularity 与 Slurm 部署说明](IMPLEMENTATION.md#fastone-runtime)。下面的 Docker 配置示例用于其他部署。

`init` 只建骨架。跑真实任务前，先确认本机容器服务正常（`docker version` / `docker info`），并准备好下表 6 项外部依赖（若团队已有现成部署，直接向运维获取对应镜像摘要、网络名、认证方式和适配器即可）：

| 准备项 | 填到哪里 / 放到哪里 | 就绪条件 |
| --- | --- | --- |
| **Agent 容器镜像** | `agents.yaml` 的 `image` | 内含 Python 3 与匹配架构的 Linux Codex CLI；配置必须写 `镜像名@sha256:64位摘要` 且已在本机存在（不能只写 tag） |
| **EDA 容器镜像** | `tools.yaml` 的 `image` | 内含 Python 3、VCS 等实际仿真工具与运行库；同样须写 `镜像名@sha256:摘要` 且已在本机存在 |
| **Agent 受控网络** | `agents.yaml` 的 `network` | 事先建好并限制出口只通模型服务；配置文件里的 `network_reviewed: true` 只是人工确认标记，不会自动建网或配防火墙 |
| **EDA 受控网络** | `tools.yaml` 的 `network` | 能访问所需许可证服务；如果工具完全离线，直接填 `none` |
| **Agent 认证** | [`config/cli.json`](#agent-auth) | 宿主机保存私有网关凭据，框架负责启动所选 CLI |
| **EDA 工具适配器** | `framework/adapters/vcs_adapter.py` | 内置适配器执行 VCS 编译、仿真、自检和 URG 覆盖率采集 |

四个工具共用入口 `["python3", "/adapters/vcs_adapter.py"]`。选择该入口后，框架会向相应角色说明工程交付格式，自动将本轮仿真目录只读挂载给覆盖率任务。适配器要求独立的 Verilog/SystemVerilog 源文件和 `engineering/verification/vcs.json`。自定义工具请使用独立文件名，避免触发内置适配器专用约定。

宿主机上的 `framework/adapters/` 会以只读方式挂载到 EDA 容器里的 `/adapters/`，因此下面配置里的命令统一写 `/adapters/vcs_adapter.py`。需要自己构建镜像或编写适配器时，分别参考 `framework/containers/` 下的 Dockerfile 和 [工程实现说明书 · 第 6 章](IMPLEMENTATION.md#6-eda-执行与工具适配合同)。

### 2.5 第 5 步：配置本 Block 的 CLI 和运行环境

需要修改的文件都在 `/home/chip/harness-project/blocks/dma_demo/config/`（每个字段的完整解释见 [第 4 章](#4-配置文件参考手册)）：

| 配置文件 | 这一步改什么 |
| --- | --- |
| `project.yaml` | 填好 `max_agent_calls`（最大 Agent 调用次数）和 `max_storage_bytes`（总存储上限）；`block_id`、版本号和默认 `inputs` 保持不变 |
| `cli.json` | 用户填写 CLI、API 网关和凭据来源。可选填模型 ID |
| `agents.yaml` | 部署者填写容器运行时、镜像摘要、受控网络、超时时间和资源配额 |
| `tools.yaml` | 填入容器运行时、镜像摘要、网络、4 个基础工具的适配命令与超时时间；如需许可证服务器环境变量，填在 `environment` 里 |
| `workflow.yaml` | 新建 Block 默认最多同时运行 3 个 Agent。按机器资源和网关限额调整 `max_parallel_agents` |
| `retention.yaml` | 首次运行保持默认策略（保留已引用证据，不自动删证据） |

<a id="agent-auth"></a>
#### 配置 CLI 和网关

新建 Block 时，`init` 会生成权限为 `0600` 的 `blocks/<模块名>/config/cli.json`。使用 ppaibb 双密钥模板时，两把密钥都在仓库外保存。下例为兼容的单密钥配置。

```json
{
  "cli": "codex",
  "api_base_url": "https://gateway.example.com/v1",
  "api_key": "YOUR_API_KEY"
}
```

| 字段 | 用法 |
| --- | --- |
| `cli` | 必填，当前只支持 `codex`。其他值会在启动前报错 |
| `api_base_url` | 必填，使用支持 Bearer 认证和流式 Responses API 的 HTTPS 网关。可保留路径前缀，缺少 `/v1` 时自动补齐。不要加 `/responses`、查询参数或凭据 |
| `api_key` | 使用个人文件时设为 `null`。其他配置填写网关密钥正文，省去 `Bearer ` 前缀 |
| `api_key_source` | `ppaibb_personal` 使 ppaibb 的 GPT 角色读取仓库外的 `~/.config/auto-chip/ppaibb-api-key`。不能同时填写密钥正文 |
| `model` | 可选。省略或填 `null` 时由框架指定 `gpt-6.3-astra`。要切换模型，可添加 `"model": "gpt-5.4"`，填写网关支持的实际 ID |
| `reviewer_models` | 严格三模型模式必填，按评审席位排列的三个不同规范模型 ID。需要支持模型身份核验的 Fastone 宿主代理 |
| `reviewer_api_key_env` | 可选。为 ppaibb 的 Gemini 评审绑定 `GEMINI_API_KEY`，未设置时读取宿主个人密钥文件 |
| `response_model_prefix` | 可选。仅当网关给响应模型 ID 固定增加命名空间时填写，详见[身份核验](docs/reviewer-routing.md)。默认精确匹配请求 ID |
| `response_model_prefixes` | 可选。按请求模型 ID 单独设置响应前缀，与统一前缀二选一 |

Fastone 新建 Block 时可给 `init` 加上 [`--cli-profile ppaibb-gemini`](docs/reviewer-routing.md)。设计方案、验证方案和结果评审的第三席使用 `gemini-4-neon`，前两席使用 Astra 和 Sol。前两席和普通角色读取 `~/.config/auto-chip/ppaibb-api-key`。Gemini 评审通过 Chat Completions 接口工作，优先使用宿主变量 `GEMINI_API_KEY`，未设置时读取 `~/.config/auto-chip/gemini-api-key`。两个文件均保存在仓库外，权限为 `0600` 或 `0400`。

框架会启动 `codex exec`，配置 Responses 接口、角色会话、沙箱、超时和提交格式。无需安装 `aicli`、运行 `aicli init` 或改动 `agents.yaml` 的认证设置。容器内仍需有 Linux 版 Codex CLI。运行真实项目还要配好镜像、受控网络和 EDA 环境。

**从旧项目升级**时可用下面的命令创建缺失的配置文件，再填写上述字段。已有文件会保留。

```sh
file=blocks/dma_demo/config/cli.json
test -e "$file" || install -m 600 framework/config-templates/cli.json.example "$file"
```

**凭据保护。** `cli.json` 在宿主机上以明文保存，须由当前用户持有且只允许本人访问。共享仓库只保留[无密钥的模板](framework/config-templates/)。本项目的 `.gitignore` 已排除实际配置文件。不要把它用作 SPEC、放进容器镜像、复制到其他仓库或发到聊天里。框架不把密钥写进基线快照、启动参数、作业签名或交付配置。

**优先级。** 填好的 `cli.json` 指定网关、凭据来源和模型。填写不完整、权限过宽或 CLI 不支持会报错。仅在文件缺失或保留初始空模板时，框架沿用 `agents.yaml` 的原有认证方式，见 [4.4 节](#44-agentsyaml-专有字段)。

`doctor` 只进行静态检查，不请求网关。密钥有效期、网关可达性和模型权限还需通过真实任务验证。

#### 批量配置部署环境

下列示例只修改 5 份部署配置，保留用户的 `cli.json`。在部署环境中设置镜像和网络参数。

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
python3 - <<'PY'
import json
import os
from pathlib import Path

config = Path('blocks/dma_demo/config')
def update(name, edit):
    path = config / (name + '.yaml')
    data = json.loads(path.read_text())
    edit(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')

update('project', lambda d: d.update(max_agent_calls=200, max_storage_bytes=20 * 1024**3))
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

下面的命令校验 5 份部署配置的 JSON 语法。`cli.json` 由下一步的 `doctor` 检查。

```sh
python3 - <<'PY'
import json
from pathlib import Path
for path in sorted(Path('blocks/dma_demo/config').glob('*.yaml')):
    json.loads(path.read_text())
    print('JSON OK:', path)
PY
```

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

### 2.9 第 9 步：连续推进设计、验证与评审

确认状态为 `READY` 后，可先运行到阶段 2 结束，检查两份方案后再启动实现。

```sh
python3 framework/harness.py run --block blocks/dma_demo --until-stage 2 --max-steps 100
python3 framework/harness.py status --block blocks/dma_demo
```

`--until-stage 2` 只对这一次命令生效。若用尽步数时 `2.6` 尚未完成，继续运行上面的命令。确认 `2.6` 为 `DONE` 后，去掉阶段限制即可推进实现与验证。

```sh
python3 framework/harness.py run --block blocks/dma_demo --max-steps 100
```

**方案修改与评审**

1. 设计和验证可以同时修改。框架在同一基线下沿用各自的作者会话，提供本侧上一版完整稿和可编辑副本。作者只改受影响的章节，提交完整文件。
2. 收齐本轮的完整稿后再对齐功能与接口。单侧返修时，另一侧沿用最近的完整稿。若设计重新组合了功能，即使端口不变，验证也要核对组合场景并按需更新方案和验收矩阵。
3. `2.3.judge` 独立读取双方材料，发现遗漏就发回对应侧。对齐后首轮两组都评。复评时，只有本侧材料、共享功能和接口仍匹配有效的通过记录，且判断 Agent 确认不受影响，才可沿用该组结论。
4. `2.4`、`2.5` 可并行评审，各组三人独立投票。复评时每组收到本侧完整材料和自该组上次送审以来的累计差异。先收到修改意见的一侧可先改。`AWAITING_PEER` 表示还在等待另一组结论，下一轮对齐仍要等双方交齐。
5. 两组结论都有效后，`2.6` 对照全部原始输入进行一致性检查。偏差发回 `2.1`、`2.2` 或双方。需要改变 SPEC 时等待用户决定，见第 5.4 节。

**实现修复。** `3.1` 与 `3.2` 可并行，`3.5` 的三位评审员也可同时审阅同一版材料。调度器收齐独立提交后，逐项核对事实与归因。若有争议，先复核再派发。例如 `3.5` 确认两项 RTL 问题和一项验证问题后，`3.1` 一次收到两项，`3.2` 只收到本侧一项。两侧提交完整快照后统一构建、自检、回归和复评。三个问题各计一次修复，分别核对进展与关闭依据。

`--max-steps` 按任务计数，三位评审员各占一步，汇总裁决另占一步。省略该参数或设为 `1` 时只跑一个任务。连续运行时，`config/workflow.yaml` 中的 `max_parallel_agents` 限制同时运行的 Agent 数量。

根据 `status` 返回的状态决定下一步：

| 返回状态 | 下一步怎么做 |
| --- | --- |
| `READY` | 检查是否已到 `--until-stage` 指定的阶段或步数上限，按目标继续 `run`，无需重新初始化 |
| `NEEDS_HUMAN` | 遇到需要人工拍板或修环境的问题，按 [第 5 章](#5-人工介入与故障排查) 处理后先 `resume` 再 `run` |
| `PAUSED` | 之前触发了暂停，先 `resume` 再 `run` |
| `COMPLETE` | 流程全部跑完，去第 10 步查看验收结果 |

<a id="monitor"></a>
#### 打开执行监控网页

在能读取 Block 目录的机器上另开终端，从仓库根目录启动服务。只需 Python 3.9+，端口可改，默认 8765。

```sh
python3 monitor/server.py --block blocks/dma_demo --port 8088
```

打开 [http://127.0.0.1:8088/](http://127.0.0.1:8088/)。每个服务查看一个 Block。可以在 `init` 后启动，按 Ctrl+C 关闭网页服务不会中断调度。要看第 2.11 节的模拟结果，将路径换成 `blocks/demo_synthetic`。

- 执行时前台页面每秒刷新，其他时候约每 3 秒刷新。新版流程显示 14 步，旧版检查点保留 12 步。返工时进度可能回退，流程结束后单独显示验收结论。
- 第二阶段先收齐两份方案，2.3 卡片依次显示验证提需、设计回应、验证确认。独立判断位于 2.3 出口，卡片显示调度器最终确定的评审范围。2.4 与 2.5 并排显示，复用批准的组计入完成进度，蓝色虚线表示该组沿用已核对的原票。复用不会产生本轮评审调用。
- 两组结论有效后进入 2.6 全量一致性检查。终检通过且停在阶段边界时显示「方案已冻结 · 待继续」。需要用户决定是否修改 SPEC 时，页面标明暂停原因，处理方式见第 5 章。
- 蓝色波形表示正在处理，紫色跳点表示思考，绿色对勾表示完成。金色光点沿流程线表示任务交接，流向右侧时表示发布了新文件。点评审节点可以看各个在执行席位的状态。
- 紫色虚线从对齐、独立判断、评审或终检指向退回的步骤。出现回路后，流程图顶部显示轮次和本轮实际走过的路径。用左右箭头切换轮次，点「回放路径」逐步点亮卡片。回放时进度和文件保持当前版本，悬停卡片可查看所选轮次的路径。
- 回路依据裁决和目标任务的启动事件识别。同批退回两侧记为一轮，未启动的决定不画线。复核和追加种子显示为自环，人工回退需要原等待检查点可读。这里的轮次统计回退过程，各问题的整改次数由调度器单独计算。「已复评」表示再次作出裁决，仍可能继续返工。
- 每张卡片第二行显示本轮进度。方案阶段显示材料、需求和评审收件数，工程阶段显示文件和自检数。3.4 的“已测”按验收矩阵中的必测检查点去重统计，失败也算已测。点开卡片可查看通过数。功能覆盖率和代码覆盖率来自覆盖率工具，缺数据时显示 `—`。
- 多配置、多种子运行中，“上报”统计各组合的检查记录。一个检查点在全部组合都有结果才算已测。覆盖率取各目标和组合中的最低值。追加种子时先显示增量，结束后显示合并结果。
- 执行中的数量仅供观察。监控读取当前尝试的工具结果和 VCS 日志里完整的 `HARNESS_CHECK` 行。每次每步最多采样前 128 个组合、共 4 MiB，大日志仅读取开头和末尾。工具尚未写出、日志缓冲或超出采样范围时，进度可能滞后。结束后改用完整检查点中的执行报告。
- Fastone 上只按本次作业状态和 CLI 输出中已写完的事件类型细分活动。只有明确的推理开始事件才会显示“思考中”，缺少事件时显示“处理中”。页面不返回 Agent 日志、推理内容或工具参数。交接动效依据检查点变化，不能用来判断网络请求何时发出。
- 运行完成的合成示例可以点击“播放动效”，或在网址后加 `?replay=1` 自动播放。对包含修复的合成示例，加 `?replay=loop` 可直接从首次退回前的结果评审开始。演示按预设节奏展示各类活动，真实 Block 不提供模拟播放。
- 将鼠标悬停在卡片上，或用 Tab 键聚焦，可查看当前步骤的职责、运行摘要和关键文件。摘要随进度更新，移开鼠标或按 Esc 收起。
- 点击顶部 [Agent 交互](http://127.0.0.1:8088/#agents) 查看交接时间线，也可点流程卡片后选「查看交互」。按收发阶段、评审或反馈筛选，点记录查看各方提供的材料、任务摘要和需提交的成果。右侧「+N」表示还有 N 个来源，评审席位使用相同材料时合并显示。新记录到达时保留手动选中的交接。
- 交接按任务启动时间排列。服务核对本次任务包与启动检查点，用材料名和版本匹配当时的提供方。记录反映调度器下发的授权材料，不能证明 Agent 何时读取。只展示可公开给监控人员的材料名、受控反馈摘要和裁决结果。历史文件保留名称，带箭头的当前版本可预览。缺失或无法核实的任务包会提示并略过。合成示例可以用 `?replay=loop#agents` 查看返工时的交接。
- 点击顶部 [用量与耗时](http://127.0.0.1:8088/#metrics) 查看本次运行的 Token 总量、各模型的输入与输出、调用次数和占比。两组评审的重叠时间按两组实际调度区间的交集计算。评估整体提速还需比较相同任务的总耗时。悬停流程卡片也能看到该步骤的累计用量和耗时。展开时间轴中的步骤，可查看每轮任务、评审席位、模型、起止时间和作业耗时。
- Token 按网关上报的输入和输出累计，通常在作业结束后更新。同一作业的副本只计一次，返工和重试分别计入。缺失值显示为 `—`，`≥` 表示只统计到部分用量。模型身份无法核实时单独归类。直连 CLI 的单次自报值只在步骤详情中供参考，不计入总量。
- 总历时从运行启动算起，包含等待。暂停、等待人工或分步停止时，计时停在最近检查点，恢复后计入中间间隔。2.6 冻结后单列第二阶段历时，从本版输入首次启动 2.1 或 2.2 算到终检通过，包含返修和等待。表内执行耗时按调度记录合并重叠区间，含同批任务等待收件的时间。单个作业的起止时间由执行环境记录，两者可能不同。
- 点流程节点筛选右侧文件，点文件预览方案、RTL、验证代码、报告或交付清单。只展示当前轮已发布的选定文本，单份预览最多 256 KiB。原始日志、波形、私有配置和工作区不通过网页提供。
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

网页服务独立放在 `monitor/`，不会改变 `framework/` 的版本哈希。已有部署可以单独复制该目录。运行监控测试用 `python3 -B -m unittest discover -s monitor -v`。

### 2.10 第 10 步：查看报告、代码与最终交付包

从 `status` 获取 `run_id`，主要成果都在这里：

| 想看什么 | 文件位置（相对工程根目录） |
| --- | --- |
| **最终验收结论（机器可读）** | `blocks/dma_demo/delivery/<run_id>/acceptance.json`（重点看 `acceptance_status`） |
| **Block 验收报告（人读）** | `blocks/dma_demo/delivery/<run_id>/Block验收报告.md` |
| **完整冻结交付包与复现入口** | `blocks/dma_demo/delivery/<run_id>/` |
| 方案、接口约定、执行与覆盖率、修复记录 | `blocks/dma_demo/runs/<run_id>/documents/` |
| 对齐、评审范围和一致性检查记录 | `blocks/dma_demo/runs/<run_id>/interface/` 下的 `alignment.json`、`plan-judge.json`、`plan-audit.json` |
| 正式设计与验证工程代码 | `blocks/dma_demo/runs/<run_id>/engineering/` |
| 三人评审原始打分与投票记录 | `blocks/dma_demo/runs/<run_id>/reviews/` |
| 工具日志、波形与冻结证据 | `blocks/dma_demo/runs/<run_id>/evidence/` |

再次提醒：`COMPLETE` 不等于芯片达标，务必核对 `acceptance.json` 的 `acceptance_status` 以及验收报告里的遗留问题、覆盖率与输入范围。

做下一个 Block 时，只需换新的 `--block` 和 `--name`，重复 2.2～2.10 步即可继续复用同一份 `framework/`。

### 2.11 无环境体验：跑一次本地模拟演示

如果手头还没有容器、大模型账号或商业 EDA 工具，可以先用框架自带的合成后端在本地完整走一遍控制流程。

**1. 跑框架单元测试（确认本地环境正常）**：

```sh
python3 --version
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s framework/tests -v
```

看到 `OK` 即表示调度、隔离参数、证据冻结与恢复逻辑的单元测试全部通过。

**2. 运行本地合成 Demo（模拟“回归失败 → 设计侧自动修复 → 再次回归 → 交付”）**：

下面脚本会创建 `blocks/demo_synthetic/`（若目录已存在会拒绝覆盖，再跑时可换新路径）：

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
from core.controller import Controller
from core.artifacts import read_json, write_json, lock
from test_harness import SyntheticBackend

block = Path(os.environ.get('HARNESS_DEMO_BLOCK', str(root / 'blocks/demo_synthetic'))).resolve()
if block.exists():
    raise SystemExit('Demo 目录已存在，请使用新目录：' + str(block))
backend = SyntheticBackend(fail_rounds=1)
with lock(block):
    controller = Controller(block, framework, backend.agent, backend.eda)
    controller.initialize('demo_synthetic')
    (block / 'DEMO_ONLY.txt').write_text('仅为合成控制流程演示；所有电路、评审和覆盖率结果均非真实验证。\n')
    inputs = {
        'BlockSPEC.md': 'SPEC-001：合成控制流程示例；代码覆盖率门槛90%，功能覆盖率95%；正反例及端到端错误注入自检。此文不代表实际电路。',
    }
    for name, text in inputs.items():
        (block / 'inputs' / name).write_text('# ' + Path(name).stem + '\n\n' + text + '\n')
    project = read_json(block / 'config/project.yaml')
    project.update(max_agent_calls=200, max_storage_bytes=128 * 1024 * 1024)
    write_json(block / 'config/project.yaml', project)
    summary = controller.run(max_steps=100)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    assert summary['status'] == 'COMPLETE', summary
    assert controller.state['tasks']['3.1']['attempt'] == 2
    assert backend.regressions == 2
    print('DEMO_ONLY：一次失败 → 同侧修复 → 两次回归 → 正常交付')
    print('输出目录：', controller.run_dir)
    print('交付目录：', block / 'delivery' / summary['run_id'])
PY
# DEMO_SYNTHETIC_END
```

**运行后可以观察这些产物**：
- 用正式 CLI 只读查看状态：`python3 framework/harness.py status --block blocks/demo_synthetic`
- `state/state.json`：四个阶段的任务状态，以及 `3.1`（设计实现）尝试了 2 次（`attempt: 2`）；
- `runs/<run_id>/documents/设计修复记录.md`：一次自动修复记录；
- `runs/<run_id>/reviews/` 与 `evidence/`：两轮模拟回归证据与评审投票记录；
- `delivery/<run_id>/Block验收报告.md` 与 `DEMO_ONLY.txt`：演示交付包（明确标记为模拟数据，切勿用于真实项目）。

> 生产 CLI 没有 `--mock` 开关；合成后端仅在上面的 Python 演示脚本中注入，不要对未跑完的 Demo 执行生产 `run`。

---

## 3. 日常命令与状态速查

### 3.1 执行前提

所有命令都在包含 `framework/` 和 `blocks/` 的工程根目录执行，要求 Python 3.9+。同一模块的所有命令，`--block` 必须始终指向同一个目录。

### 3.2 八个常用命令

| 命令 | 干什么用 | 常用写法 |
| --- | --- | --- |
| `init` | 新建模块目录、私有 `cli.json`、5 份部署配置和 `BlockSPEC.md` 占位（已有目录不覆盖） | `python3 framework/harness.py init --block blocks/dma_demo --name dma_demo` |
| `doctor` | 静态检查配置格式、必填项、容器环境和输入文档状态 | `python3 framework/harness.py doctor --block blocks/dma_demo` |
| `isolation-probe` | 实际拉起容器探测读写隔离边界（`--target` 可选 `agent` / `eda` / `both`） | `python3 framework/harness.py isolation-probe --block blocks/dma_demo --target both` |
| `run` | 从当前状态继续推进，默认只跑 1 个内部任务 | `python3 framework/harness.py run --block blocks/dma_demo --max-steps 1` |
| `run --max-steps N` | 在预算内连续推进最多 N 个任务（每位评审员也算 1 个任务） | `python3 framework/harness.py run --block blocks/dma_demo --max-steps 100` |
| `run --until-stage N` | 在阶段 `1` 或 `2` 通过后返回，仍受单次步数上限约束 | `python3 framework/harness.py run --block blocks/dma_demo --until-stage 2 --max-steps 100` |
| `status` | 只读查看当前 `run_id`、全局状态、各步骤进度、问题计数和验收结论 | `python3 framework/harness.py status --block blocks/dma_demo` |
| `pause` | 等当前一批任务结束并保存结果后暂停，不强杀工具 | `python3 framework/harness.py pause --block blocks/dma_demo` |
| `resume` | 解除暂停或提交人工处理决定，把状态切回 `READY`（不会自动启动 `run`） | `python3 framework/harness.py resume --block blocks/dma_demo` |
| `archive` | 预览已完成运行中可清理的 EDA 临时工作目录 | `python3 framework/harness.py archive --block blocks/dma_demo` |
| `archive --apply` | 正式清理上述 EDA 临时目录，保留所有正式证据、历史对象和交付包 | `python3 framework/harness.py archive --block blocks/dma_demo --apply` |

### 3.3 `resume` 的常用参数

| 参数 | 作用 | 什么时候用 |
| --- | --- | --- |
| `--resolution '说明'` | 记录人工处理原因与依据（写进审计历史） | 处于 `NEEDS_HUMAN`、指定路由或追加修复次数时**必填** |
| `--accept-changes` | 承认输入文档、配置或框架代码已修改，锁定新基线 | 修改了 `inputs/`、`config/` 或 `framework/` 后使用；当前版本会从阶段 1 重新检查，但保留旧问题计数和历史 |
| `--retry` | 给当前卡住的任务开新尝试。同批多席执行失败时重试这些席位，卡在汇总裁决时重跑整组评审 | Agent 认证、超时或格式问题已修好时用。**不会重跑 EDA 仿真** |
| `--route replan-design` | 退回 `2.1` 修改设计方案 | 设计方案有缺陷 |
| `--route replan-verification` | 退回 `2.2` 修改验证方案和验收矩阵 | 验证方案有缺陷 |
| `--route replan-both` | 退回 `2.1` 和 `2.2`，收齐改稿后重新对齐 | 双方都需要修订 |
| `--route replan-interface` | 从 `2.3.request` 重新对齐功能与接口 | 功能组合、观测信号或采样约定有问题 |
| `--route retest` | 退回 `3.3`（编译自检），随后按结果跑 `3.4`（回归）和 `3.5`（结果评审） | EDA 许可证、构建环境或证据采集恢复后重跑工具 |
| `--route repair-design` | 退回 `3.1`（设计实现）做设计修复 | 仅可在 `3.5`（结果评审）等待点使用 |
| `--route repair-verification` | 退回 `3.2`（验证实现）做验证修复 | 仅可在 `3.5`（结果评审）等待点使用 |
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

1. **文件位置**：`blocks/<模块名>/config/` 包含本地 `cli.json` 和 5 份部署配置，初始内容来自 `framework/config-templates/`。
2. **语法严格**：扩展名是 `.yaml`，但内容必须是**严格 JSON**（不能写注释、不能用 YAML 缩进、不能有尾随逗号），出现未知字段会被 `config.schema.json` 拒绝。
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

使用 [`cli.json`](#agent-auth) 时，下面的认证、模型和可执行文件字段均由框架管理。只需配置部署环境、超时和角色。下表同时说明未启用 `cli.json` 时的兼容行为。

旧项目可继续使用专用 `auth_file`，或通过 `auth_mode="api_key"` 读取环境变量。`auth_mode="aicli"` 仅兼容旧的凭据读取方式，按网关匹配宿主机 `~/.cshrc` 中的初始化区块，找不到区块时才检查 `ANTHROPIC_BASE_URL` 和配对的 Token 或 API Key。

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
| `role_files` | 7 类可配置角色的路径映射 | 对应 `input_check`、`design_plan`、`verification_plan`、`design_impl`、`verification_impl`、`plan_reviewer`、`result_reviewer`，路径相对 `framework/`。另有 `plan_judge` 与 `plan_auditor` 固定使用内置角色文件 |

> **文件模式的认证刷新提醒**　专用认证文件首次复制到角色会话目录（`workspaces/<role>/session*/auth.json`）后会保留。更换宿主机认证内容时不会自动覆盖已有会话副本，更新方式见 [5.3 节](#53-容器异常与认证失效排查方法)。

### 4.5 `tools.yaml` 专有字段与工具适配接口

| 参数 | 说明 |
| --- | --- |
| `environment` | 传给 EDA 容器的环境变量字典（如许可证服务器地址），模板默认为空对象 `{}` |
| `tools.<name>.enabled` | 是否启用该工具；验收所需的必要工具未启用时无法通过 |
| `tools.<name>.command` | 调用适配器的参数数组（`argv` 列表，**不是**一整条 shell 命令字符串） |
| `tools.<name>.timeout_seconds` | 单个工具执行的超时秒数（正整数） |

- **4 个基础工具**：`build`（编译）、`verification_selftest`（验证自检）、`simulate`（仿真）、`coverage`（覆盖率）。
- **4 个扩展检查工具**（默认关闭）：`check_lint`、`check_cdc`、`check_formal`、`check_synthesis`。它们是可选工具能力，没有增加额外流程阶段；最终回归必须跑哪些工具，以已评审验证方案里的验收矩阵为准。

单个工具的配置示例（使用内置 VCS 适配器）：

```json
{
  "enabled": true,
  "command": ["python3", "/adapters/vcs_adapter.py", "--tool", "simulate", "--job", "{job}", "--result", "{result}"],
  "timeout_seconds": 1800
}
```

命令数组中仅支持 4 个占位符：`{source}`（`/source`）、`{work}`（`/work`）、`{job}`（`/job/job.json`）、`{result}`（`/work/result.json`）；适配器也可以直接读取环境变量 `HARNESS_SOURCE`、`HARNESS_JOB`、`HARNESS_RESULT`。完整的适配器开发与结果格式规范见 [工程实现说明书 · 第 6 章](IMPLEMENTATION.md#6-eda-执行与工具适配合同)。

### 4.6 `workflow.yaml`：评审与止损规则

| 参数 | 当前值 | 说明 |
| --- | --- | --- |
| `reviewers` | `3` | 每组独立评审员人数 |
| `minimum_score` | `5` | 有效票最低分（3 维度各 0～2 分，总分 ≥ 5 且无 0 分） |
| `majority` | `2` | 形成有效多数所需的最少一致有效票数 |
| `max_supplement_rounds` | `1` | 结论不明确时最多允许定向补证 1 轮，仍无结论则转人工 |
| `stagnant_repair_limit` | `2` | 同一问题连续 2 次修复没有目标进展时停止 |
| `total_repair_limit` | `3` | 同一问题累计 3 次修复仍未解决时停止 |
| `max_auto_steps` | `100` | 每次 `run` 的自动任务数上限（与命令行 `--max-steps` 取较小值） |
| `max_parallel_agents` | `3` | 新建 Block 的 Agent 并发上限，可填整数 `1` 至 `6`。设为 `1` 或沿用缺少该字段的旧配置时串行执行 |

可按需调整 `max_auto_steps` 和 `max_parallel_agents`。并发数与评审人数独立，设为 `1` 仍须收齐三席提交。每个 Agent 任务分别占用调用额度、容器资源和独立工作区。大日志评审时应预留多份输入副本的空间，网关或机器资源有限时可调低并发数。运行中修改配置需要按基线变更流程重新检查。

前 6 项是当前版本锁定的评审与止损规则，修改会被拒绝。想给单个问题多批几次修复机会，请用 `resume --issue ... --extra-repairs ...`，不要改全局配置。

### 4.7 `retention.yaml`：归档与清理策略

| 参数 | 当前值 | 说明 |
| --- | --- | --- |
| `policy` | `"preserve_referenced"` | 保留所有正式产物和被引用的证据 |
| `evidence_days` | `null` | 当前未实现按天数自动清理，保持 `null` |
| `max_bytes` | `null` | 当前未实现按归档容量自动淘汰，保持 `null`（总存储预算请在 `project.yaml` 中设置） |
| `automatic_evidence_deletion` | `false` | 禁止自动删除正式证据 |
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
| 4 | `runs/<run_id>/reviews/<group>-a<attempt>/` | 三位评审员各自的原始打分、依据、少数意见和汇总决策 `decision.json` |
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
| **设计或验证方案有缺陷** | 双方方案、验收矩阵、对应的评审或一致性检查意见 | 按责任范围返修 | `--route replan-design`、`replan-verification` 或 `replan-both` |
| **观测接口有缺陷** | 观测请求、导出约定与接口问题清单 | 从验证请求开始重新对齐 | `--route replan-interface` |
| **Agent 报错退出、认证失败、超时或提交格式不对**（常卡在 `.rN` 评审点） | `state/jobs/agent/` 日志、`task.json`、`submission.json` 与 Schema 报错 | 先修外部环境；若要改超时/镜像/角色说明，属于基线变更 | 未改配置/框架：`--retry`；改了配置/框架：`--accept-changes` |
| **设计或验证代码实现受阻**（已转入 `3.5`） | 本侧实现问题清单、工程清单、修复记录 | 退回对应实现 Agent 修复；需改需求则先改原文 | `--route repair-design` 或 `repair-verification`（可配受控 `--feedback`） |
| **编译、连接、自检或采样语义出错**（卡在 `3.5`） | 构建与接口检查记录、自检记录、编译日志、预期/实际 checker、波形 | 代码错交对应实现侧；接口约定错退回接口；工具适配错修适配器 | 分别用 `repair-design`、`repair-verification`、`replan-interface` 或 `retest` |
| **EDA 许可证、容器或环境临时不可用**（卡在 `3.5`） | `tool-result.json`、`state/jobs/eda/` 日志，确认哪个工具先挂 | 恢复服务或环境，不要篡改失败记录 | 未改配置：`--route retest`（从 `3.3` 重跑）；改了配置：`--accept-changes` |
| **功能 Bug 或覆盖率多次修复仍不达标**（卡在 `3.5`） | 失败复现、波形、覆盖率目标与各轮修复差异 | 定位根因后交对应侧修复（不能把缺失采集当成低覆盖，也不能擅自降门槛） | 有新依据：按 5.4C 追加修复次数；确需调标准：改原文后 `--accept-changes` |
| **评审无有效多数或事实冲突**（卡在 `2.4`/`2.5`/`3.5`） | 三份独立评审提交、无效票原因、少数意见与缺失证据 | 补齐缺失的方案或执行证据，不要靠反复重投碰运气 | 方案问题用 `replan-*`；执行缺证据用 `retest` |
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

- **本地 CLI 配置**。使用 ppaibb 个人文件时，分别更新对应密钥文件。旧配置可直接更新私有 `config/cli.json` 的 `api_key`。新作业将读取新密钥，同一网关仅换密钥无需重建基线。更改 CLI、网关或模型需按基线变更处理。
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

**阶段 2 等待 SPEC 决策时**，先看 `status` 的 `wait.category` 和 `wait.reason`。若类别为 `spec`，决定批准新机制时，先修改原文并同步受影响的必验范围，再按上例接受变更。若决定维持现有要求，例如不增加仲裁机制，可把双方方案都退回修改。

```sh
python3 framework/harness.py resume --block blocks/dma_demo \
  --route replan-both --resolution '维持原 SPEC，不增加仲裁机制，双方按原条款修改'
python3 framework/harness.py run --block blocks/dma_demo --until-stage 2 --max-steps 100
```

只需一侧修改时可选 `replan-design` 或 `replan-verification`，返修范围须覆盖所有仍在等待的方案作者。`--retry` 无法代替 SPEC 决策。若类别为 `input`，必须修改原文。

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

先从 `status` 输出的 `issues` 或 `runs/<run_id>/issues/ledger.json` 找到未关闭的问题 ID。如果需要附带受控反馈，新建一个反馈 JSON（例如 `blocks/dma_demo/manual-feedback.json`）：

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

> 追加次数不会清零旧修复记录，改完仍须重新通过自检、回归和独立评审。另外，当前版本不支持“人工手改 RTL 或验证代码后强行导入跳过流程”；改需求请改 `inputs/` 原文，改实现请走对应的修复流程。

#### 场景 D：保留旧结果，新建目录从头跑一轮

已经 `COMPLETE` 的运行不能再 `resume`，也没有 `reset` 命令。确认需要完整重开一轮时，新建一个 Block 目录，只复制经过确认的输入文档和配置文件（不复制 `state/`、`runs/`、`workspaces/`、`history/`、`delivery/`），旧目录保留追溯：

```sh
python3 framework/harness.py init --block blocks/dma_demo_r2 --name dma_demo_r2
python3 - <<'PY'
import json
import shutil
from pathlib import Path

old = Path('blocks/dma_demo')
new = Path('blocks/dma_demo_r2')
project = json.loads((old / 'config/project.yaml').read_text())
for relative in project['inputs'].values():
    if relative is None:
        continue
    target = new / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(old / relative, target)
for name in ('project', 'agents', 'tools', 'workflow', 'retention'):
    data = json.loads((old / 'config' / (name + '.yaml')).read_text())
    if name == 'project':
        data.update(block_id='dma_demo_r2', framework_version='0.3.0')
    (new / 'config' / (name + '.yaml')).write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
(new / 'restart-note.md').write_text('来源：blocks/dma_demo。请补充原 run_id、重新运行原因及批准依据。\n')
PY
python3 framework/harness.py doctor --block blocks/dma_demo_r2
```

> - 0.1 / 0.2 旧版本的运行请保留原目录，用上面的方法建新目录按 0.3.0 重跑，不要迁移旧状态或沿用旧验收结论。
> - 如果只是同一个未解决的 Bug 达到了修复上限，不要靠建新目录来“清零次数”，请按场景 C 继续在原问题账本上记录人工审批。

---

## 6. 附录：目录结构与正式产物地图

### 6.1 全景图与目录树

下图中，**蓝色**代表人工维护的输入与配置，**橙色**代表隔离工作区，**红色**代表运行输出、交付与历史归档；左列是所有模块共用的框架，右列是单个 Block 独有的数据。

![目录结构与文件地图](docs/assets/directory-map.png)

[打开可缩放 SVG 目录地图](docs/assets/directory-map.svg)

**1. 工程根目录（共享框架 + 文档）**：

```text
harness-project/
├── README.md                         # 工程入口与使用说明（本文）
├── IMPLEMENTATION.md                 # 工程实现说明书
├── docs/assets/                      # 两份说明书使用的 PNG / SVG 图表
│   ├── directory-map.png / .svg
│   ├── execution-flow.png / .svg
│   └── script-calls.png / .svg
├── framework/                        # 所有 Block 共用的核心框架
│   ├── harness.py                    # 唯一 CLI 入口
│   ├── core/                         # 控制器、Agent/EDA 执行器、评审计票、产物存储
│   ├── stages/                       # 四个阶段的编排脚本
│   ├── tools/tool_driver.py          # EDA 容器内工具驱动脚本
│   ├── adapters/                     # 内置 VCS/URG 适配器和工程格式说明
│   ├── containers/                   # Agent / EDA 容器构建参考 Dockerfile
│   ├── config-templates/             # 5 份部署模板和 CLI 配置示例
│   ├── roles/                        # 9 类 Agent 角色说明
│   ├── schemas/                      # 13 份 JSON Schema 校验合同
│   ├── templates/                    # 21 份过程文档模板与 sections.json
│   ├── tests/                        # 单元测试与隔离测试
│   ├── AGENTS.md                     # 给 Agent 看的任务执行约束
│   ├── VERSION / requirements.txt
│   └── file-manifest.json            # 工程文件哈希清单
└── blocks/
    ├── block_template/               # 未配置的参考起点
    └── <block_name>/                 # 每个 Block 独立的运行目录
```

**2. 单个 `blocks/<block_name>/` 内部结构**：

```text
inputs/                                 # [人工维护] 原始输入文档
  BlockSPEC.md                          #   必填（init 自动建占位）
  Block需求.md                          #   可选
  设计约束.md                           #   可选
  验证约束.md                           #   可选
config/                                 # [人工维护] CLI 与部署配置（JSON 语法）
  cli.json                              # 仅保存在本地，不提交到 Git
  project.yaml / agents.yaml / tools.yaml / workflow.yaml / retention.yaml
workspaces/                             # [隔离工作区] 运行现场，不手工拼装正式产物
  <agent_role>/<task_id>-a<attempt>/
    input/                              #   只读授权输入、task.json、角色规则与 Schema
    work/                               #   本任务可写工作区
    outbox/                             #   本任务提交区
  <agent_role>/session*/                #   按角色和认证方式隔离的会话（不进交付包）
  eda/<run_id>/<task_id>-a<attempt>/    #   EDA 输入与工具临时目录
state/                                  # [调度器私有] 严禁手改
  state.json                            #   全局运行状态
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
  reviews/<group>-a<attempt>/           #   三位评审员独立锁定记录与汇总 decision.json
  feedback/<task_or_round>.json         #   过滤后的受控反馈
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
  documents/、interface/、engineering/、evidence/ 等冻结材料
history/                                # [不可变历史库]
  index.json
  objects/sha256/<prefix>/<hash>        #   按内容哈希去重的只读历史对象
  cleanup-<id>.json                     #   显式清理记录
```

日常使用中，你只需要编辑 `inputs/` 和 `config/`，并阅读 `runs/<run_id>/documents/` 与 `delivery/<run_id>/`。容器挂载边界由执行器强制落实，并不依赖目录命名本身。

### 6.2 正式文档与模板去向表

框架内置 21 份过程文档模板和 13 份 JSON Schema。运行时由 Agent 或调度器生成产物并自动校验。

| 生成的正式文档 | 保存位置与用途 |
| --- | --- |
| 共同输入基线、输入问题清单 | `runs/<run_id>/documents/`；记录本轮输入范围、缺项与原文修改点 |
| 详细设计方案、验证方案 | 同上。两组评审结论有效且 `2.6` 通过后，作为阶段 3 实现的依据 |
| 设计方案问题清单、验证方案问题清单、接口对接问题清单 | 同上。按权限独立记录阶段 2 问题及本轮对齐结果 |
| 验证观测接口约定 | 同上；记录双方采样和事件语义约定（机器可读版在 `interface/`） |
| 设计方案评审报告、验证方案评审报告 | 同上；三人独立评分的汇总报告（原始评分在 `reviews/`） |
| 设计实现问题清单、验证实现问题清单 | 同上；记录 `3.1`/`3.2` 遇到的阻塞问题，交 `3.5` 裁决 |
| 设计修复记录、验证修复记录 | 同上；记录每次修复的原因、改动范围、影响与验证证据 |
| 构建与接口检查记录、验证环境自检记录 | 同上；`3.3` 输出的两份检查记录 |
| 执行结果报告、覆盖率报告 | 同上；`3.4` 输出，代码覆盖率与功能覆盖率分开列示并分别验收 |
| 验证结果评分与归因报告、人工介入说明 | 同上；后者仅在需要人工介入时生成 |
| Block 验收报告 | `delivery/<run_id>/Block验收报告.md`（同时在 `runs/<run_id>/documents/` 留存一份） |

文档只保留当前有效正文；历史版本全部通过 `history/` 中的不可变内容对象和检查点完整追溯。
