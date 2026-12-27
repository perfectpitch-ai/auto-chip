# 四条专项工作流怎样运行

[选流程](workflows.md) → 看合同 → 放入冻结输入 → 派发就绪步骤 → 收证据 → 再推进。正式 Block 的 `run`、`resume` 和交付路径不变。`case` 是按回执推进的轻量编排器，CLI 本身不会请求模型、启动 DC 或签核。可对接任意符合合同的受信执行器。

## 先看编排

```sh
python3 -B framework/harness.py workflows
python3 -B framework/harness.py workflows --flow collab
python3 -B framework/harness.py workflows --flow ablation
```

`mode=run` 给出正式阶段、依赖和任务。`mode=trial` 是通过 `case` 推进的四条内置专项，均以独立终评结束。它们共用一份输入合同。

| 专项 | 首轮就绪批次，按从左到右推进 | 返修 |
|---|---|---|
| `parallel` | `protocol + boundary + cost` → `submit` → `evaluate` | 不自动返修 |
| `test-first` | `oracle` → `red` → `submit` → `green` → `evaluate` | `red` 失败退回 `oracle`，`green` 失败退回 `submit`，合计最多一次 |
| `critic` | `submit` → `critique` → `evaluate` | 审查失败退回 `submit` 一次 |
| `ablation` | `control` → `change` → `audit` → `sa + sb` → 程序择优 → `evaluate` | 可比性检查失败或无合格候选就停 |

## 一个目录一条流程

同一份来源可以复制到多个独立目录。对照时不能重复指定同一个目录。每个目录只需 `case.yaml` 和声明的输入。专项的最小格式如下，`required` 是独立保留集中已冻结的检查项总数。

```yaml
inputs:
  brief: task.md
  holdout: held-out-manifest.json
targets:
  required: 4
```

```sh
python3 -B framework/harness.py case --flow parallel --case trials/parallel
python3 -B framework/harness.py case --flow critic --case trials/critic
python3 -B framework/harness.py compare --trial parallel=trials/parallel --trial critic=trials/critic
```

`task.md` 记录问题、工程清单、公开测例、可修改范围、评分与预算。`held-out-manifest.json` 固定独立题目、判据和检查项数。清单里引用的外部文件也应有摘要，由执行器取件时校验。编排器直接校验的是输入文件本身的字节。两份任务不同路径但相同内容可以比较。保留集仅交 `evaluate`，其失败不能回灌候选作者。评估任务的 `handoffs.submit` 直接指向被选中、已校验的产物文件，不携带上游评分和返修意见。

### 可选知识与已有工程

需要工具知识时，在 `case.yaml` 顶层加 `plugins: [dc]`、`plugins: [power]` 或 `plugins: [sta]`。可组合选择，名称不能重复。任务根据方法匹配知识，所选包版本参与回执校验和对比。没有选择插件也能运行四条专项。导入知识不会执行工具。

例如，只从已发布 Block 引用一份 SPEC 做多方检查，可用以下配置。输入来源和评估范围应匹配。如果还要交付给作者一组工程文件，请将允许的引用、摘要和任务说明编成 `brief` 清单，由执行器核验和取件。

```yaml
inputs:
  brief: block:spec
  holdout: held-out-manifest.json
targets:
  required: 4
```

```sh
python3 -B framework/harness.py case --flow parallel --case trials/spec-review --block blocks/my_ip
```

支持 `block:spec`、`block:rtl`、`block:tb`、`block:integration` 和 `block:regression`。读取已发布状态，核对检查点与历史对象，记录 run、epoch、基线和所选文件摘要。工程目录在 `handoffs` 中展开为逻辑文件与摘要的映射。使用 `capabilities.artifacts.Store(block).get(sha)` 取得相应字节。Block 中的工作区草稿、会话与凭据不属于该接口。对仍在变化的 Block 应先冻结所需版本。

### 怎样提交一步

1. 执行 `case` 读取 `ready`。每项含步骤、角色、轮次、`basis_hash`、输入摘要、交接引用、动作、方法卡、预期字段、绑定值与应写入的 `receipt` 路径。彼此独立的就绪项可并行。程序节点会自行计算，不接收执行者指定的优胜者。
2. 执行者仅接收自己的任务和授权材料。将真实证据放到该 case 的 `evidence/` 下，建议使用 `evidence/r<轮次>/<步骤>/`。以文件原始字节算 SHA-256，按任务所给路径写 JSON。以下是 `critic` 的 `submit` 回执形状，占位符均需换成实际值。
3. 重跑相同命令即可复核并推进。`WAITING` 表示还有缺失回执，`NEEDS_HUMAN` 表示到达停止条件，`REVIEWED` 表示本流程检查完成。无效或过期回执返回错误，不能跳过。CLI 退出码为 0 时仍要读状态，`NEEDS_HUMAN` 用 2，输入格式错误用 1。

