# 严格验收与独立评估

用一份项目负责人确认的清单规定本轮必须验证的条款、覆盖率和回归组合。框架在方案或报告提交时核对清单，在 3.5 和阶段 4 重新读取执行证据。`init --assured` 固定使用 `classic` 和三模型独立评审。此时不能指定 `--flow collab`。普通新 Block 默认使用 `collab-direct`，双方 Ready 后直接构建。验证通过后对照冻结工程编写设计与验证报告，再做独立功能审查和出口校验。若显式选用 `collab`，在双方 Ready 后和冻结交付前分别进行 [GPT 单席评审](reviewer-routing.md)。执行门槛通过后的独立功能点审查保留，采用独立会话和普通角色模型。需要三模型严格验收时请在初始化时指定 `--assured`。

## 启用

在仓库根目录运行。示例使用一个新目录，避免改动已有工程。

```sh
umask 077
B=blocks/core_status_next
python3 -B framework/harness.py init --block "$B" --name core_status --assured
```

1. 按 [README](../README.md) 放入 `inputs/BlockSPEC.md` 和实际提供的约束，配置路径、镜像、预算、许可和工具。部署配置统一使用 YAML。
2. 在 Block 私有 `config/cli.yaml` 中按原有方式配置 `cli`、`api_base_url`、`api_key`、`model`，另外设置 `reviewer_models`。详细格式见[评审模型与隔离](reviewer-routing.md)。仅 2.4、2.5、3.5 的三席按数组顺序路由。普通角色仍使用 `model`。严格模式要求 Fastone 宿主代理验证网关声明，缺少三种不同的模型 ID 时停止。网关后台的真实映射需单独核实。
3. 生成候选清单，按下节逐条确认后在同一私有目录保存为 `config/scope.yaml`。不要提交私有配置、输入或交付物。

```sh
python3 -B framework/harness.py scope-draft --block "$B" > "$B/config/scope.draft.yaml"
```

   `scope-draft` 默认输出 YAML。旧版脚本可指定 `--format json`。已有 `config/scope.json` 仍可读取，同一 Block 只保留一份正式范围文件。确认后的交接产物仍为 `contracts/approved-scope.json`。

4. 完成确认后，在部署机运行隔离自测和环境检查。确认通过再执行任务。

```sh
python3 -B framework/harness.py isolation-probe --block "$B" --target both
python3 -B framework/harness.py doctor --block "$B"
python3 -B framework/harness.py run --block "$B" --max-steps 1
python3 -B framework/harness.py status --block "$B"
```

`run` 按指定任务数推进。要在 3.4 后追加种子，可临近该步骤时单步推进。模型、镜像、角色或运行环境变化时重做探针。探针不发送模型请求。`doctor` 不验证真实模型可用性或 EDA 签核能力。

`--assured` 会在 `config/project.yaml` 写入以下字段。常规初始化不自动启用这些开关，旧版单模型配置仍可使用。各流程都检查显式 SPEC 漏项、数字门槛和工具异常。逐问题计票适用于 `classic`。历史运行不会据此自动获得严格验收结论。

```yaml
assurance:
  requirements: true
  issue_review: true
  implementation: true
  multi_model: true
  isolation: true
  rtl_checks: []
```

## 阶段 1 确认范围

`scope-draft` 保留输入与附图摘要、候选编号及原文行号。编号仅提供检索线索，可能包含示例、交叉引用、编码名称，也可能遗漏图中的行为。请对照原文核查。下面只展示要编辑的字段，保留草稿原有的 `inputs` 和 `images`。示例数字和检查名称只用于讲解格式。

