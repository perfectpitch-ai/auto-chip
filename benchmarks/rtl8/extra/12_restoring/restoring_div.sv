`default_nettype none
module restoring_div #(
    parameter WIDTH = 16
) (
    input  wire             clk,
    input  wire             rst,
    input  wire             start,
    input  wire             valid_in,
    input  wire [WIDTH-1:0] dividend,
    input  wire [WIDTH-1:0] divisor,
    output reg  [WIDTH-1:0] quotient,
    output reg  [WIDTH-1:0] remainder,
    output wire             valid_out,
    output reg              done
);
    localparam [WIDTH-1:0] FIRST = {{(WIDTH-1){1'b0}}, 1'b1};
    reg [WIDTH-1:0] step;
    reg [WIDTH-1:0] work;
    reg [WIDTH-1:0] partial;
    reg [WIDTH-1:0] denominator;
    wire busy = |step;

    // 依次移入被除数的最高有效位。试减有借位时恢复原值。
    wire [WIDTH:0] trial = {partial, work[WIDTH-1]};
    wire [WIDTH:0] diff = trial - {1'b0, denominator};
    wire take = !diff[WIDTH];
    wire [WIDTH-1:0] next_r = take ? diff[WIDTH-1:0] : trial[WIDTH-1:0];
    wire [WIDTH-1:0] next_q = (work << 1) | {{(WIDTH-1){1'b0}}, take};
    assign valid_out = done;

    always @(posedge clk) begin : divide
        if (rst) begin
            step      <= {WIDTH{1'b0}};
            done      <= 1'b0;
            quotient  <= {WIDTH{1'b0}};
            remainder <= {WIDTH{1'b0}};
        end else begin
            done <= 1'b0;
            if (busy) begin
                partial <= next_r;
                work    <= next_q;
                step    <= step << 1;
                if (step[WIDTH-1]) begin
                    quotient  <= next_q;
                    remainder <= next_r;
                    done      <= 1'b1;
                end
            end else if (start && valid_in) begin
                step        <= FIRST;
                partial     <= {WIDTH{1'b0}};
                denominator <= divisor;
                work        <= dividend;
            end
        end
    end
endmodule
`default_nettype wire
