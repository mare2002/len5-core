// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module bp_l0_tb;
  import fetch_pkg::*;
  import tb_fetch_pkg::*;
  logic clk = 1'b0;
  always #5 clk = ~clk;

  logic rst_n, write, taken, next_taken;
  logic [63:0] pc, target, next_target;
  logic [63:0] train_pc;
  cfi_kind_t kind;
  cfi_kind_t [3:0] predicted_kind;
  prediction_t [3:0] predictions;

  short_prediction_t [3:0] short_pred;
  for (genvar i = 0; i < 4; i++) begin : gen_reference_interface
    assign predicted_kind[i] = short_pred[i].kind;
    assign predictions[i] = '{pc: (pc & ~64'hf) + 64'(4*i), hit: short_pred[i].hit,
        taken: short_pred[i].taken, target: short_target((pc & ~64'hf) + 64'(4*i), short_pred[i].offset)};
  end

  logic [1:0] next_slot;
  assign next_target = predictions[next_slot].target;

  bp_l0 #(.Width(4), .Ways(2), .TagBits(8)) dut (
    .clk_i(clk), .rst_ni(rst_n), .lookup_tag_i(pc[11:4]), .active_i(4'b1111 << pc[3:2]),
    .prediction_o(short_pred), .next_taken_o(next_taken), .next_slot_o(next_slot),
    .train_i(compact_training('{write, kind, train_pc, taken, target}))
  );

  task automatic train(logic [63:0] from_pc, logic [63:0] destination,
                       cfi_kind_t instruction_kind, logic outcome);
    train_pc = from_pc;
    target = destination;
    kind = instruction_kind;
    taken = outcome;
    write = 1'b1;
    @(negedge clk);
    write = 1'b0;
  endtask

  initial begin
    pc = 64'h100;
    rst_n = 1'b0;
    @(negedge clk);
    rst_n = 1'b1;
    #1;
    assert (!next_taken);
    @(negedge clk);

    assert ($bits(dut.new_column.offset) == 11);

    // Both exact limits, including a negative displacement that wraps RV64.
    train(64'h104, 64'h1100, CF_BRANCH, 1'b1);
    train(64'h108, 64'hfffffffffffff108, CF_JALR, 1'b1);
    #1;
    assert (predictions[1].hit && predictions[1].target == 64'h1100);
    assert (predictions[2].hit && predictions[2].target == 64'hfffffffffffff108);
    @(negedge clk);
    train(64'h104, 64'h1104, CF_BRANCH, 1'b0);
    train(64'h108, 64'hfffffffffffff104, CF_JALR, 1'b1);
    #1;
    assert (!predictions[1].hit && !predictions[2].hit);
    @(negedge clk);

    // Targets use their own lane PC. Both columns share one bundle.
    train(64'h104, 64'h180, CF_BRANCH, 1'b1);
    train(64'h108, 64'h088, CF_JALR, 1'b1);
    #1;
    assert (next_taken && next_target == 64'h180 && predicted_kind[1] == CF_BRANCH);
    pc = 64'h108;
    #1;
    assert (next_taken && next_target == 64'h088 && predictions[2].pc == 64'h108);
    @(negedge clk);

    // The unencodable update clears the old column. A second out-of-range
    // value cannot create an alias for the surviving earlier column.
    train(64'h108, 64'h1108, CF_JALR, 1'b1);
    train(64'h10c, 64'h10e, CF_JAL, 1'b1);
    #1;
    assert (!next_taken && !predictions[2].hit && !predictions[3].hit);
    pc = 64'h100;
    #1;
    assert (next_taken && next_target == 64'h180);
    @(negedge clk);

    train(64'h104, 64'h180, CF_BRANCH, 1'b0);
    #1;
    assert (predictions[1].hit && !next_taken);
    @(negedge clk);
    train(64'h200, 64'h208, CF_JAL, 1'b1);
    train(64'h300, 64'h304, CF_JAL, 1'b1);
    #1;
    assert (!predictions[1].hit);
    pc = 64'h200;
    #1;
    assert (next_taken && next_target == 64'h208);
    pc = 64'h300;
    #1;
    assert (next_taken && next_target == 64'h304);

    $display("PASS L0 interior selection, signed offset endpoints, rejection, direction, and replacement");
    $finish;
  end
endmodule