```yaml
approved_by: 项目负责人标识
requirements:
  - source: spec
    id: SPEC-001
    lines: [3]
    kind: required
    reason: 复位完成后检查 valid
    checks: [RESET]
  - source: spec
    id: SPEC-002
    lines: [4]
    kind: required
    reason: 代码与功能覆盖率条款
    checks: [RESET]
  - source: spec
    id: EX-001
    lines: [8]
    kind: example
    reason: 示例时序，无独立约束
    checks: []
coverage_targets:
  - id: COV-CODE
    kind: code
    config: default
    threshold: 90
    requirement_id: SPEC-002
  - id: COV-FUNC
    kind: functional
    config: default
    threshold: 95
    requirement_id: SPEC-002
regression_matrix:
  - config: default
    seeds: [1, 2]
```

- `kind` 取 `required`、`reference`、`example`、`assumption`、`excluded`。每个来源的候选都要分类。非必验项须写理由并清空 `checks`。无编号正文或附图可补 `LOCAL-...`，给出有效原文行号并在 `reason` 解释定位和判据。必验 ID 全局唯一。
- `checks` 可事先锁定检查器。留空表示由 2.2 建立映射。每个必验条款在验收矩阵中至少有一个检查，2.3 确认接口时不能移除 2.2 的映射。需要调整时回到方案阶段。
- 各配置都要有代码和功能覆盖率目标，门槛以百分数填写。多个配置要明确必跑种子。单配置保留空数组时沿用单次执行，无法追加种子。计划使用增量回归时从第一轮就显式写入矩阵。
- `approved_by` 是宿主侧的确认记录，依赖本地文件权限和组织审批流程。程序不会自行解释所有自然语言条件，也不验证填写人的签名。确认后改动范围、原文或门槛需要重新固定基线。

## 阶段 2 方案与复核

设计侧只收到本侧允许查看的条款编号与行号，验证约束、检查映射和门槛保留在授权范围。方案须逐项列出适用编号。3.1 和 3.2 只按各自的已评审方案进行首次实现，因此方案中要写清端口、时序、采样点、真实判据、检查 ID、种子和执行协议。

三位评审都要完成公共检查并附证据，每人另有一个专项。2.4 分别深查需求、可实现性及边界行为。2.5 深查条款映射、参考判据及负向用例。3.5 深查执行证据、检查器和失败复现，同时核对实现语义。

各组评审员可并行推理。调度器先锁定三份独立提交，再按问题判断事实与归因。未提到某问题不算反对票。单人发现、意见冲突或证据不足会触发针对性复核或补证。复核材料隐藏提出者、原票和推理。一次复核仍无结论转人工。授权范围、材料版本、低分票和硬门槛均单独核对。

**批量修改仍逐项验收。** 每个问题都要有至少两张有效票确认相同事实与责任方。争议解决后，调度器把同一任务应处理的问题汇总成一份受控反馈。若方案或接口也要修改，先回到阶段 2。只涉及实现时，两侧可以并行修复，随后共用一轮构建、自检、回归和复评。账本为每个问题分别记录派发次数、进展与关闭依据。部分问题通过复验时，只关闭已有依据的条目。

## 阶段 3 执行与增量回归

