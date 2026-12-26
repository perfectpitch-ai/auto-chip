# Fastone 计数器 EDA 示例

用固定的两位计数器和测试平台检查 VCS、simv、URG 及 Harness 验收门槛能否配合工作。脚本执行 3.3、3.4 和 `acceptance_gate`，跳过 Agent 设计、独立评审、自动修复与交付。PASS 仅适用于本例的 EDA 检查。

## 运行

需要 Python 3.9 或更新版本、PyYAML 和已配置好的 EDA 运行环境。在仓库根目录运行，`--deployment` 指向可信部署目录，`--block` 指向独立的新目录。示例只读取部署中的 `config/tools.yaml`，不调用模型。四个工具入口均须使用 `framework/adapters/vcs_adapter.py`，覆盖率步骤须能只读访问本轮仿真的工作目录。

```bash
/usr/local/bin/python3.12 -m pip install -r framework/requirements.txt
/usr/local/bin/python3.12 examples/fastone_counter/run.py \
  --deployment /path/to/deployment \
  --block /path/to/unused-counter-block
```

目录已存在时脚本拒绝写入。重跑请使用新的目录。退出码 0 表示本例通过，非零表示检查失败或执行出错。中途失败时保留已产生的证据。

## 如何复核

- `report.json` 列出各阶段、工具状态和机器验收结果。`state/demo.json` 记录来源摘要和证据索引，仅供本例检查。
- `runs/<run_id>/documents/acceptance.json` 给出条款、检查、覆盖率门槛和预期自检。设计和验证源文件位于同次运行的 `engineering/`。
- `runs/<run_id>/evidence/raw/3.3-a1/verification_selftest/vcs/selftest_*.log` 记录三次独立仿真。第二拍期望计数为 1。CLEAN 正常计数，SAMPLE 翻转采样值最低位，DROP 在时钟上升沿前移除发往 DUT 的使能。后两项须分别由同一个 COUNT-2 检查器检出，且实测错误值为 0。
- `runs/<run_id>/evidence/raw/3.4-a1/simulate/vcs/simulate.log` 记录十拍回归，依次检查 0、1、1、1、1、2、3、0、1、0。
- `runs/<run_id>/evidence/raw/3.4-a1/coverage/vcs/urgReport/dashboard.txt` 给出 URG 覆盖数据。验收读取 Total Coverage Summary 的 LINE 和 GROUP 两列，目标各为 100%。本例指定 `counter` 为 DUT，功能覆盖包含四种计数值以及使能、停顿的交叉组合。其他指标可在原始报告中单独查看。
