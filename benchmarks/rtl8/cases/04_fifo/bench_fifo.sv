`default_nettype none
module bench_fifo (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        flush,
    input  wire        in_valid,
    input  wire [15:0] in_data,
    input  wire        out_ready,
    output wire        in_ready,
    output wire        out_valid,
    output wire [15:0] out_data,
    output wire [2:0]  level
);
    localparam [2:0] DEPTH = 3'd5;
    localparam [2:0] LAST = DEPTH - 3'd1;
    reg [15:0] slots [0:4];
    reg [2:0] head;
    reg [2:0] tail;
    reg [2:0] used;

    assign level = used;
    assign out_valid = used != 3'd0;
    assign out_data = out_valid ? slots[head] : 16'h0000;
    assign in_ready = (used < DEPTH) || out_ready;
    wire push = in_valid && in_ready;
    wire pop = out_valid && out_ready;

    // 清空后旧存储内容不可见。满队同址替换在读走旧队首的沿写入。
    always @(posedge clk) begin : write_slot
        if (rst_n && !flush && push) begin
            slots[tail] <= in_data;
        end
    end

    always @(posedge clk) begin : update_queue
        if (!rst_n || flush) begin
            head <= 3'd0;
            tail <= 3'd0;
            used <= 3'd0;
        end else begin
            if (pop) begin
                head <= (head == LAST) ? 3'd0 : head + 3'd1;
            end
            if (push) begin
                tail <= (tail == LAST) ? 3'd0 : tail + 3'd1;
            end
            if (push && !pop) begin
                used <= used + 3'd1;
            end else if (pop && !push) begin
                used <= used - 3'd1;
            end
        end
    end
endmodule
`default_nettype wire
