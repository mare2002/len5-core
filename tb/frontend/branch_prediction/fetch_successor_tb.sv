// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module fetch_successor_tb;
  import len5_config_pkg::*;
  import fetch_pkg::*;
  import tb_fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.LEN5_MULTIPLE_ISSUES = 8;
    cfg.BP.DIR_PRED = BP_OFF;
    cfg.FETCH_MEM_DRAIN_ON_FLUSH = 1'b0;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  typedef logic [63:0] addr_t;
  bit clk, rst_n, flush, flush_only;
  always #5 clk = ~clk;

  logic priority_done;
  pc_gen_priority_case u_priority (.clk_i(clk), .done_o(priority_done));

  addr_t start_pc;
  bit train_l1, memory_response;
  logic memory_request, memory_ready;
  addr_t memory_address;
  compact_training_t request;

  fetch_stage #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(flush), .cfi_restart_i(flush), .cfi_cut_i('0),
    .target_train_i(request), .l1_train_valid_i(train_l1), .bp_train_meta_i('0),
    .bp_dir_train_valid_i(1'b0), .bp_dir_train_ready_o(), .restore_history_ptr_i('0),
    .history_resolve_i('0), .bp_train_history_ptr_i('0), .safe_frontier_i('0),
    .restore_ras_checkpoint_i('0), .instr_valid_i(memory_response), .instr_ready_i(1'b1),
    .instr_ready_o(memory_ready), .instr_valid_o(memory_request), .instr_we_o(),
    .instr_rdata_i({8{32'h00000013}}), .instr_addr_o(memory_address),
    .instr_except_raised_i('0), .instr_except_code_i('0),
    .issue_ready_i(1'b1), .issue_valid_o(), .issue_valid_instr_o(), .issue_instr_o(),
    .issue_pred_o(), .issue_cfi_base_o(), .issue_ras_checkpoint_o(), .issue_bp_meta_o(),
    .issue_history_ptr_o(), .issue_except_raised_o(), .issue_except_code_o(),
    .bu_pcgen_ready_o(), .bu_pcgen_valid_i(1'b0), .bu_res_i('0),
    .comm_except_raised_i(flush && !flush_only), .comm_except_pc_i(start_pc)
  );

  initial begin : check_packet_widths
    assert ($bits(dut.steering.targets) == 78 && $bits(dut.steering) == 91 &&
        $bits(dut.u_mem_if.fetch_metadata) == 62 && $bits(dut.u_mem_if.delayed_prediction) == 116 &&
        $bits(dut.raw) == 492) else $fatal(1, "Fetch metadata width");
  end

  task automatic train(addr_t pc, addr_t destination, bit l0, bit l1);
    request = compact_training('{valid: l0, kind: CF_JALR, pc: pc, taken: 1'b1, target: destination});
    train_l1 = l1;
    @(negedge clk);
    request.valid = 0;
    train_l1 = 0;
  endtask

  task automatic check_fetch(addr_t pc, addr_t followed, addr_t corrected, bit extended);
    start_pc = pc;
    @(negedge clk);
    flush = 0;
    @(negedge clk);
    assert (dut.l1_reply && dut.curr_pc == followed);
    assert (dut.gen_l1.use_extended == extended);
    assert (dut.l1_redirect == (followed != corrected));
    assert (dut.pcgen_memif_valid == (followed == corrected));
    if (followed != corrected) begin
      @(negedge clk);
      assert (dut.curr_pc == corrected);
    end
    flush = 1;
    @(negedge clk);
  endtask

  initial begin
    flush = 1;
    repeat (2) @(negedge clk);
    rst_n = 1;

    // Different slots, equal negative bundle-relative target, including RV64 wrap.
    train('h10, '1 - 3, 1, 0);
    train('h08, '1 - 3, 0, 1);
    check_fetch('h04, '1 - 3, '1 - 3, 0);
    train('h08, '1 - 7, 0, 1);
    check_fetch('h04, '1 - 3, '1 - 7, 0);

    // Same slot, equal negative offsets. A taken exit can also equal fall-through.
    train('h104, 'hc0, 1, 1);
    check_fetch('h104, 'hc0, 'hc0, 0);
    train('h208, 'h220, 0, 1);
    check_fetch('h204, 'h220, 'h220, 0);

    // A short L1-only override, followed by two EBTB corrections.
    train('h304, 'h704, 0, 1);
    check_fetch('h304, 'h320, 'h704, 0);
    train('h304, 'h2304, 1, 1);
    check_fetch('h304, 'h320, 'h2304, 1);
    train('h304, 64'h8000_0000_0000_2304, 1, 1);
    check_fetch('h304, 'h320, 64'h8000_0000_0000_2304, 1);

    // A distant source aliases the L1 tag and publishes the already followed address.
    train('h404, 'h400, 1, 0);
    train(64'h8000_0000_0000_0404, 'h400, 0, 1);
    check_fetch('h404, 'h400, 'h400, 1);

    // The L1 exit in slot 3 can steer only requests starting at or before it.
    train('h50c, 'h600, 0, 1);
    for (int slot = 0; slot < 8; slot++)
      check_fetch('h500 + 4 * addr_t'(slot), 'h520, slot <= 3 ? 'h600 : 'h520, 0);

    // Every interior start reads the same bundle. Its delayed answer restores the original lanes.
    for (int slot = 0; slot < 8; slot++) begin
      start_pc = 64'hffff_ffff_ffff_ffe0 + 64'(slot * 4);
      @(negedge clk);
      flush = 0;
      #1;
      assert (memory_request && memory_address == 64'hffff_ffff_ffff_ffe0);
      @(negedge clk);
      memory_response = 1;
      #1;
      assert (memory_ready);
      @(negedge clk);
      memory_response = 0;
      #1;
      assert (dut.raw_valid && dut.raw.bundle_pc == 64'hffff_ffff_ffff_ffe0 &&
          dut.raw.valid_instr == (8'hff << slot));
      flush = 1;
      @(negedge clk);
    end

    // An exception can flush the lookup before commit supplies the trap PC.
    start_pc = 'h304;
    @(negedge clk);
    flush = 0;
    @(negedge clk);
    assert (dut.l1_redirect && dut.curr_pc == 'h320);
    flush_only = 1;
    flush = 1;
    #1;
    assert (!dut.l1_redirect && !dut.gen_l1.lookup);
    @(negedge clk);
    assert (dut.curr_pc == 'h320);

    wait (priority_done);
    $display("PASS fetch successor agreement, redirect, wraparound and EBTB");
    $finish;
  end
endmodule

// Check each competing port through the registered PC, including under backpressure.
module pc_gen_priority_case (input logic clk_i, output bit done_o);
  bit rst_n, exception, recover, taken, predecode, l1, l0, ready;
  logic valid;
  logic [63:0] pc, expected;
  pc_gen dut (
    .clk_i, .rst_ni(rst_n), .comm_except_raised_i(exception), .comm_except_pc_i(64'h1000),
    .bu_res_valid_i(recover), .bu_res_i('{pc: 64'h2000, target: 64'h3000,
        mispredict: recover, taken: taken}),
    .fetch_target_o(),
      .predecode_redirect_i(predecode), .predecode_pc_i(64'h4000),
    .l1_redirect_i(l1), .l1_pc_i(64'h5000), .l1_offset_i(-64'd12),
    .l0_taken_i(l0), .l0_pc_i(64'h6000), .l0_offset_i(64'd20),
    .mem_ready_i(ready), .valid_o(valid), .bu_ready_o(), .pc_o(pc)
  );

  localparam int unsigned Bytes = 4 * len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_MULTIPLE_ISSUES;
  initial begin
    @(negedge clk_i);
    rst_n = 1;
    for (int pattern = 0; pattern < 128; pattern++) begin
      {exception, recover, taken, predecode, l1, l0, ready} = 7'(pattern);
      #1;
      assert (valid == !(exception || recover || predecode || l1));
      if (exception) expected = 'h1000;
      else if (recover) expected = taken ? 'h3000 : 'h2004;
      else if (predecode) expected = 'h4000;
      else if (l1) expected = 'h4ff4;
      else if (!ready) expected = pc;
      else if (l0) expected = 'h6014;
      else expected = (pc / 64'(Bytes) + 1) * 64'(Bytes);
      @(negedge clk_i);
      assert (pc == expected) else $fatal(1, "PC mux pattern %0d", pattern);
    end
    done_o = 1;
  end
endmodule
