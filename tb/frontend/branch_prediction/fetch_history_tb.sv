// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

module fetch_history_tb #(
  parameter bit TestTage = 1'b0
);
  import len5_config_pkg::*;
  import fetch_pkg::*;
  import len5_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.BOOT_PC = 64'h100;
    cfg.LEN5_MULTIPLE_ISSUES = 2;
    cfg.BP.L0_EN = 1'b1;
    cfg.BP.L1_EN = 1'b0;
    cfg.BP.RAS_EN = 1'b0;
    cfg.BP.DIR_PRED = TestTage ? BP_TAGE : BP_GSHARE;
    cfg.BP.DIR_ROWS = 2;
    cfg.BP.HISTORY_BITS = 5;
    cfg.BP.TAGE_N = 2;
    cfg.BP.TAGE_TABLES[0] = '{2, 2, 3, 3, 2};
    cfg.BP.TAGE_TABLES[1] = '{2, 5, 4, 3, 2};
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_BP_META_T(Cfg) meta_t;
  `LEN5_BP_PTR_T(Cfg) history_ptr, first_ptr, train_ptr;

  bit clk, rst_n, flush;
  always #5 clk = ~clk;

  logic mem_enable, req_valid, req_ready, res_valid, res_ready;
  logic [ALEN-1:0] req_address, res_address;
  logic [1:0][ILEN-1:0] mem_words;
  logic out_valid, direct_correction;
  logic [1:0] out_slots;
  `LEN5_FETCH_PRED_T(Cfg) predictions;
  meta_t [1:0] metadata;
  logic train, train_ready;
  target_training_t training;
  meta_t train_meta, first_meta;
  int unsigned cycle, seen, prev_cycle;

  fetch_stage #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(flush),
    .cfi_restart_i(1'b0), .cfi_cut_i('0), .restore_history_ptr_i('0),
    .history_resolve_i('0), .bp_train_history_ptr_i(train_ptr),
    .target_train_i(tb_fetch_pkg::compact_training(training)), .l1_train_valid_i(1'b0),
    .bp_train_meta_i(train_meta), .bp_dir_train_valid_i(train), .bp_dir_train_ready_o(train_ready),
    .issue_ras_checkpoint_o(), .restore_ras_checkpoint_i('0), .safe_frontier_i('1),
    .instr_valid_i(res_valid), .instr_ready_o(res_ready), .instr_ready_i(req_ready),
    .instr_valid_o(req_valid), .instr_we_o(), .instr_rdata_i(mem_words), .instr_addr_o(req_address),
    .instr_except_raised_i('0), .instr_except_code_i('0),
    .issue_valid_o(out_valid), .issue_ready_i(1'b1), .issue_valid_instr_o(out_slots),
    .issue_instr_o(), .issue_pred_o(predictions), .issue_cfi_base_o(), .issue_bp_meta_o(metadata),
    .issue_history_ptr_o(history_ptr),
    .issue_except_raised_o(), .issue_except_code_o(),
    .bu_pcgen_ready_o(), .bu_pcgen_valid_i(1'b0), .bu_res_i('0),

    .comm_except_raised_i(flush), .comm_except_pc_i(Cfg.BOOT_PC)
  );
  assign direct_correction = dut.predecode_discard_younger;

  assign req_ready = mem_enable && (!res_valid || res_ready);
  always_ff @(posedge clk) begin
    if (!rst_n) res_valid <= 1'b0;
    else if (req_ready) res_valid <= req_valid;
    else if (res_ready) res_valid <= 1'b0;
    if (req_valid && req_ready) res_address <= req_address;
  end

  always_comb begin
    case (res_address)
      64'h100: mem_words = {32'h00000263, 32'h00000463}; // beq +4, beq +8
      64'h108: mem_words = {32'h00000013, 32'h00000463}; // nop, beq +8
      64'h110: mem_words = {32'h00000013, 32'h00000463};
      default: mem_words = {2{32'h00000013}};
    endcase
  end

  always @(posedge clk) begin
    if (!rst_n) begin
      cycle <= 0;
      seen <= 0;
      prev_cycle <= 0;
    end else begin
      cycle <= cycle + 1;
      if (out_valid && seen < 3) begin
        assert (!direct_correction);
        assert (predictions.first_pc == 64'h100 + 8 * 64'(seen));
        assert (metadata[0].dir_valid);
        assert (int'(history_ptr) == (seen == 0 ? 0 : seen + 1));
        if (TestTage) begin
          // Bundle A contributes NT,T. Bundle B contributes T from BIM.
          assert (out_slots == (seen == 1 ? 2'b01 : 2'b11));
          assert (predictions.taken[0] == (seen == 1));
        end else begin
          assert (out_slots == (seen == 2 ? 2'b01 : 2'b11));
          assert (predictions.taken[0] == (seen == 2));
        end
        if (seen == 0) begin
          assert (predictions.taken[1]);
          first_meta <= metadata[0];
          first_ptr <= history_ptr;
        end
        if (seen != 0) assert (cycle == prev_cycle + 1);
        prev_cycle <= cycle;
        seen <= seen + 1;
      end
    end
  end

`ifdef BP_TEST_TAGE_ALLOCATION
  always @(posedge clk) if (train && training.taken) begin
    assert (dut.gen_late_direction.u_history.next_q != first_ptr);
    assert (dut.gen_late_direction.gen_tage.u_direction.gen_table[1].u_table.apply_alloc);
    assert (dut.gen_late_direction.gen_tage.u_direction.gen_table[1].u_table.train_row == 0);
    assert (dut.gen_late_direction.gen_tage.u_direction.gen_table[1].u_table.train_tag == 0);
  end
`endif

  initial begin
    repeat (2) @(negedge clk);
    rst_n = 1;
    wait (train_ready);
    @(negedge clk);
    // Row zero, physical column zero learns not-taken from the initial value.
    train_meta = '{dir_counter: 2'b10, default: '0};
    training = '{pc: 64'h100, kind: CF_BRANCH, default: '0};
    train = 1;
    @(negedge clk);
    train = 0;
    mem_enable = 1;
    // Kill the first bundle while its SRAM answer is valid, then refetch it.
    wait (dut.issue_valid);
    @(negedge clk);
    assert (dut.late.bundle_pc == Cfg.BOOT_PC && dut.history_count == 2);
    flush = 1;
    #1;
    assert (!dut.bundle_accepted && !dut.gen_late_direction.lookup);
    @(negedge clk);
    assert (!dut.issue_valid && !out_valid && dut.next_cfi_q == 0 &&
        dut.gen_late_direction.u_history.next_q == 0);
    flush = 0;
    wait (seen == 3);
    if (TestTage) begin
      @(negedge clk);
      // An initially cold longer table is eligible for the first branch.
      assert (!first_meta.tage_provider_valid && first_meta.tage_alloc_valid);
      train_meta = first_meta;
      train_meta.tage_alloc = 1'b1;
      train_ptr = first_ptr;
      training.taken = 1'b1;
      train = 1;
      @(negedge clk);
      train = 0;
    end
    $display("PASS fetch %s original columns and consecutive bundle history forwarding",
        TestTage ? "TAGE" : "GShare");
    $finish;
  end

  initial begin
    #2000;
    $fatal(1, "fetch history timeout");
  end
endmodule
