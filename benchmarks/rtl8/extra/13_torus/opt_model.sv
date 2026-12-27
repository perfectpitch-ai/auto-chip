`default_nettype none
module opt_model (
    input  wire         clk,
    input  wire         load,
    input  wire [255:0] data,
    output reg  [255:0] q
);
    // 每一位是独立单元。按行移位时，将越过边界的列送回同一行。
    wire [255:0] west = ((q << 1) & {16{16'hfffe}}) | ((q >> 15) & {16{16'h0001}});
    wire [255:0] east = ((q >> 1) & {16{16'h7fff}}) | ((q << 15) & {16{16'h8000}});

    // 先把每行相邻三点压成两个位平面，再把整行循环送到上下两排。
    wire [255:0] trio_ones = west ^ q ^ east;
    wire [255:0] trio_twos = (west & east) | (q & (west | east));
    wire [255:0] n1 = {trio_ones[239:0], trio_ones[255:240]};
    wire [255:0] s1 = {trio_ones[15:0], trio_ones[255:16]};
    wire [255:0] n2 = {trio_twos[239:0], trio_twos[255:240]};
    wire [255:0] s2 = {trio_twos[15:0], trio_twos[255:16]};
    wire [255:0] m1 = west ^ east;
    wire [255:0] m2 = west & east;

    // 八邻域计数 = odd + 2 * (n2 + s2 + m2 + carry)，括号内须恰有一位成立。
    wire [255:0] odd = n1 ^ s1 ^ m1;
    wire [255:0] carry = (n1 & s1) | (m1 & (n1 | s1));
    wire [255:0] any_pair = n2 | s2 | m2 | carry;
    wire [255:0] multiple = (n2 & s2) | (m2 & carry) | ((n2 | s2) & (m2 | carry));
    wire [255:0] evolution = any_pair & ~multiple & (q | odd);

    always @(posedge clk) begin : step_grid
        q <= load ? data : evolution;
    end
endmodule
`default_nettype wire
