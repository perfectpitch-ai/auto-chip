module sequence_detector #(
    parameter [4:0] IDLE = 5'd1,
    parameter [4:0] S1   = 5'd2,
    parameter [4:0] S2   = 5'd4,
    parameter [4:0] S3   = 5'd8,
    parameter [4:0] S4   = 5'd16
) (
    input  wire clk,
    input  wire rst_n,
    input  wire data_in,
    output wire sequence_detected
);
    reg [4:0] prefix;

    // 命中时最后的 1 仍可作为下一个序列的开头。
    always @(posedge clk or negedge rst_n) begin : match_bits
        if (!rst_n)
            prefix <= IDLE;
        else if (data_in)
            prefix <= (prefix == S3) ? S4 : S1;
        else begin
            case (prefix)
                S1, S4:  prefix <= S2;
                S2:      prefix <= S3;
                default: prefix <= IDLE;
            endcase
        end
    end

    assign sequence_detected = (prefix == S4);
endmodule
