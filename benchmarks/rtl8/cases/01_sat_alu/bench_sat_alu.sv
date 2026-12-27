`default_nettype none
module bench_sat_alu (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       enable,
    input  wire       sub,
    input  wire [7:0] a,
    input  wire [7:0] b,
    output reg  [7:0] result,
    output reg        saturated,
    output reg        zero,
    output reg        negative
);
    localparam signed [8:0] MAX_VALUE =  9'sd127;
    localparam signed [8:0] MIN_VALUE = -9'sd128;

    // 先符号扩展，保证 -128 - 127 和 -128 + (-128) 均可精确表示。
    wire signed [8:0] lhs = {a[7], a};
    wire signed [8:0] rhs = {b[7], b};
    wire signed [8:0] exact_value = sub ? lhs - rhs : lhs + rhs;
    wire above = exact_value > MAX_VALUE;
    wire below = exact_value < MIN_VALUE;
    wire [7:0] clipped = above ? MAX_VALUE[7:0] :
                         below ? MIN_VALUE[7:0] : exact_value[7:0];

    // 数据和标志一起保持。复位后的零标志与结果一致。
    always @(posedge clk) begin : register_result
        if (!rst_n) begin
            result    <= 8'h00;
            saturated <= 1'b0;
            zero      <= 1'b1;
            negative  <= 1'b0;
        end else if (enable) begin
            result    <= clipped;
            saturated <= above || below;
            zero      <= clipped == 8'h00;
            negative  <= clipped[7];
        end
    end
endmodule
`default_nettype wire
