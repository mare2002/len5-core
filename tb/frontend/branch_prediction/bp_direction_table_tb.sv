// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

module bp_direction_table_tb;
  bit clk, rst_n;
  always #5 clk = ~clk;
  logic lookup, predict_valid, train, ready;
  logic [1:0] lookup_row, train_row;
  logic column, taken;
  logic [1:0][1:0] counters;
  logic [3:0][2:0] initial_counters;
  for (genvar state = 0; state < 4; state++) begin : gen_initial
    bp_direction_table #(.Rows(4), .Columns(1), .CounterBits(3), .InitialState(2'(state))) u_initial (
      .clk_i(clk), .rst_ni(rst_n), .lookup_i(lookup), .lookup_row_i(lookup_row),
      .prediction_valid_o(), .prediction_counters_o(initial_counters[state]),
      .train_valid_i(1'b0), .train_ready_o(), .train_row_i('0),
      .train_slot_i(1'b0), .train_counter_i('0), .train_taken_i(1'b0)
    );
  end

  bp_direction_table #(.Rows(4), .Columns(2), .CounterBits(2)) dut (
    .clk_i(clk), .rst_ni(rst_n), .lookup_i(lookup), .lookup_row_i(lookup_row),
    .prediction_valid_o(predict_valid), .prediction_counters_o(counters),
    .train_valid_i(train), .train_ready_o(ready), .train_row_i(train_row),
    .train_slot_i(column), .train_counter_i(2'b10), .train_taken_i(taken)
  );

  task automatic tick();
    @(negedge clk);
    #1;
  endtask

  task automatic write_counter(logic [1:0] row, bit slot, bit outcome);
    train_row = row;
    column = slot;
    taken = outcome;
    train = 1;
    tick();
    train = 0;
  endtask

  initial begin
    repeat (2) tick();
    rst_n = 1;
    do tick(); while (!ready);

    lookup = 1;
    lookup_row = '0;
    write_counter(2'd0, 0, 0);
    assert (predict_valid && counters == 4'b1010);
    assert (initial_counters == {3'd7, 3'd4, 3'd3, 3'd0});
    write_counter(2'd0, 0, 0); // The saved snapshot was 2 on both transactions.
    assert (counters == 4'b1001);
    tick();
    assert (counters == 4'b1000);

    // Two other coordinates evict the old update. The stale saved value can now be used.
    write_counter(2'd0, 1, 1);
    write_counter(2'd1, 0, 1);
    write_counter(2'd0, 0, 0);
    tick();
    assert (counters == 4'b1101);
    $display("PASS counter snapshots, bounded bypass eviction, masks and read-old collisions");
    $finish;
  end
  initial #1000 $fatal(1, "direction counter timeout");
endmodule
