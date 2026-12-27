`default_nettype none
module TopModule (
    input  wire       clk,
    input  wire       areset,
    input  wire       predict_valid,
    input  wire [6:0] predict_pc,
    output wire       predict_taken,
    output wire [6:0] predict_history,
    input  wire       train_valid,
    input  wire       train_taken,
    input  wire       train_mispredicted,
    input  wire [6:0] train_history,
    input  wire [6:0] train_pc
);
    parameter n = 7;
    parameter [1:0] SNT = 2'd0, LNT = 2'd1, LT = 2'd2, ST = 2'd3;
    localparam ROWS = 1 << n;
    reg [n-1:0] history;
    reg [ROWS-1:0] direction;
    reg [ROWS-1:0] low_bit;
    wire [n-1:0] read_addr = predict_pc ^ history;
    wire [n-1:0] write_addr = train_pc ^ train_history;

    // 无效预测不约束输出，此处固定驱动 0。训练仅通过寄存器影响后续预测。
    assign predict_taken = predict_valid && direction[read_addr];
    assign predict_history = predict_valid ? history : {n{1'b0}};

    wire [1:0] old_counter = {direction[write_addr], low_bit[write_addr]};
    reg [1:0] new_counter;
    always @* begin : train_counter
        case (old_counter)
            SNT: new_counter = train_taken ? LNT : SNT;
            LNT: new_counter = train_taken ? LT  : SNT;
            LT:  new_counter = train_taken ? ST  : LNT;
            default: new_counter = train_taken ? ST : LT;
        endcase
    end

    always @(posedge clk or posedge areset) begin : update_table
        if (areset) begin
            direction <= {ROWS{LNT[1]}};
            low_bit <= {ROWS{LNT[0]}};
        end else if (train_valid) begin
            direction[write_addr] <= new_counter[1];
            low_bit[write_addr] <= new_counter[0];
        end
    end

    always @(posedge clk or posedge areset) begin : update_history
        if (areset) begin
            history <= {n{1'b0}};
        end else if (train_valid && train_mispredicted) begin
            history <= {train_history[n-2:0], train_taken};
        end else if (predict_valid) begin
            history <= {history[n-2:0], predict_taken};
        end
    end
endmodule
`default_nettype wire
