# Gshare 分支预测与误判恢复

用可综合 SystemVerilog 实现单路分支预测器。预测端用当前推测历史查询跳转方向，训练端用较早预测时的历史快照更新表项。两个接口可在同一拍操作。

```systemverilog
module TopModule (
    input  wire       clk,
    input  wire       areset,
    input  wire       predict_valid,
    input  wire [6:0] predict_pc,
    output wire       predict_taken,
    output wire [6:0] predict_history,
    input  wire       train_valid,
    input  wire       train_taken,
    input  wire       train_mispredicted,
    input  wire [6:0] train_history,
    input  wire [6:0] train_pc
);
```

## 功能要求

- **GSH-SPEC-01** 维护 7 位全局分支历史 H 和 128 项模式历史表 PHT，每项为 2 位无符号饱和计数器。高有效异步复位 `areset` 优先级最高。复位置位后无需等待时钟，H 立即清零，全部计数器置为弱不跳转。复位期间禁止训练与历史更新。复位释放后从下一个上升沿开始接收操作。
- **GSH-SPEC-02** 预测为组合查询。`predict_valid=1` 时，`predict_history` 输出当前 H。地址为 `predict_pc` 与 H 的逐位异或。该地址的计数器为 2 或 3 时 `predict_taken=1`，否则为 0。PC 的 7 位直接参与运算，不丢弃低位。复位期间有效查询也适用此规则。
- **GSH-SPEC-03** 非复位上升沿仅当 `train_valid=1` 时，更新地址 `train_pc ^ train_history` 的一个计数器。`train_taken=1` 表示实际跳转，加一并在 3 饱和。否则减一并在 0 饱和。其他表项保持。训练不要求同拍有预测，也不要求曾经接收过匹配的预测。训练有效时，即使发生误预测也要更新表项。
- **GSH-SPEC-04** 历史更新规则从高到低依次如下。有效训练且 `train_mispredicted=1` 时，从 `train_history` 恢复并追加实际方向，即 H 更新为 `{train_history[5:0], train_taken}`。否则若预测有效，H 更新为 `{H[5:0], predict_taken}`，使用沿前预测值。其余情况保持。仅训练且没有误预测时 H 保持，训练无效时忽略全部训练输入。
- **GSH-SPEC-05** 预测与训练同拍命中相同地址时，沿前预测使用更新前的表项。误预测恢复不会取消沿前输出。寄存器更新后，组合输出按新的历史和新的表内容立即计算。保持输入不变也可能观察到预测地址改变。每拍对两个接口分别采样，不设置握手或额外流水级。

## 适配与示例

为统一外部判定，沿用上游默认常量 `n=7`，强不跳转、弱不跳转、弱跳转、强跳转依次为 `SNT=0`、`LNT=1`、`LT=2`、`ST=3`。只考核默认配置。初始先复位，各输入随后可取任意确定二值。`predict_valid=0` 时两路预测输出均不计分，不能据此要求输出特定数值。

复位释放后，预测持续有效。数值均用十进制表示。首拍预测读取更新前的弱不跳转计数器，第三拍恢复历史的优先级高于同拍推测。

| 沿 | predict_pc | 训练操作 | 沿前 history / taken | 沿后 history / taken |
|---|---:|---|---|---|
| 1 | 0 | PC=0，历史=0，实际跳转，未误判 | 0 / 0 | 0 / 1 |
| 2 | 0 | 无 | 0 / 1 | 1 / 0 |
| 3 | 1 | PC=101，历史=101，实际不跳转，误判 | 1 / 1 | 74 / 0 |
| 4 | 74 | 无 | 74 / 0 | 20 / 0 |

## 验证验收

**GSH-SPEC-06** 仅通过 DUT 顶层端口建立独立模型。在预测有效时检查沿前及沿后稳定的两路输出，在时钟沿之间断言复位并检查立即生效。覆盖计数器四态和两端饱和、异或地址别名、同拍同址及异址读写、历史移位截断、误判与新预测冲突、预测或训练单独有效、训练无效时误判标志被忽略，以及非空历史时复位。另做并发随机回归。检查器须验证正确样本无误报、观测值注错可检出、实际送到 DUT 的输入被扰动后可端到端检出。采用单一 `default` 配置，所有功能检查均须通过。DUT 代码覆盖率至少 90%（URG LINE），功能覆盖率至少 100%（URG GROUP）。
