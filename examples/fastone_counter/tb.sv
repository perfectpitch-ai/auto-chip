module tb;
    bit clk, rst_n, en, stall;
    logic [1:0] count;
    string mode, test_id;
    int checks = 0;
    counter u_dut (.*);

    covergroup counts;
        coverpoint count { bins all_counts[] = {[0:3]}; }
        coverpoint en;
        coverpoint stall;
        control: cross en, stall;
    endgroup
    counts hit;

    task automatic step(input bit reset_n, enable, held, input logic [1:0] expected);
        logic [1:0] observed;
        bit inject;
        checks++;
        inject = (checks == 2) && (mode == "negative" || mode == "end_to_end");
        rst_n = reset_n;
        en = enable;
        stall = held;
        // End-to-end fault: drop the request on its way to the real DUT.
        if (inject && mode == "end_to_end") begin
            en = 0;
            $display("HARNESS_INJECT %s", test_id);
        end
        #1; clk = 1;
        #1; observed = count;
        // Checker fault test: corrupt only the sampled value, after the DUT.
        if (inject && mode == "negative") begin
            observed = observed ^ 2'b01;
            $display("HARNESS_INJECT %s", test_id);
        end
        $display("cycle=%0d rst_n=%b en=%b stall=%b count=%b observed=%b expected=%b",
                 checks, rst_n, en, stall, count, observed, expected);
        if (observed !== expected) begin
            if (!inject || observed !== 2'b00)
                $fatal(1, "unexpected counter mismatch");
            $display("HARNESS_DETECTED COUNT-%0d", checks);
        end else begin
            if (inject) $fatal(1, "injected fault escaped checker");
            if (mode == "simulate" || checks == 2)
                $display("HARNESS_CHECK COUNT-%0d PASS", checks);
        end
        hit.sample();
        clk = 0; #1;
    endtask

    initial begin
        if (!$value$plusargs("HARNESS_MODE=%s", mode))
            $fatal(1, "missing HARNESS_MODE");
        if (mode != "simulate") begin
            if (!$value$plusargs("HARNESS_SELFTEST=%s", test_id))
                $fatal(1, "missing selftest ID");
            if (!((mode == "positive"   && test_id == "CLEAN") ||
                  (mode == "negative"   && test_id == "SAMPLE") ||
                  (mode == "end_to_end" && test_id == "DROP")))
                $fatal(1, "unexpected selftest mode or ID");
        end
        hit = new;
        // rst_n, enable, stall, expected. The oracle is fixed before simulation.
        step(0, 0, 0, 0);
        step(1, 1, 0, 1);
        if (mode == "simulate") begin
            step(1, 0, 0, 1);
            step(1, 1, 1, 1);
            step(1, 0, 1, 1);
            step(1, 1, 0, 2);
            step(1, 1, 0, 3);
            step(1, 1, 0, 0);
            step(1, 1, 0, 1);
            step(0, 1, 0, 0);
        end
        $display("HARNESS_DONE %s", mode);
        $finish;
    end
endmodule
