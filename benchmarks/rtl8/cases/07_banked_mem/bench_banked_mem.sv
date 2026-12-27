`default_nettype none
module bench_banked_mem (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        valid0,
    input  wire        write0,
    input  wire [3:0]  addr0,
    input  wire [31:0] wdata0,
    input  wire [3:0]  be0,
    input  wire        valid1,
    input  wire        write1,
    input  wire [3:0]  addr1,
    input  wire [31:0] wdata1,
    input  wire [3:0]  be1,
    output wire        ready0,
    output wire        ready1,
    output logic       rsp_valid0,
    output logic [31:0] rdata0,
    output logic       rsp_valid1,
    output logic [31:0] rdata1
);
    localparam integer WORDS = 16;
    localparam integer LANES = 4;
    logic [31:0] words [0:WORDS-1];
    logic [1:0] prefer1;

    // 两银行各自记住下次冲突时应选的端口。单发不消耗轮次。
    wire conflict = valid0 && valid1 && (addr0[0] == addr1[0]);
    assign ready0 = rst_n && valid0 && (!conflict || !prefer1[addr0[0]]);
    assign ready1 = rst_n && valid1 && (!conflict ||  prefer1[addr1[0]]);
    wire accept0 = ready0 && valid0;
    wire accept1 = ready1 && valid1;

    always_ff @(posedge clk) begin : update_priority
        if (!rst_n) begin
            prefer1 <= 2'b00;
        end else if (conflict) begin
            prefer1[addr0[0]] <= !prefer1[addr0[0]];
        end
    end

    // 不同银行可以同时写。即使掩码全零，仲裁也已完成。
    always_ff @(posedge clk) begin : store_bytes
        if (!rst_n) begin
            for (integer word_idx = 0; word_idx < WORDS; word_idx = word_idx + 1) begin
                words[word_idx] <= 32'd0;
            end
        end else begin
            for (integer lane = 0; lane < LANES; lane = lane + 1) begin
                if (accept0 && write0 && be0[lane]) begin
                    words[addr0][8*lane +: 8] <= wdata0[8*lane +: 8];
                end
                if (accept1 && write1 && be1[lane]) begin
                    words[addr1][8*lane +: 8] <= wdata1[8*lane +: 8];
                end
            end
        end
    end

    // 第一级在接收沿锁存读快照，下一沿返回，不再查询存储阵列。
    logic read0_p1;
    logic read1_p1;
    logic [31:0] data0_p1;
    logic [31:0] data1_p1;
    always_ff @(posedge clk) begin : return_reads
        if (!rst_n) begin
            read0_p1   <= 1'b0;
            read1_p1   <= 1'b0;
            data0_p1   <= 32'd0;
            data1_p1   <= 32'd0;
            rsp_valid0 <= 1'b0;
            rsp_valid1 <= 1'b0;
            rdata0     <= 32'd0;
            rdata1     <= 32'd0;
        end else begin
            read0_p1   <= accept0 && !write0;
            read1_p1   <= accept1 && !write1;
            data0_p1   <= (accept0 && !write0) ? words[addr0] : 32'd0;
            data1_p1   <= (accept1 && !write1) ? words[addr1] : 32'd0;
            rsp_valid0 <= read0_p1;
            rsp_valid1 <= read1_p1;
            rdata0     <= data0_p1;
            rdata1     <= data1_p1;
        end
    end
endmodule
`default_nettype wire
