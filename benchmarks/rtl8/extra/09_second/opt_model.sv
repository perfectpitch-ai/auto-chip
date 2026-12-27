module opt_model #(
    parameter DATA_WIDTH = 32
) (
    input  wire                  clk,
    input  wire                  resetn,
    input  wire [DATA_WIDTH-1:0] din,
    output reg  [DATA_WIDTH-1:0] dout
);
    reg [DATA_WIDTH-1:0] peak;

    // 将新样本与历史最大值中较小的一个送入第二名的比较器。
    wire [DATA_WIDTH-1:0] runner = (din >= peak) ? peak : din;

    always @(posedge clk) begin : update_ranks
        if (!resetn) begin
            peak <= {DATA_WIDTH{1'b0}};
            dout <= {DATA_WIDTH{1'b0}};
        end else begin
            if (din > peak)
                peak <= din;
            if (runner > dout)
                dout <= runner;
        end
    end
endmodule
