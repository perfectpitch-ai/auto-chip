`default_nettype none
module bench_rr_arb (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [3:0] req,
    input  wire       ready,
    output wire [3:0] grant,
    output wire       valid,
    output wire [1:0] index
);
    reg [1:0] rr_start;
    reg       locked;
    reg [1:0] locked_index;

    // 从两份拼接的请求中取一个循环窗口。两位加法自然回绕。
    wire [7:0] doubled = {req, req};
    wire [3:0] rotated = doubled[{1'b0, rr_start} +: 4];
    reg [1:0] live_index;
    always @* begin : find_first_request
        if (rotated[0]) begin
            live_index = rr_start;
        end else if (rotated[1]) begin
            live_index = rr_start + 2'd1;
        end else if (rotated[2]) begin
            live_index = rr_start + 2'd2;
        end else if (rotated[3]) begin
            live_index = rr_start + 2'd3;
        end else begin
            live_index = 2'd0;
        end
    end

    assign valid = locked || (|req);
    assign index = locked ? locked_index : live_index;
    assign grant = valid ? (4'b0001 << index) : 4'b0000;
    wire fire = valid && ready;

    // 停顿时保存已选身份，不依赖来源持续请求。只有成交推进起点。
    always @(posedge clk) begin : update_selection
        if (!rst_n) begin
            rr_start     <= 2'd0;
            locked       <= 1'b0;
            locked_index <= 2'd0;
        end else if (fire) begin
            rr_start <= index + 2'd1;
            locked   <= 1'b0;
        end else if (valid && !locked) begin
            locked       <= 1'b1;
            locked_index <= index;
        end
    end
endmodule
`default_nettype wire
