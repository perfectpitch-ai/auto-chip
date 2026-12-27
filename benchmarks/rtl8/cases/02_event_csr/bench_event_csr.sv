`default_nettype none
module bench_event_csr (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [7:0] events,
    input  wire [7:0] clear_w1c,
    input  wire       mask_we,
    input  wire [7:0] mask_wdata,
    output reg  [7:0] pending,
    output reg  [7:0] mask,
    output wire       irq
);
    // 每位先清后置。同位冲突时保留新事件，屏蔽写入与捕获并行。
    always @(posedge clk) begin : update_event_registers
        if (!rst_n) begin
            pending <= 8'h00;
            mask    <= 8'hff;
        end else begin
            pending <= (pending & ~clear_w1c) | events;
            if (mask_we) begin
                mask <= mask_wdata;
            end
        end
    end

    // 电平中断始终由当前寄存器值决定。
    assign irq = |(pending & ~mask);
endmodule
`default_nettype wire
