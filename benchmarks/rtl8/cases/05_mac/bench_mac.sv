`default_nettype none
module bench_mac (
    input  wire               clk,
    input  wire               rst_n,
    input  wire               in_valid,
    input  wire signed [7:0]  in_a,
    input  wire signed [7:0]  in_b,
    input  wire signed [15:0] in_c,
    input  wire [3:0]         in_tag,
    input  wire               out_ready,
    output wire               in_ready,
    output wire               out_valid,
    output wire signed [7:0]  out_y,
    output wire               out_sat,
    output wire [3:0]         out_tag
);
    localparam signed [16:0] Y_MAX = 17'sd127;
    localparam signed [16:0] Y_MIN = -17'sd128;
    reg valid_p1;
    reg valid_p2;
    reg valid_p3;
    reg signed [15:0] product_p1;
    reg signed [15:0] addend_p1;
    reg signed [16:0] sum_p2;
    reg signed [7:0] result_p3;
    reg sat_p3;
    reg [3:0] tag_p1;
    reg [3:0] tag_p2;
    reg [3:0] tag_p3;

    wire enable_p3 = !valid_p3 || out_ready;
    wire enable_p2 = !valid_p2 || enable_p3;
    wire enable_p1 = !valid_p1 || enable_p2;
    assign in_ready = enable_p1;

    // 算术右移向负无穷取整，低四位始终是非负余数。
    wire signed [16:0] base = sum_p2 >>> 4;
    wire [3:0] fraction = sum_p2[3:0];
    wire round_up = (fraction > 4'd8) || (fraction == 4'd8 && base[0]);
    wire signed [16:0] rounded = base + (round_up ? 17'sd1 : 17'sd0);
    wire overflow = rounded > Y_MAX;
    wire underflow = rounded < Y_MIN;

    // 数据和标签在同一使能下前进，复位只需清除有效位。
    always @(posedge clk) begin : pipeline_valid
        if (!rst_n) begin
            valid_p1 <= 1'b0;
            valid_p2 <= 1'b0;
            valid_p3 <= 1'b0;
        end else begin
            if (enable_p1) begin
                valid_p1 <= in_valid;
            end
            if (enable_p2) begin
                valid_p2 <= valid_p1;
            end
            if (enable_p3) begin
                valid_p3 <= valid_p2;
            end
        end
    end

    always @(posedge clk) begin : pipeline_data
        if (enable_p1 && in_valid) begin
            product_p1 <= in_a * in_b;
            addend_p1 <= in_c;
            tag_p1 <= in_tag;
        end
        if (enable_p2 && valid_p1) begin
            sum_p2 <= $signed({product_p1[15], product_p1})
                    + $signed({addend_p1[15], addend_p1});
            tag_p2 <= tag_p1;
        end
        if (enable_p3 && valid_p2) begin
            result_p3 <= overflow ? Y_MAX[7:0] : underflow ? Y_MIN[7:0] : rounded[7:0];
            sat_p3 <= overflow || underflow;
            tag_p3 <= tag_p2;
        end
    end

    assign out_valid = valid_p3;
    assign out_y = valid_p3 ? result_p3 : 8'sd0;
    assign out_sat = valid_p3 && sat_p3;
    assign out_tag = valid_p3 ? tag_p3 : 4'd0;
endmodule
`default_nettype wire
