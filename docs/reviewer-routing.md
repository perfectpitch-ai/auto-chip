# 三模型评审与 Agent 隔离自测

三模型独立评审只用于 `classic`。`init --assured` 固定选择该流程。普通新 Block 默认使用 `collab`，设计和验证作者在 `3.sync` 交换消息，执行未过门槛时由 `3.5.debug` 只读分析。执行通过后 `3.5.audit` 用独立的新会话逐点核对 SPEC、两份方案、RTL、TB 和实测证据。`dual` 由验证作者在 `3.5.check` 归因。`hierarchical` 在各子模块和顶层分别执行 `collab` 的独立审查。这三条流程都使用普通角色的 `model`，不分派三模型评审席位。如果配置了 `reviewer_models`，仍需按部署要求通过隔离探针。

## 在 ppaibb 上用 Gemini 做第三席评审

新建 Fastone Block 时可以选用 [ppaibb-gemini 模板](../framework/config-templates/cli.ppaibb-gemini.yaml.example)。省略 `--cli-profile` 会沿用原来的空白模板。需要全套严格验收时，另加 `--assured`。

```sh
python3 framework/harness.py init --block blocks/chip_demo --name chip_demo --flow classic --cli-profile ppaibb-gemini
```

此模板在私有 `config/cli.yaml` 中指定 `api_key_source: ppaibb_personal`，保持 `api_key` 为 `null`。两把密钥分别保存在宿主机仓库外的个人目录 `~/.config/auto-chip/` 下。

- `ppaibb-api-key` 供普通角色、r1 和 r2 使用，仅允许 `https://ppaibb.space/v1` 下的 `openai.` 模型。
- `gemini-api-key` 仅供该网关的 Gemini 评审使用。缺失时不会借用 GPT 密钥。

目录权限设为 `0700`。每个文件只写一行密钥，由当前用户持有，权限为 `0600` 或 `0400`，禁止软链接和硬链接。使用该模板时，不要将密钥写入配置、命令行参数或 Agent 提示词。

若宿主进程已设置 `GEMINI_API_KEY`，框架优先使用该变量。只有未设置时才读取个人文件。显式设置为空或格式无效会报错。更新密钥后下一次检查或派发即生效。

| 角色 | 请求模型 | 要求网关返回的模型 ID | 凭据 |
| --- | --- | --- | --- |
| 普通角色及 r1 | `openai.gpt-6.3-astra` | `global.openai.gpt-6.3-astra` | 个人文件 `ppaibb-api-key` |
| r2 | `openai.gpt-6.2-sol` | `global.openai.gpt-6.2-sol` | 个人文件 `ppaibb-api-key` |
| r3 | `gemini-4-neon` | `gemini-4-neon` | `GEMINI_API_KEY` 或个人密钥文件 |

模板按请求原名核对 Gemini。使用真实材料前，先用无敏感信息的任务确认该账号支持工具调用和结构化提交，并核对评审记录中的实际模型 ID。若收到 `model_not_found`，请核对该密钥所属分组和获准的模型 ID。身份不符时该席位暂停，不会自动改用其他模型或凭据。

已有 Block 不要重新初始化。旧版内联 `api_key` 仍可用。若迁移到个人文件，先确认文件可读，将 `api_key` 改为 `null`，再设置 `api_key_source`。确认使用同一网关后，按模板更新 `reviewer_models`、`reviewer_api_key_env` 和 `response_model_prefixes`，移除原有的统一 `response_model_prefix`。修改前先结束或暂停已有运行，再按基线变更流程重新做隔离自测和复查。

- `reviewer_api_key_env` 按评审请求模型 ID 绑定密钥变量。目前仅允许 `https://ppaibb.space/v1` 上的 `gemini-4-neon` 评审使用 `GEMINI_API_KEY`。变量名进入基线，值仅在宿主检查和派发时读取。缺失时 `doctor` 会报告错误，直接派发该席位也会失败。其他角色仍用原凭据。
- `response_model_prefixes` 按完整请求 ID 指定固定前缀。未列出的模型须原名返回。只允许填写已配置的模型，不能同时使用统一的 `response_model_prefix`。三个席位的预期响应 ID 也必须互异。
- 要换成其他同网关模型，可修改对应的 `reviewer_models` 项，并同步移除旧模型的前缀和独立凭据绑定。使用个人 GPT 文件时，其他供应商的模型须有单独获准的凭据绑定。

## 启用范围

旧 Block 可继续使用 `config/cli.json`。切换为 YAML 时只保留 `config/cli.yaml`。需要三模型时，在私有 `config/cli.yaml` 的既有 Codex 网关配置中添加 `reviewer_models`。以下只是新增字段的示例，三个名称均为占位符。

```yaml
reviewer_models:
  - vendor-a/model-1
  - vendor-b/model-2
  - vendor-c/model-3
```

- 由部署方核实三种模型的规范 ID、网关的模型映射、源码传输与留存授权、预算和网关协议兼容性。不要在字段中填凭据或任意参数。保留 `cli.yaml` 的 0600 权限，禁止提交该文件。
- 原 `model` 继续用于输入检查、方案、接口、实现和修复。2.4、2.5、3.5 的 `r1`、`r2`、`r3` 分别绑定上述数组的三项。复核或重试沿用相同评审位。所有角色仍用一个 Codex 启动器和现有 HTTPS 网关。
- `config/workflow.yaml` 中的 `max_parallel_agents` 控制并发数，模型绑定只看席位编号，与启动或完成顺序无关。单模型配置也可以并行运行三个独立会话。严格三模型配置即使串行运行，也须核对三个不同的模型身份。
- 配置此字段就会启用严格身份检查及隔离证明。多于或少于三项、空值、重复 ID（含大小写差异）均拒绝。仅更新密钥可沿用既有基线，模型或网关变更须重新核对配置与证明。
- 若在 `config/project.yaml` 的 `assurance` 对象中将 `multi_model` 设为 `true`，须选择 `classic` 并配齐三种评审模型。仅需隔离检查时，将 `isolation` 设为 `true` 即可。
- 严格三模型目前需要 Fastone 的 Singularity 宿主代理。Docker 和 Podman 直连模式没有可信的宿主响应记录，保留其单模型入口。启用严格三模型时禁止自动回退到直连或单模型。

