`default_nettype none
module bench_rob (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         flush,
    input  wire         alloc_valid,
    input  wire [7:0]   alloc_id,
    input  wire         cpl_valid,
    input  wire [5:0]   cpl_tag,
    input  wire [15:0]  cpl_data,
    input  wire         cpl_err,
    input  wire         ret_ready,
    output wire         alloc_ready,
    output wire [5:0]   alloc_tag,
    output logic        cpl_drop,
    output wire         ret_valid,
    output wire [5:0]   ret_tag,
    output wire [7:0]   ret_id,
    output wire [15:0]  ret_data,
    output wire         ret_err,
    output logic [2:0]  occupancy
);
    localparam integer DEPTH = 4;
    localparam [2:0] FULL_COUNT = 3'd4;

    logic [1:0] head;
    logic [5:0] next_tag;
    logic [DEPTH-1:0] live;
    logic [DEPTH-1:0] done;
    logic [5:0] tags [0:DEPTH-1];
    logic [7:0] ids [0:DEPTH-1];
    logic [15:0] results [0:DEPTH-1];
    logic [DEPTH-1:0] errors;

    // 退役看沿前的队头完成位；本沿写回不会直接旁路至退役。
    wire active = rst_n && !flush;
    assign ret_valid = active && live[head] && done[head];
    assign ret_tag   = ret_valid ? tags[head] : 6'd0;
    assign ret_id    = ret_valid ? ids[head] : 8'd0;
    assign ret_data  = ret_valid ? results[head] : 16'd0;
    assign ret_err   = ret_valid && errors[head];
    wire retire = ret_valid && ret_ready;

    // 满队列允许替换本沿退役的槽。流水号低两位兼作物理槽号。
    assign alloc_ready = active && ((occupancy < FULL_COUNT) || retire);
    assign alloc_tag = alloc_ready ? next_tag : 6'd0;
    wire allocate = alloc_valid && alloc_ready;
    wire [1:0] tail = next_tag[1:0];

    wire [1:0] write_slot = cpl_tag[1:0];
    wire match = live[write_slot] && !done[write_slot] && (tags[write_slot] == cpl_tag);

    always_ff @(posedge clk) begin : manage_queue
        if (!rst_n) begin
            head      <= 2'd0;
            next_tag  <= 6'd0;
            occupancy <= 3'd0;
            cpl_drop  <= 1'b0;
        end else if (flush) begin
            // 保留 next_tag，使被取消的旧标签不会立即分给新请求。
            head      <= next_tag[1:0];
            occupancy <= 3'd0;
            cpl_drop  <= 1'b0;
        end else begin
            cpl_drop <= cpl_valid && !match;
            if (allocate) begin
                next_tag <= next_tag + 6'd1;
            end
            if (retire) begin
                head <= head + 2'd1;
            end
            if (allocate && !retire) begin
                occupancy <= occupancy + 3'd1;
            end else if (retire && !allocate) begin
                occupancy <= occupancy - 3'd1;
            end
        end
    end

    // 满时同槽退役与分配，沿后须保留新条目。有效写回只能命中其他槽。
    always_ff @(posedge clk) begin : update_slots
        if (!rst_n || flush) begin
            live <= 4'd0;
            done <= 4'd0;
        end else begin
            for (integer i = 0; i < DEPTH; i = i + 1) begin
                if (allocate && tail == i[1:0]) begin
                    live[i] <= 1'b1;
                    done[i] <= 1'b0;
                end else if (retire && head == i[1:0]) begin
                    live[i] <= 1'b0;
                    done[i] <= 1'b0;
                end else if (cpl_valid && match && write_slot == i[1:0]) begin
                    done[i] <= 1'b1;
                end
            end
        end
    end

    // 无效载荷不复位，live 和 done 控制可见性。
    always_ff @(posedge clk) begin : store_payload
        if (allocate) begin
            tags[tail] <= next_tag;
            ids[tail]  <= alloc_id;
        end
        if (active && cpl_valid && match) begin
            results[write_slot] <= cpl_data;
            errors[write_slot]  <= cpl_err;
        end
    end
endmodule
`default_nettype wire
