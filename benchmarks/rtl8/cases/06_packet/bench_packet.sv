`default_nettype none
module bench_packet (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        flush,
    input  wire        in_valid,
    input  wire [7:0]  in_data,
    input  wire        in_last,
    input  wire        out_ready,
    output wire        in_ready,
    output wire        out_valid,
    output wire [31:0] out_data,
    output wire [3:0]  out_keep,
    output wire        out_first,
    output wire        out_last
);
    reg [1:0] count;
    reg [23:0] partial_data;
    reg first_group;
    reg valid;
    reg [31:0] data;
    reg [3:0] keep;
    reg first;
    reg last;

    wire completes = (count == 2'd3) || in_last;
    assign in_ready = !valid || out_ready || !completes;
    wire push = in_valid && in_ready;
    wire pop = valid && out_ready;
    wire emit_word = push && completes;

    // 每次成字都清空部分组，高位始终为零，允许直接合入新字节。
    wire [31:0] packed_data = {8'd0, partial_data} | ({24'd0, in_data} << {count, 3'b000});
    always @(posedge clk) begin : assemble
        if (!rst_n || flush) begin
            count <= 2'd0;
            partial_data <= 24'd0;
            first_group <= 1'b1;
        end else if (emit_word) begin
            count <= 2'd0;
            partial_data <= 24'd0;
            first_group <= in_last;
        end else if (push) begin
            count <= count + 2'd1;
            partial_data <= packed_data[23:0];
        end
    end

    // 输出槽支持同拍替换，同时送走旧字并形成新字时保持有效。
    always @(posedge clk) begin : hold_output
        if (!rst_n || flush) begin
            valid <= 1'b0;
        end else if (emit_word) begin
            valid <= 1'b1;
        end else if (pop) begin
            valid <= 1'b0;
        end
    end

    always @(posedge clk) begin : load_output
        if (emit_word) begin
            data <= packed_data;
            keep <= 4'b1111 >> (2'd3 - count);
            first <= first_group;
            last <= in_last;
        end
    end

    assign out_valid = valid;
    assign out_data = valid ? data : 32'd0;
    assign out_keep = valid ? keep : 4'd0;
    assign out_first = valid && first;
    assign out_last = valid && last;
endmodule
`default_nettype wire
