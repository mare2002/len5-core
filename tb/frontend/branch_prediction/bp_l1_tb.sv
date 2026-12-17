// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module bp_l1_tb;
  import fetch_pkg::*;
  import tb_fetch_pkg::*;
  logic clk = 1'b0;
  always #5 clk = ~clk;
  logic rst_n, lookup;
  logic saved_valid = 1'b1;
  logic [63:0] pc;
  prediction_t [3:0] pred;
  target_training_t train;

  short_prediction_t [3:0] short_pred;
  logic [3:0] extended;
  logic [3:0][1:0] counters;
  logic way;
  aligned_pc_t ext_target;
  logic [63:0] launch_pc;
  always @(posedge clk) if (lookup) launch_pc <= pc;
  for (genvar i = 0; i < 4; i++) begin : gen_reference_interface
    wire [63:0] lane_pc = (launch_pc & ~64'hf) + 64'(4*i);
    assign pred[i] = '{pc: lane_pc, hit: short_pred[i].hit, taken: short_pred[i].taken,
        target: extended[i] ? {ext_target, 2'b0} : short_target(lane_pc, short_pred[i].offset)};
  end

  bp_l1 #(.Width(4), .Sets(2), .Ways(2), .TagBits(8), .Extended(1)) dut (
    .clk_i(clk), .rst_ni(rst_n), .lookup_i(lookup), .lookup_pc_i(pc),
    .prediction_o(short_pred), .extended_o(extended), .extended_target_o(ext_target), .train_i(compact_training(train)),
    .way_o(way), .counters_o(counters), .saved_way_i('0), .saved_counter_valid_i(saved_valid), .saved_counter_i(2'b11)
  );

  assert property (@(posedge clk) disable iff (!rst_n) $onehot0(dut.lookup_hits));
  assert property (@(posedge clk) disable iff (!rst_n)
      dut.u_payload.read_en_i == (lookup && (|dut.lookup_hits)));
  assert property (@(posedge clk) disable iff (!rst_n)
      dut.u_payload.read_en_i |-> dut.u_payload.read_addr_i == {pc[4], dut.lookup_hits[1]});
  assert property (@(posedge clk) disable iff (!rst_n)
      dut.u_payload.write_en_i |-> dut.u_payload.write_addr_i == {train.pc[4], dut.write_way});
  assert property (@(posedge clk) disable iff (!rst_n)
      dut.u_payload.write_en_i && dut.train_hit |-> $onehot(dut.u_payload.write_mask_i));

  task automatic tick();
    @(posedge clk);
    @(negedge clk);
  endtask

  task automatic write(logic [63:0] from_pc, logic [63:0] target,
                       cfi_kind_t kind = CF_JALR, bit taken = 1'b1);
    train = '{valid: 1'b1, kind: kind, pc: from_pc, taken: taken, target: target};
    tick();
    train.valid = 1'b0;
  endtask

  task automatic train_branch(logic [63:0] from_pc, bit taken);
    write(from_pc, from_pc + 8, CF_BRANCH, taken);
  endtask

  task automatic predict(logic [63:0] from_pc);
    lookup = 1;
    pc = from_pc;
    tick();
    lookup = 0;
  endtask

  initial begin
    tick();
    rst_n = 1;
    write(64'h104, 64'h4000);
    predict(64'h104);
    assert (pred[1].hit && pred[1].target == 64'h4000 && pred[1].pc == 64'h104);
    // A local jump in the same row leaves the far target in the single-entry EBTB.
    write(64'h10c, 64'h108);
    predict(64'h100);
    assert (extended[1] && pred[1].target == 64'h4000);
    assert (pred[3].hit && !extended[3] && pred[3].target == 64'h108 && counters[3] == 2'b10);
    write(64'h108, 64'h8000);
    predict(64'h104);
    assert (!pred[1].hit && pred[2].hit && pred[2].target == 64'h8000);

    // Parallel lookup/write sees the coherent old directory, data and EBTB owner.
    lookup = 1;
    pc = 64'h100;
    write(64'h108, 64'h10c);
    assert (pred[2].hit && pred[2].target == 64'h8000);
    predict(64'h100);
    assert (pred[2].hit && pred[2].target == 64'h10c);

    write(64'h124, 64'h0100);
    write(64'h144, 64'ha000);
    predict(64'h100);
    assert (!pred[1].hit && !pred[2].hit);
    predict(64'h120);
    assert (pred[1].hit && pred[1].target == 64'h100);
    predict(64'h140);
    assert (pred[1].hit && pred[1].target == 64'ha000);
    // The L1 partial tag determines the source precision.
    predict(64'h8000_0000_0000_0140);
    assert (pred[1].hit && pred[1].target == 64'ha000);

    // The residual set bit and the way each distinguish otherwise identical columns.
    write(64'h154, 64'h8000_0000_0000_a000);
    predict(64'h140);
    assert (!pred[1].hit);
    predict(64'h150);
    assert (pred[1].hit && pred[1].target == 64'h8000_0000_0000_a000);
    write(64'h174, 64'hffff_ffff_ffff_e000);
    predict(64'h150);
    assert (!pred[1].hit);
    predict(64'h170);
    assert (pred[1].hit && pred[1].target == 64'hffff_ffff_ffff_e000);

    // Leave a far payload orphaned, reuse its L1 coordinate and publish a new target.
    write(64'h174, 64'h178);
    predict(64'h170);
    assert (pred[1].hit && !extended[1] && pred[1].target == 64'h178);
    write(64'h194, 64'h198);
    write(64'h1b0, 64'h1b4);
    predict(64'h1b0);
    assert (!pred[1].hit);
    write(64'h1b4, 64'h1000_0000_0000_0000);
    predict(64'h1b0);
    assert (pred[1].hit && extended[1] && pred[1].target == 64'h1000_0000_0000_0000);
    // Two slots in one row forward independently. A jump invalidates only its slot.
    rst_n = 0;
    tick();
    rst_n = 1;
    saved_valid = 0;
    train_branch('h100, 0);
    train_branch('h104, 1);
    saved_valid = 1;
    train_branch('h100, 1);
    predict('h100);
    assert (counters[0] == WT && counters[1] == WT);

    write('h100, 'h108);
    train_branch('h104, 0);
    train_branch('h100, 0);  // The saved ST counter now supplies slot zero.
    predict('h100);
    assert (counters[0] == WT && counters[1] == WNT);

    // Saturation at both limits, even when the prediction-time counter is stale.
    repeat (4) train_branch('h100, 1);
    repeat (4) train_branch('h104, 0);
    predict('h100);
    assert (counters[0] == ST && counters[1] == SNT);

    // A hit keeps the insertion toggle. C evicts A, so training A uses its saved ST.
    rst_n = 0;
    tick();
    rst_n = 1;
    saved_valid = 0;
    train_branch('h100, 0);  // A
    train_branch('h104, 0);  // B
    train_branch('h100, 0);  // A reaches SNT
    train_branch('h108, 1);  // C
    saved_valid = 1;
    train_branch('h100, 0);
    predict('h100);
    assert (counters[0] == WT);
    // This tag allocates way one. A saved counter for way zero cannot seed its second column.
    train_branch('h120, 1);
    train_branch('h124, 0);
    predict('h120);
    assert (counters[1] == WNT);

    // Emptying the only column does not free a way or advance replacement.
    rst_n = 0;
    tick();
    rst_n = 1;
    saved_valid = 0;
    assert ($bits(dut.write_column) == 14);
    write('h100, 'h110);
    write('h100, 'h102);
    write('h120, 'h130);
    predict('h120);
    assert (way == 1 && pred[0].hit);
    write('h100, 'h118);
    predict('h100);
    assert (way == 0 && pred[0].target == 'h118);

    // Way zero and way one of the same set now occupy different rows.
    lookup = 1;
    train = '{valid: 1'b1, kind: CF_JAL, pc: 'h128, taken: 1'b1, target: 'h138};
    #1;
    assert (dut.u_payload.read_en_i && dut.u_payload.write_en_i);
    assert (dut.u_payload.read_addr_i == 2'b00 && dut.u_payload.write_addr_i == 2'b01);
    assert (dut.u_payload.write_mask_i == 4'b0100);
    tick();
    train.valid = 0;
    assert (way == 0 && pred[0].hit && pred[0].target == 'h118);
    predict('h120);
    assert (way == 1 && pred[0].hit && pred[0].target == 'h130);
    assert (pred[2].hit && pred[2].target == 'h138);

    // Replacement returns the old row. A subsequent miss skips the payload read.
    pc = 'h100;
    lookup = 1;
    write('h140, 'h150);
    assert (pred[0].hit && pred[0].target == 'h118);
    #1;
    assert (!dut.u_payload.read_en_i);
    tick();
    assert (!pred[0].hit);
    pc = 'h120;
    #1;
    assert (dut.u_payload.read_en_i && dut.lookup_hits == 2'b10);
    tick();
    assert (pred[0].hit && pred[0].target == 'h130);
    assert (pred[2].hit && pred[2].target == 'h138);
    lookup = 0;
    write('h160, 'h170);
    assert (pred[0].hit && pred[0].target == 'h130);
    predict('h160);
    assert (way == 1 && pred[0].hit && !pred[2].hit);

    // Both displacement endpoints and the extended form retain the JAL kind.
    write('h16c, 'h1168, CF_JAL);
    predict('h160);
    assert (short_pred[3].kind == CF_JAL && !extended[3] && pred[3].target == 'h1168);
    write('h16c, 64'hffff_ffff_ffff_f16c, CF_JAL);
    predict('h160);
    assert (short_pred[3].kind == CF_JAL && !extended[3] && pred[3].target == train.target);
    write('h16c, 'h116c, CF_JAL);
    predict('h160);
    assert (short_pred[3].kind == CF_JAL && extended[3] && pred[3].target == train.target);

    // Exercise the extended column encoding directly at the training interface.
    write('h16c, 'h116c, CF_BRANCH, 1'b0);
    predict('h160);
    assert (extended[3] && short_pred[3].kind == CF_BRANCH && !pred[3].taken && counters[3] == WNT);
    train_branch('h16c, 1);
    predict('h160);
    assert (!extended[3] && pred[3].taken && counters[3] == WT && pred[3].target == 'h174);

    $display("PASS L1 set and way addressing, column masks, replacement, extended ownership and read-old collision");
    $finish;
  end
endmodule
