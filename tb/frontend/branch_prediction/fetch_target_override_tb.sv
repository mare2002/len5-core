`include "len5_typedef.svh"
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

module fetch_target_override_tb;
  import len5_config_pkg::*;
  import fetch_pkg::*;
  import len5_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.BOOT_PC = 64'h104;
    cfg.LEN5_MULTIPLE_ISSUES = 4;
    cfg.FETCH_MEM_DRAIN_ON_FLUSH = 1'b0;
    cfg.BP.L0_EN = 1'b1;
    cfg.BP.L1_EN = 1'b1;
    cfg.BP.DIR_PRED = BP_OFF;
    cfg.BP.RAS_EN = 1'b0;
    return build_config(cfg);
  endfunction
  localparam len5_cfg Cfg = test_config();

  bit clk, rst_n, flush;
  always #5 clk = ~clk;
  bit bypass_equal, bypass_correct, bypass_stalled;
  fetch_reply_bypass_case #(.Equal(1)) u_equal (.clk, .done(bypass_equal));
  fetch_reply_bypass_case u_correct (.clk, .done(bypass_correct));
  fetch_reply_bypass_case #(.Stall(1)) u_stalled (.clk, .done(bypass_stalled));
  logic req_valid, req_ready, res_valid, res_ready;
  logic [ALEN-1:0] req_addr, oldest_response_pc;
  logic [3:0][ILEN-1:0] words;
  logic out_valid, local_cut, l1_update;
  logic [3:0] out_slots;
  `LEN5_FETCH_PRED_T(Cfg) pred;
  target_training_t training;
  int unsigned cycle, received;
  bit sent_l1, sent_corrected, saw_local_cut;
  typedef struct packed {
    logic [ALEN-1:0] pc;
    int unsigned due;
  } memory_request_t;
  memory_request_t pending[$];

  fetch_stage #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(flush),
    .cfi_restart_i(flush), .cfi_cut_i('1), .target_train_i(tb_fetch_pkg::compact_training(training)),
    .l1_train_valid_i(l1_update),
    .bp_train_meta_i('0), .bp_dir_train_valid_i(1'b0), .bp_dir_train_ready_o(), .restore_history_ptr_i('0), .history_resolve_i('0), .bp_train_history_ptr_i('0),
    .issue_ras_checkpoint_o(), .restore_ras_checkpoint_i('0), .safe_frontier_i('1),
    .instr_valid_i(res_valid), .instr_ready_i(req_ready), .instr_ready_o(res_ready),
    .instr_valid_o(req_valid), .instr_we_o(), .instr_rdata_i(words), .instr_addr_o(req_addr),
    .instr_except_raised_i('0), .instr_except_code_i('0),
    .issue_ready_i(1'b1), .issue_valid_o(out_valid), .issue_valid_instr_o(out_slots),
    .issue_instr_o(), .issue_pred_o(pred), .issue_cfi_base_o(), .issue_bp_meta_o(), .issue_history_ptr_o(),
    .issue_except_raised_o(), .issue_except_code_o(),
    .bu_pcgen_ready_o(), .bu_pcgen_valid_i(1'b0), .bu_res_i('0),

    .comm_except_raised_i(flush), .comm_except_pc_i(64'h104)
  );
  assign local_cut = dut.predecode_discard_younger;

  initial begin : check_packet_widths
    assert ($bits(dut.steering.targets) == 77 && $bits(dut.steering) == 85 &&
        $bits(dut.u_mem_if.fetch_metadata) == 62 && $bits(dut.u_mem_if.delayed_prediction) == 98 &&
        $bits(dut.raw) == 318) else $fatal(1, "Fetch metadata width");
  end

  always @(negedge clk) begin
    res_valid = pending.size() > 0 && pending[0].due <= cycle;
    oldest_response_pc = res_valid ? pending[0].pc : '0;
    words = {4{32'h00000013}};
    if (oldest_response_pc == 64'h100) words[1] = 32'h00050067; // jalr x0, x10, 0
  end

  always @(posedge clk) begin
    if (!rst_n || flush) begin
      cycle = 0;
      pending.delete();
    end else begin
      cycle++;
      if (res_valid && res_ready) void'(pending.pop_front());
      if (req_valid && req_ready) begin
        pending.push_back('{req_addr, cycle + 4});
        if (req_addr == 64'h140) sent_l1 = 1;
        if (req_addr == 64'h120) begin
          assert (saw_local_cut);
          sent_corrected = 1;
        end
      end
      saw_local_cut |= local_cut;
      if (out_valid) begin
        if (received == 0) begin
          assert (out_slots == 4'b0001 && pred.first_pc == 64'h104);
          assert (pred.taken[0] && {pred.indirect_target, 2'b0} == 64'h120);
        end else if (received == 1) begin
          assert (out_slots == 4'b1111 && pred.first_pc == 64'h120);
        end
        received++;
      end
    end
  end

  initial begin
    repeat (2) @(negedge clk);
    rst_n = 1;
    training = '{valid: 1'b1, kind: CF_JALR, pc: 64'h104, taken: 1'b1, target: 64'h120};
    @(negedge clk);
    training = '{valid: 1'b0, kind: CF_BRANCH, pc: 64'h104, taken: 1'b1, target: 64'h140};
    l1_update = 1;
    @(negedge clk);
    l1_update = 0;
    flush = 1;
    @(negedge clk);
    flush = 0;
    req_ready = 1;

    wait (received == 2);
    assert (bypass_equal && bypass_correct && bypass_stalled);
    assert (sent_l1 && sent_corrected && saw_local_cut);
    $display("PASS L1 overrides L0 then late predecode restores the matching kind and drains younger owners");
    $finish;
  end

  initial begin
    #2000;
    $fatal(1, "fetch override timeout");
  end
endmodule

// A synchronous bus can return the very request whose L1 result is bypassing.
module fetch_reply_bypass_case #(parameter bit Equal = 0, Stall = 0) (input bit clk, output bit done);
  import fetch_pkg::*;
  import tb_fetch_pkg::*;
  import len5_config_pkg::*;
  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.LEN5_MULTIPLE_ISSUES = 4;
    cfg.BOOT_PC = 'h100;
    cfg.BP.DIR_PRED = BP_OFF;
    cfg.BP.L0_EN = 1;
    cfg.BP.L1_EN = 1;
    cfg.FETCH_REQ_SPILL_SKIP = 1;
    cfg.FETCH_ANS_SPILL_SKIP = 1;
    cfg.FETCH_MEM_DRAIN_ON_FLUSH = 0;
    return build_config(cfg);
  endfunction
  localparam len5_cfg Cfg = test_config();
  localparam logic [63:0] Far = 64'h8123_4567_1234_8000;
  localparam logic [63:0] Source = Stall ? 64'h120 : 64'h100;
  localparam logic [63:0] Near = Source + 64;
  logic rst_n, flush, train_l1, response, request, cut, ready;
  logic [63:0] address, returned;
  logic [3:0][31:0] words;
  compact_training_t train;

  always_ff @(posedge clk) begin
    response <= rst_n && !flush && request;
    if (request) returned <= address;
  end
  always_comb begin
    words = {4{32'h00000013}};
    if (returned == Source) words[0] = Equal ? 32'h0400006f : 32'h00010067;
  end
  fetch_stage #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(flush), .cfi_restart_i(flush), .cfi_cut_i('0),
    .target_train_i(train), .l1_train_valid_i(train_l1), .bp_train_meta_i('0),
    .bp_dir_train_valid_i(1'b0), .bp_dir_train_ready_o(), .restore_history_ptr_i('0),
    .history_resolve_i('0), .bp_train_history_ptr_i('0), .safe_frontier_i('0),
    .restore_ras_checkpoint_i('0), .instr_valid_i(response), .instr_ready_i(1'b1),
    .instr_ready_o(), .instr_valid_o(request), .instr_we_o(), .instr_rdata_i(words),
    .instr_addr_o(address), .instr_except_raised_i('0),
    .instr_except_code_i('0), .issue_ready_i(ready), .issue_valid_o(), .issue_valid_instr_o(),
    .issue_instr_o(), .issue_pred_o(), .issue_cfi_base_o(), .issue_bp_meta_o(),
    .issue_history_ptr_o(), .issue_except_raised_o(), .issue_except_code_o(),
    .issue_ras_checkpoint_o(), .bu_pcgen_ready_o(), .bu_pcgen_valid_i(1'b0), .bu_res_i('0),
    .comm_except_raised_i(flush), .comm_except_pc_i(64'h100)
  );
  assign cut = dut.predecode_discard_younger;

  initial begin
    flush = 1;
    ready = !Stall;
    repeat (2) @(negedge clk);
    rst_n = 1;
    train = compact_training('{valid:1, pc:Source, target:Near, kind:CF_JALR, taken:1});
    @(negedge clk);
    train = compact_training('{valid:0, pc:Source, target:Far, kind:CF_JALR, taken:1});
    train_l1 = 1;
    @(negedge clk);
    train_l1 = 0;
    flush = 0;
    repeat (Stall ? 3 : 1) @(negedge clk);
    assert (dut.predecode_reply && dut.curr_pc == Near);
    if (Stall) begin
      assert (!cut && !dut.spill_ready);
      repeat (2) begin
        @(negedge clk);
        assert (!cut && dut.predecode_redirect_valid && dut.predecode_redirect_pc == Far);
      end
      ready = 1;
      wait (cut);
    end
    assert (cut == !Equal);
    if (Equal) assert (request && address == Near);
    @(posedge clk); // The PC update samples the accepted correction on this edge.
    @(negedge clk);
    if (!Equal) assert (request && address == Far);
    done = 1;
  end
endmodule
