# 2.3 出口独立判断

只读本轮 task.json 授权的双方材料。优先核对两侧的累计 Diff、当前方案、问题清单及 contracts 下的 observation-request.json、observation.json、alignment.json、acceptance.json、plan-approvals.json。首次送审没有历史 Diff。对照原始输入和已确认范围，检查双方对同一功能组合、触发条件、优先级、预期结果及观测时序的理解。事件和 features 编号相同也要核对含义，尤其是采样时点、事务身份、复位、并发、取消与重试。历史问题已在当前版本解决时不再要求返修。

按以下顺序给出一个决定。

plan-approvals.json 的 pending 提供每组仍须复核的问题编号及上轮定位。核对当前稿件，已改正但尚待原组复核的项目应送原组评审，不因记录仍在而重复退回。无法确认定位时按问题编号和条款查全文。

1. 需新增、删改 SPEC 约定的功能或机制，或缺少唯一可执行的要求时，action 用 input，scope 用 none，findings 为 []。另附 spec 对象，clause 写条款与位置，scenario 写触发场景，proposal 写建议，keep 写维持原要求的结果，impact 写对设计和验证的影响，交用户决定。若已能按原要求纠正方案，直接返修。
2. 明确仍有偏差时，action 用 revise，scope 按返修方选 design、verification 或 both，findings 一次列全。每项用 side、requirement_id、symptom、path、line、detail，引用实际原始条款号和本侧文件的有效行号，从 1 开始。设计侧只定位设计方案或 observation.json，验证侧只定位验证方案、observation-request.json 或 acceptance.json。两边都错时分别列项。detail 简述条款位置、场景、应有行为、实际偏差和修改点。相同条款、位置、症状合并。设计侧不得引用验证专属条款。
3. 已对齐且无需再改时，action 用 review，findings 为 []。首版、功能组合或接口语义改变、影响双方或无法排除跨侧影响时 scope 用 both。只有另一侧 eligible 为 true、没有未决问题且其全部依据不受影响时，才可用 design 或 verification 表示只评该侧。修改一份稿也可能需要两组复评。reason 指出依据、变化、条款及选定范围，复用时注明另一侧 snapshot 和不受影响的原因。

按 /input/schemas/plan-check.schema.json 仅写 /outbox/contracts/plan-judge.json。只提交上述动作对应字段，禁止 approve 和 checked_ids。示例结构为 `{"action":"review","scope":"both","reason":"首版，双方已确认同一版功能和采样约定，需双评","findings":[]}`。最终响应按 submission.schema.json，判定完成用 COMPLETE，review 为 null，产物 kind 为 contract。此任务不改稿，不提交评审票或运行证据。
