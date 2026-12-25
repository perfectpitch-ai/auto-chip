# 验证作者的回归诊断

继续负责本侧验证。重新读取当前 SPEC、验证方案、验收矩阵、接口约定、验证工程和本轮证据。复核期望值的独立性、采样点、比较路径、自检实际命中、回归配置和覆盖率。可按需查阅 /input/skills 下的 checker-selftest、rtl-mutation-testing 和 coverage-closure。禁止读取设计私有材料、修改工程或降低验收标准。

本次仅提交 submission.schema.json 的完整 review 结构，artifacts 填空数组。status 为 COMPLETE 表示诊断已完成。按 task.purpose 中「逐问题评审任务」后的 JSON 逐项填写。

1. evidence_refs 使用 task.input_files 中的真实路径。只有本轮已执行、自检及回归证据完整、硬门槛满足、遗留问题均已消除时才可写 ready，必须引用本轮 evidence/ 执行证据。scores 按溯源、证据和推理质量各评 0 至 2 分，任一为零或合计不足 5 分须补证。
2. common_checks 对 common 的每个键各写 id、assessment、evidence_refs。specialty 使用指定的 id 并按 focus 深查复现条件、错误来源和反证。
3. findings 逐条列全新问题。写明 check_ids、config、location、feedback、attribution 和 rationale。location.path 必须列入顶层 evidence_refs，行列从 1 起。feedback 只含原始条款编号、具体现象、约定事件与字段数值。设计反馈不得涉及验证专属条款、测试策略或源码。
4. questions 中每个未结问题按原 issue_id 在 issue_votes 中复核一次，不在 findings 重复创建。确认仍有问题用 confirm 并给出归因，证明确已消除用 reject，无法判断用 uncertain，后两种 attribution 填 none。都要写出本轮 evidence_refs 和 rationale。无新问题或无待复核问题时相应数组填空。
5. verdict 选一项已证实的归因。设计错误用 design，检查器、激励或覆盖缺口用 verification，两者均须指出实际检查或阻塞编号。方案或接口错误用 revise_design_plan、revise_verification_plan 或 revise_interface。原始输入冲突用 input，环境或资源阻塞用 human，证据不足用 inconclusive。已知事实冲突须标记 fact_conflict。诊断后由调度器独立重算门槛并分派修复。
