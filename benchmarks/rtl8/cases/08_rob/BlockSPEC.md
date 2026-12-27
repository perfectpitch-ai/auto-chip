# 支持乱序完成与顺序退役的四项 ROB

用 SystemVerilog 实现一个固定深度为 4 的可综合重排序缓冲区。顶层名称、端口名称、方向和位宽固定，不增加参数或端口。请求按序分配，完成消息可以乱序且会重复或迟到。下游只按原顺序收到已完成的请求。每拍最多分配、接收完成消息、退役各一笔，三项可以并行。

## 顶层接口

```systemverilog
module bench_rob (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         flush,
    input  wire         alloc_valid,
    input  wire [7:0]   alloc_id,
    input  wire         cpl_valid,
    input  wire [5:0]   cpl_tag,
    input  wire [15:0]  cpl_data,
    input  wire         cpl_err,
    input  wire         ret_ready,
    output wire         alloc_ready,
    output wire [5:0]   alloc_tag,
    output wire         cpl_drop,
    output wire         ret_valid,
    output wire [5:0]   ret_tag,
    output wire [7:0]   ret_id,
    output wire [15:0]  ret_data,
    output wire         ret_err,
    output wire [2:0]   occupancy
);
```

## 行为要求

- **ROB-SPEC-01** 时序。所有状态只在 `clk` 上升沿更新。初始至少一拍低有效同步复位，之后输入可取任意 0/1 组合。每个上升沿的三项操作均由沿前状态与输入确定。所有输出在首个复位沿后必须完全确定。输入源每拍可换请求，无握手不保存分配请求，连续握手按多笔处理。
- **ROB-SPEC-02** 复位与清空。复位优先于 flush，其次才是正常操作。`rst_n=0` 或 `flush=1` 时组合输出 alloc_ready、alloc_tag、ret_valid 及全部退役载荷立即为 0，该沿禁止所有正常操作。两者均在上升沿清空队列、清零 occupancy 和 cpl_drop。复位将下一标签设为 0，flush 保留下一标签且不额外消耗标签。occupancy 和 cpl_drop 是寄存输出，在沿前仍可见旧值。
- **ROB-SPEC-03** 分配。正常操作时，有空位或本沿实际退役时 `alloc_ready=1`，否则为 0。ready 为 1 时 alloc_tag 输出下一标签，即使 alloc_valid 为 0 也要输出。ready 为 0 时 alloc_tag 为 0。仅 `alloc_valid && alloc_ready` 时把沿前 alloc_tag 和 alloc_id 作为一项未完成请求放到队尾，同时下一标签按模 64 加一。alloc_id 是允许重复的原样载荷。occupancy 表示全部未退役项的数量，包括已完成项。满时退一进一仍为 4，新的尾项必须保留。
- **ROB-SPEC-04** 完成消息。没有反压。`cpl_valid=1` 时，在沿前队列中查找完整 6 位标签匹配且尚未完成的请求。命中则将其标记完成，保存 cpl_data 和 cpl_err，错误项同样要退役。未命中时丢弃消息，包括空队列、只匹配低位、已被 flush 取消、已退役、重复完成、命中本沿退役项或仅命中本沿新分配项。禁止覆盖首次结果。`cpl_drop` 在该沿后仅对有效且被丢弃的完成消息为 1，其余情况为 0，连续丢弃可连续为 1。正常操作时丢弃不影响其他两项操作。标签回绕后，旧消息若恰好与当前未完成项的 6 位标签完全相同，一律按当前项处理。
- **ROB-SPEC-05** 退役。正常操作时，仅在队列非空且队头已完成时 `ret_valid=1`，ret_tag、ret_id、ret_data、ret_err 输出队头保存的对应字段。ret_valid 为 0 时四字段全 0。仅 `ret_valid && ret_ready` 才从队头移除一项，阻塞时所有有效退役信息保持，直至握手或清空。队头在 N 沿首次完成时，N 沿后才能看到 ret_valid，最早在 N+1 沿退役。不得跳过未完成队头。连续多项已完成时可每拍退一项。

## 同拍示例

复位后前四拍连续分配，标签依次为 0、1、2、3，ID 分别为 A、B、C、D。均未完成，此时已满。以下各拍 ret_ready 恒为 1。

| 沿 | 请求分配 | 有效完成消息 | 当沿实际退役 | 沿后结果 |
| --- | --- | --- | --- | --- |
| 5 | 无 | 1 | 无 | 队头未完成，无有效退役输出 |
| 6 | E | 0 | 无 | E 未获准，队头 0 可退役，下一分配标签 4 可见 |
| 7 | E | 2 | 0 | E 获标签 4，仍满，队头 1 可退役 |
| 8 | 无 | 4 | 1 | 余 3 项，队头 2 可退役 |
| 9 | 无，flush=1 | 3 | 无 | 清空，cpl_drop=0，保留下一标签 5 |
| 10 | F | 4 | 无 | F 获标签 5，旧标签 4 被丢弃，cpl_drop=1 |

## 验收

**ROB-SPEC-06** 使用单一 `default` 配置。验证侧只通过 DUT 顶层端口驱动和判断，独立预测沿前的分配与退役、沿后稳定的全部输出。自检要证明正确样本不误报、观测值注错可检出、改变实际送到 DUT 的输入后可检出。回归所有功能检查须通过，DUT 代码覆盖率至少 90%（URG LINE），功能覆盖率至少 100%（URG GROUP）。功能覆盖至少包含 0 至 4 的占用数、队头阻塞与反序完成、退役反压、错误项、重复及过期标签、本拍刚分配的标签收到完成、满队列退进同拍且并发写回、63 回绕到 0、清空时三路均有操作、复位与清空重叠。
