module counter (
    input  logic clk, rst_n, en, stall,
    output logic [1:0] count
);
    always_ff @(posedge clk) begin
        if (!rst_n)
            count <= 2'b00;
        else if (en && !stall)
            count <= count + 2'b01;
    end
endmodule