## 模型身份与异常处理

若网关的请求 ID 和响应 ID 只相差已核实的固定命名空间，可在私有 `config/cli.yaml` 额外设置 `response_model_prefix: global.`。例如请求 `vendor/model-a` 时必须收到 `global.vendor/model-a`。该前缀只允许一个由字母、数字、下划线或连字符组成的名称及一个末尾分隔符（点、斜线或冒号）。前缀进入基线和隔离指纹，修改后必须重新核验。省略时请求 ID 和响应 ID 须完全一致。运行时不会根据响应自动猜测前缀。审计记录保留请求值、预期响应值和实收值。

Fastone 代理检查每一次请求的 `model`。模型身份取自 HTTPS 网关的原始响应，按席位使用以下协议。

- 常规席位走 Responses 接口。代理从 JSON 响应或 SSE 的 `response.completed` 读取模型，每次请求须收到唯一一份状态为 `completed` 的响应。
- `https://ppaibb.space/v1` 的 `gemini-4-neon` 评审走 Chat Completions。代理将 Codex 请求中的消息、所需提交格式、可用终端工具及其调用历史转为 Chat 格式。每次上游请求须返回唯一一条正常结束的消息或完整工具调用。代理先检查原始模型和用量，再向容器返回 Codex 事件。审计来源为 `gateway_https_chat_completions`，用量来自 `prompt_tokens` 和 `completion_tokens`。最终 JSON 仍由框架检查结构、证据、来源和有效票。此路径只向模型提供终端工具，不提供专用图片查看工具。大型工程及依赖附图的评审需另行验证。

网关返回的 `model` 必须等于该席位预先固定的完整响应 ID。网关若提供 `OpenAI-Model` 响应头，应与正文一致。多个调用的实际模型与可选的 `model_version` 必须保持一致。各席位的模型 ID 还须互异。严格模式会拒绝只有 CLI 日志、自报模型、模型别名被改写、上游失败、缺失终止事件或响应身份冲突的评审。

**这些记录能核对网关报告的身份。** 若网关只是回显请求别名、隐藏路由或把多个别名映射到同一后端，响应本身无法证明实际后端独立。部署方需要核对网关的真实映射和版本记录，缺少依据时不得宣称完成了三个独立后端的实测。探针和 `doctor` 均不请求模型，也不验证账号权限或模型可用性。

`state/jobs/agent/` 中保存私有作业记录。评审的 `model_audit` 随独立提交和评审报告保存，包含请求与响应模型、版本、请求数、完成数、状态、耗时和隔离证明摘要等。仅当上游每次都明示相应字段时才累计输入和输出用量及 `usage.cost_usd`。无法取得的计量值记录为 `null`，不据此估价。`confirmed` 表示本次作业的网关身份核对成功，评审内容与有效票还由后续规则判断。单模型直连时标为 `unverified`。

评审模型不可用或身份不一致时，调度器保存同批成功席位的独立记录并暂停评审。任务保留 `model_audit` 和等待原因，失败席位没有有效票。修复网关或权限后，使用 `resume --resolution ... --retry` 重试同批失败席位。修改模型等基线内容时，按基线更新流程重新探测、复查。

## 运行隔离自测

在部署环境填写好现有容器配置，运行以下命令。将路径换成实际 Block 路径。

```sh
python3 framework/harness.py isolation-probe --block blocks/example --target agent
python3 framework/harness.py doctor --block blocks/example
```

探针连续启动两个无凭据、无模型调用的角色，使用各自的 `/input`、`/work`、`/outbox` 和 `/codex`。每个角色读取本侧标记并尝试改写只读输入。探针检查其他角色目录、历史会话、日志、宿主临时文件、上一角色留下的临时标记、宿主环境变量及容器管理 socket。宿主核对本侧写入的标记和作业输出。若模拟越界可以读到标记、输入能够改写、任一正向标记缺失或作业异常，证明无效。

`state/probes/agent/latest.json` 指向最近一次尝试。每次自测的作业、输出、标记和 `receipt.json` 保存在独立子目录。失败或中断的复测会使旧 PASS 失效。启用隔离验收后，每次 Agent 派发前都会核对上述证明与日志摘要，检查主机、用户、容器运行时、镜像和模型设置、角色文件及框架核心与阶段代码是否匹配。修改这些内容后须重新运行探针。检查依赖受信任的宿主文件系统，无法识别宿主管理员伪造的整套记录或所有未体现在配置中的外部网络策略变化。

同一基线、角色、认证目标和模型的普通任务可恢复本角色会话。严格隔离下的实现修复沿用原角色，使用新会话，只接收本侧方案、当前工程、受控反馈及已有本侧修复记录。每次独立评审、复核和重试均启动全新的角色会话，不传入其他投票或历史会话 ID。真实部署仍需检查网络出口、镜像内容、许可和模型网关策略。

## 离线回归

```sh
python3 -B -m unittest discover -s framework/tests -p 'test_reviewer_routing.py'
```

用临时工程、内存网关响应和模拟作业覆盖配置、三处路由、错误处理、单席位重试、独立锁票、隔离标记和证明失效。此回归没有使用真实模型、容器或 EDA 服务，不能代替部署探针及真实网关验收。