```json
{
  "basis_hash": "<ready 中的本步摘要>",
  "facts": {"artifact": "<候选文件的 SHA-256>"},
  "evidence": {"evidence/r1/submit/candidate.txt": "<候选文件的 SHA-256>"},
  "usage": {"tokens": 800, "seconds": 12.5}
}
```

- `facts` 字段必须齐全且没有额外键。`true` 或 `0` 是要求的结果，合法的失败值会触发返修或转人工。`bool`、`uint`、`positive_int`、`percent` 等是类型和范围，数组为允许的枚举，`=step.field` 从上游精确绑定，实际值在 `bindings`。不接受重复 JSON 字段、非有限数值、越界路径、软硬链接、空证据或过期版本。
- 每步至少一个证据文件。新提交的 `artifact` 摘要必须对应本步附件。大型工程或 SPEF 可提交含文件摘要和取件位置的清单，以清单文件为版本。下游引用上游的版本时不需再附同一大文件。
- `ablation` 的两位测量者都要绑定当前 `candidate` 和相同的公开量表摘要 `public_suite`。执行器核实版本、工况和量测，提交 `eligible` 布尔值和 0–100 的 `score`，高分优先。程序不从文字报告推断工程是否达标。
- 终评的 `candidate` 必须与提交的产物摘要一致，`independent=true`、`passed=required`、`regressions=0` 才能通过。若由程序选出候选，终评收到选中版本的实际文件。判据缺失不能用全部通过代替。
- `trace` 保留程序选择、失败字段、回执引用和度量。`retry` 从指定步骤到本轮末尾重做，之前已成功的前缀保留。新轮次附 `feedback`，路径为 `receipts/r2/…` 等。多次调用读取同一组文件会重建相同结果。换输入、目标、方法、策略或插件后请另建目录，历史回执不能跨版本搬用。
- `usage` 可省略。有记录时同时提供非负整数 tokens 和非负工作秒数。`compare` 只接受同一输入摘要、保留集、目标、Block 来源和插件版本。`calls` 统计被消费的人工或执行器回执，`retries` 是首轮后消费的回执数。它们不等于底层 API 调用数或返修轮数。`seconds` 按执行者累加，不能当作并行墙钟。缺任一步成本时总成本为 `null`。至少两个完全测量且通过的方案才给 `cost_frontier`，如果另一条通过记录的 tokens 和工作秒数均不高，且至少一项更低，当前记录就不在成本前沿。

## 接入外部执行器

在受信宿主程序中用 `framework/` 作为 Python 模块路径。`execute(task)` 接收一份就绪合同，完成自己负责的步骤后返回上面的回执对象。程序会校验并写入对应位置。以下接口示意中的 `execute` 由站点提供，离线实现可参考 [test_cases.py](../framework/tests/test_cases.py)。

```python
from pathlib import Path
from engine import cases

def process_case(execute):
    return cases.drive("parallel", Path("trials/parallel"), execute, workers=3)
```

- `workers` 为 1–6 的有界并发。按 `basis_hash` 对外部提交去重，避免进程在执行后、写回执前中断造成重复消费。已落盘回执恢复时会复核。工作区锁约束遵守接口的写入者，执行器应禁止同名附件覆盖。
- 命令行不接受任意执行命令。`case` 的 `read`、`grant` 和 `handoffs` 是材料分发合同，**不会自动创建安全沙箱**。执行器应隔离文件、历史、会话、日志与凭据，只投递当前角色需要的材料，尤其不得直接给作者挂载整个 case 或保留集。
- 只有逻辑角色名无法证明由不同人、会话或模型执行。同角色多步的会话复用、独立角色冷启动、调用限额、超时和授权由外部执行器负责。自报数值与文件哈希只能支撑核验记录。项目交付仍走正式流程。

## 扩展边界

内置四条专项只维护在 [`_strategies.yaml`](../framework/workflows/_strategies.yaml)。增加 DC 等领域知识时优先使用 `plugins`，无需增加工作流。若将来明确需要新的外部编排，自定义插件仍可提供 `workflows/<id>.yaml`，安装后按 `mode=case` 单独发现。示例与同名冲突检查见[插件测试](../framework/tests/test_extensions.py)。外部包不改变正式流程的验收权限。

[架构、插件与证据](architecture.md) · [判据说明](methods.md) · [选型目录](workflows.md)
