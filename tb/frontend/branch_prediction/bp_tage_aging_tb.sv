// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

module bp_tage_aging_tb;
  bit clk, rst_n;
  always #5 clk = ~clk;
  logic lookup, request, ready, allocate, update_provider, clear, taken, correct;
  logic [63:0] train_pc;
  logic [1:0] hit;
  logic [1:0][2:0] counters;
  logic [1:0][1:0] usefulness;

  bp_tage_table #(
    .Columns(2), .Geometry('{2, 3, 3, 3, 2}), .AgePeriod(8)
  ) dut (
    .clk_i(clk), .rst_ni(rst_n), .lookup_i(lookup), .pc_i('0), .departing_i('0),
    .advance_i(1'b0), .count_i('0), .taken_i(1'b0), .restore_i(1'b0), .restore_history_i('0),
    .hit_o(hit), .allocatable_o(), .counter_o(counters), .useful_o(usefulness),
    .train_i(request && ready), .train_ready_o(ready),
    .update_i(update_provider), .allocate_i(allocate), .clear_i(clear),
    .train_pc_i(train_pc), .train_history_i('0), .train_counter_i(3'd4), .train_useful_i(2'd3),
    .train_taken_i(taken), .train_correct_i(correct), .train_alt_differs_i(1'b1)
  );

  task automatic tick();
    @(negedge clk);
    #1;
  endtask

  // The row contains two 7-bit predictions above two 2-bit usefulness counters.
  int ticks_left = 8;
  bit age_row, age_plane;
  task automatic step(bit training_write);
    logic [13:0] entry_mask;
    logic [3:0] useful_mask;

    #1;
    assert (ready);
    assert (dut.u_table_mem.write_en_i == (training_write || ticks_left == 1));

    if (training_write) begin
      entry_mask = train_pc[2] ? {7'h7f, 7'h00} : {7'h00, 7'h7f};
      useful_mask = train_pc[2] ? 4'b1100 : 4'b0011;
      if (clear) entry_mask = '0;

      assert (dut.u_table_mem.write_addr_i == train_pc[3]);
      assert (dut.u_table_mem.write_mask_i == {entry_mask, useful_mask});
    end else if (ticks_left == 1) begin
      useful_mask = age_plane ? 4'b1010 : 4'b0101;
      assert (dut.u_table_mem.write_addr_i == age_row);
      assert (dut.u_table_mem.write_mask_i == {14'b0, useful_mask});
      assert (dut.u_table_mem.write_data_i[3:0] == '0);
    end

    if (ticks_left > 1) ticks_left--;
    else if (!training_write) begin
      if (age_row) age_plane = !age_plane;
      age_row = !age_row;
      ticks_left = 8;
    end
    tick();
  endtask

  initial begin
    logic [1:0][2:0] old_counters;
    logic [1:0] other_useful;

    repeat (2) tick();
    rst_n = 1;
    repeat (2) begin
      assert (!ready);
      assert (dut.u_table_mem.write_en_i && !dut.u_table_mem.read_en_i);
      assert (dut.u_table_mem.write_mask_i == '1 && dut.u_table_mem.write_data_i == '0);
      tick();
    end

    request = 1;
    allocate = 1;
    taken = 1;
    correct = 1;
    step(1);
    allocate = 0;
    update_provider = 1;
    repeat (3) step(1);
    train_pc = 4;
    allocate = 1;
    update_provider = 0;
    step(1);
    allocate = 0;
    update_provider = 1;
    step(1);
    request = 0;
    step(0);

    // Both columns have odd usefulness. Hold aging past an entire period.
    lookup = 1;
    request = 1;
    train_pc = 0;
    taken = 0;
    correct = 0;
    step(1);
    assert (hit == 2'b11 && counters[0] == 7 && usefulness == {2'd1, 2'd3});
    taken = 1;
    correct = 1;
    step(1);
    assert (counters[0] == 6 && usefulness[0] == 2);
    repeat (8) step(1);
    train_pc = 8;
    update_provider = 0;
    clear = 1;
    step(1);

    // Allocation is suppressed by column one's resident usefulness. Aging can use this edge.
    train_pc = 4;
    clear = 0;
    allocate = 1;
    step(0);
    assert (counters[0] == 7 && usefulness == {2'd1, 2'd3});
    train_pc = 0;
    allocate = 0;
    update_provider = 1;
    taken = 0;
    correct = 0;
    step(1);
    assert (counters[0] == 7 && usefulness == {2'd0, 2'd2});
    request = 0;
    step(0);
    assert (counters[0] == 6 && usefulness[0] == 1);

    // Allocate over the next due write, then leave this bank idle while another trains.
    repeat (5) step(0);
    train_pc = 8;
    request = 1;
    allocate = 1;
    update_provider = 0;
    step(1);
    allocate = 0;
    repeat (25) step(0);

    // A usefulness clear must preserve both predictions and the other slot.
    train_pc = 4;
    update_provider = 1;
    correct = 1;
    taken = 1;
    step(1);

    update_provider = 0;
    clear = 1;
    step(1);
    assert (hit == 2'b11 && usefulness[1] != 0);

    old_counters = counters;
    other_useful = usefulness[0];
    request = 0;
    step(0);
    assert (hit == 2'b11 && counters == old_counters && usefulness == {2'b00, other_useful});

    $display("PASS TAGE packed masks, training priority, deferred aging, read-old data and forwarding");
    $finish;
  end
  initial #1000 $fatal(1, "TAGE aging timeout");
endmodule
