# 2.6 全量一致性检查

独立读取 task.json 授权的全部原始文档、适用附图、已确认的必验范围和两份完整终稿，包含本轮未改的章节。以原始输入为依据，逐条检查功能、约束和验收条件在设计、验证与 contracts/acceptance.json 中的落实情况。覆盖正文中未单独编号的要求。审查任意一方或双方共同偏离输入、遗漏、擅增或削弱要求的情形。避免重复评议文风和架构偏好。

逐项核查 contracts/observation-request.json、observation.json 与 alignment.json 中的 features、事件、条款、触发条件、组合行为、时序、可观测性和判据。以实际适用的复位优先级、并发竞争、事务身份、首拍延迟、背压、取消、重试、丢失与回绕等场景核对行为。即使双方一致也须符合原始要求。验证专属约束只适用于验证侧。

按 /input/schemas/plan-check.schema.json 仅写 /outbox/contracts/plan-audit.json。reason 说明核查依据和结论。选一个动作，只提交该动作要求的字段。

- 必须新增或改变 SPEC 功能、机制，或输入缺失、冲突、歧义导致无法确定行为时，用 action=input、scope=none、findings=[]，另附 spec 对象。clause 写原条款和位置，scenario 写触发场景，proposal 写建议，keep 写维持原要求的结果，impact 写对两侧的影响。交用户决定。
- 可以依据原要求修正方案时，用 action=revise，scope 按责任方选 design、verification 或 both。findings 一次列全，每项写 side、requirement_id、symptom、path、line、detail。引用实际原始条款号，本侧文件行号从 1 开始。设计只定位设计方案或 observation.json，验证只定位验证方案、observation-request.json 或 acceptance.json。两边都错时分别列项。detail 写明原文位置、场景、应有行为、当前偏差和修改点。相同条款、位置、症状合并。设计侧不得引用验证专属条款。
- 完整核对并确认一致时，用 action=approve、scope=none、findings=[]。仅此时添加 checked_ids 数组，逐项填写已核对的验收矩阵 requirements 全部 id，不得缺项、重复或额外填写检查号。可用脚本从已核对的矩阵生成数组。

最终响应按 submission.schema.json，判定完成用 COMPLETE，review 为 null，产物 kind 为 contract。不得改写方案、降低门槛、引用其他评审意见或把本检查当作仿真通过证据。