- **3.3** 对照详细设计的“外部接口与时序”表格与 ANSI 顶层端口。表格前三列按名称、方向、十进制位宽填写。VCS 清单把 DUT 顶层列在 `dut_modules` 第一项。当前解析器覆盖简单声明及 `W-1:0` 一类常量位宽，复杂类型需要进一步核实。检查器标记与验证方案的 ID 也要齐全。静态证据写入 `evidence/implementation.json`。复位优先级、时序和比较逻辑由评审结合执行证据判断。
- **3.4** 按[适配器协议](../framework/adapters/README.md)执行每一个配置和种子组合。每个组合须完成全部必需检查及该配置的覆盖目标。多配置用 `config_tops` 选择 TB 顶层。在仿真中读取实际种子，打印 `HARNESS_RUN` 和 `HARNESS_STIMULUS`。同一配置不同种子的输入序列摘要相同会触发证据不足。
- 启用 `requirements` 时，在 `HARNESS_DONE simulate` 前，每个条款和检查的组合各输出一次 `HARNESS_WITNESS SPEC-001 RESET 17` 形式的记录。最后一列是该条款在目标场景实际完成判定的次数，必须大于零。复用检查器时按条款分别统计。VCS 从 `vcs/simulate.log` 读取，自定义适配器须明确仿真日志。触发次数和输入由 TB 记录，仍须核查采样逻辑，禁止用固定计数或种子标签冒充真实观测。
- 在 `assurance.rtl_checks` 按项目列出 `check_lint`、`check_synthesis`、`check_cdc`、`check_rdc` 或 `check_formal`。在 `config/tools.yaml` 同时启用相应适配器，指定命令与时限。必需项要有通过的检查及原始证据。未选项列为未评估。内置 VCS/URG 适配器负责构建、自检、仿真与覆盖，`check_synthesis` 可配置[可选 DC 插件](architecture.md#启用-dc)，需要站点镜像、库、约束和许可。其他检查由部署方提供对应工具和适配器。默认空清单不承诺综合、时序、功耗或面积。
- **3.5** 区分未执行、阻塞、超时、许可、工具、证据无效或不足、编译、实现不一致、行为与覆盖失败。保留原因。许可或证据异常不消耗 RTL 修复次数。工具报错后须核对原因与原始记录。

仅在 3.4 已完成、原证据重算通过、无未决问题、状态为 READY 或 PAUSED 且 3.5 尚未批准时追加新种子。一次可以给同一已有配置追加多个种子。

```sh
python3 -B framework/harness.py add-seeds --block "$B" --config default --seed 3 --seed 4
python3 -B framework/harness.py run --block "$B" --max-steps 1
```

追加只派发新增的仿真和覆盖率作业，合并新旧结果后重做 3.5。检测到依赖、框架或旧证据改变时停止复用。接受基线变化后从阶段 1 重查，保留已申请的种子。新配置、工程变化和已完成交付不适用此增量入口。旧版未决问题缺少逐项记录时，请保留旧运行并用新 Block 开始。

## 阶段 4 交付

冻结后重新读取门槛、证据、实现摘要及种子范围。核对 `delivery/<run_id>/acceptance.json` 的 `acceptance_status`、验收报告和 `manifest.json`。`COMPLETE` 只表示调度结束。严格条款模式另有 `interface/approved-scope.json` 和 `witnesses.json`，后者按组合提供日志位置与实际计数。

## 独立评估

比较不同版本对同一组需求的实现效果时，使用 [RTL8 外部评分器](../benchmarks/rtl8/README.md)。比较专项策略时，用 `harness.py compare --trial` 对照独立回执。以下实验专门检验冻结工程中的测试台。

`framework/benchmark.py` 读取已完成且 PASS 的 `classic` 或 `collab` 冻结 VCS 工程，在 Block 之外创建私有副本。每个组合用验证方 `vcs.json` 的默认配置执行一次功能仿真。有回归矩阵时采用该配置的首个种子，同时检查 `HARNESS_RUN` 和激励采样证据，否则使用清单种子，缺省为 1。检查器、场景、见证和完成标记由同一 VCS 适配器协议核对。报告独立存放，原验收结论保持不变。实验不运行模型、全种子矩阵或 URG。

```sh
python3 -B framework/benchmark.py --block blocks/run_a --out ../assessment --mutations ../mutations.json
python3 -B framework/benchmark.py --block blocks/run_a --block blocks/run_b --block blocks/run_c --out ../assessment
```

首条命令的 `mutations.json` 为数组。下面演示在 `engineering/design/dut.sv` 的唯一位置改坏一处行为。请替换为实际源码片段和矩阵中的条款、检查器。

```json
[
  {"id":"drop-valid","file":"dut.sv","before":"assign valid = ready;","after":"assign valid = 1'b0;","requirement_id":"SPEC-001","checker":"RESET"}
]
```

先跑未改动的对照组。只有完整运行且预期检查器报错才算 `DETECTED`。另列 `SURVIVED`、`WRONG_CHECKER`、`INCONCLUSIVE`。人工识别的等价变异需填写 `equivalent_reason`，标记 `EQUIVALENT` 并从有效样本扣除。编译和执行异常不计检出。查看 `assessment-*/report.json` 及各副本的作业记录。少量变异检出率无法代表全体缺陷的检出概率。

第二条命令需要同一组输入、附图、确认范围、观测事件和采样语义、工具配置下独立生成的三份真实工程，运行号和冻结摘要必须不同。三个 RTL 分别配三套 TB，共九对。生成过程独立性需审计运行来源。分歧须按 SPEC、合法延迟和独立参考分析，不能凭交叉通过数量判责。

`classic` 的 `contracts/observation.json` 固定观测和采样协议。`collab-direct` 与 `collab` 在同一工程内协商设计与验证，未生成此协议时仅支持第一条命令。共享相同的 SPEC 和场景编号不足以证明不同工程的 TB 能互换。单工程的 `report.json` 可通过[监控页](../GUIDE.md#monitor)的 `--benchmark` 查看。

<a id="collab-scenarios"></a>
## 独立 collab 的验收场景和变异

启用评审时，程序先核对文件及版本，`2.criteria` 独立检查条款语义。其 `input_review.sources` 必须逐项列出所有获准的原始文档与附图，`input_review.conclusion` 记录结论。需要修改原文时使用 `resume --accept-changes --resolution` 说明处理原因并重建基线。保留原意时用 `resume --retry --resolution` 说明定位依据，重新进行独立核查。未通过前作者不能启动。

`2.criteria` 在作者开始前为每个必验条款至少定义一个场景。项目可以在 `config/workflow.yaml` 指定必须原样保留的场景。以下示例假定输入的第 12 行确实规定了这一行为。

```yaml
required_scenarios:
  - id: SC-901
    requirement_id: SPEC-001
    source_ref: sources/BlockSPEC.md#L12
    stimulus: 预置非零计数，在清除和有效增量同拍到来后读取
    expected: 完成沿后立即读零，下一次有效增量从零开始
    mutation: true
```

- 场景清单 `contracts/criteria.json` 随基线冻结。验证作者首次 Ready 时提交 `contracts/scenario-map.json`，一一绑定场景和检查、激励行与判定行。修复可更新源码行号，不能换掉检查。正常回归每份 `vcs/simulate.log` 在结束前按场景输出一次 `HARNESS_SCENARIO SC-901 CHK-001 1`。最后一项是真正执行比较的次数，必须为正。条款见证 `HARNESS_WITNESS` 仍按原配置执行。
- GPT 将问题分为必修和建议。P0 和 P1 标记必需的功能与验证义务，P2 是不阻塞的建议。方案中绑定具体场景的 P1 实测疑点保存在 `feedback/probes.json`，返修时继续保留。冻结清单指定 1 到 5 项变异，另加每个实测疑点。独立角色在 `contracts/mutants.json` 只提交单行 RTL 受限表达式替换。调度器使用相同 TB 和首个通过的配置与种子。正常回归仍按全部组合核查场景。无回归矩阵时只绑定命令与种子，报告标记为 `command_seed_only`。
- `evidence/scenarios.json` 记录逐项实测位置，`evidence/mutation.json` 记录各故障的证据和检出检查。只有有效比较失败计为 `KILLED`。全过表示该变异存活（`SURVIVED`），须加强验证或核查等价性。返修保留仍能应用的有效变异，重新执行正常回归和变异。编译错误（`INVALID`）允许重新出题一次，工具异常或证据不全（`ERROR`）暂停核对。失败批次保存在 `batches/`。
- 当前变异执行需要内置 VCS 适配器。退出前须逐点独审并由 GPT 确认检出的确是目标故障。实测标记与有限数量的变异不能证明不存在其他漏测。阶段 4 重算冻结证据，报告中查 `assurance.scenarios_and_mutations`。
