`include "len5_typedef.svh"
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module fetch_path_case #(parameter bit Drain = 1'b1) (
  input logic clk_i,
  output logic done_o
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.BOOT_PC = 64'h104;
    user_cfg.LEN5_MULTIPLE_ISSUES = 4;
    user_cfg.FETCH_MEMIF_FIFO_DEPTH = 4;
    user_cfg.FETCH_MEM_DRAIN_ON_FLUSH = Drain;
    user_cfg.BP.L0_EN = 1'b0;
    user_cfg.BP.L1_EN = 1'b0;
    user_cfg.BP.DIR_PRED = BP_OFF;
    user_cfg.BP.RAS_EN = 1'b0;
    return build_config(user_cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();

  logic rst_n = 1'b0;
  logic req, req_ready, res_valid, res_ready, output_valid, output_ready;
  logic correction;
  logic [3:0] lane_valid;
  logic [63:0] address, response_address;
  logic [3:0][31:0] words;
  `LEN5_FETCH_PRED_T(Cfg) pred;
  int unsigned elapsed, received, corrections;

  fetch_stage #(.Len5Cfg(Cfg)) dut (
    .clk_i, .rst_ni(rst_n), .flush_i(1'b0),
    .cfi_restart_i(1'b0),
    .cfi_cut_i('0),
    .target_train_i('0),
    .l1_train_valid_i(1'b0),
    .issue_cfi_base_o(),
    .issue_ras_checkpoint_o(), .restore_ras_checkpoint_i('0), .safe_frontier_i('1),
    .issue_bp_meta_o(), .issue_history_ptr_o(), .bp_dir_train_ready_o(),
    .bp_train_meta_i('0), .bp_dir_train_valid_i(1'b0), .restore_history_ptr_i('0), .history_resolve_i('0), .bp_train_history_ptr_i('0),
    .instr_valid_i(res_valid), .instr_ready_i(req_ready), .instr_ready_o(res_ready),
    .instr_valid_o(req), .instr_we_o(), .instr_addr_o(address),
    .instr_rdata_i(words), .instr_except_raised_i('0), .instr_except_code_i('0),
    .issue_ready_i(output_ready), .issue_valid_o(output_valid),
    .issue_valid_instr_o(lane_valid), .issue_instr_o(), .issue_pred_o(pred),
    .issue_except_raised_o(), .issue_except_code_o(),
    .bu_pcgen_ready_o(), .bu_pcgen_valid_i(1'b0),
    .bu_res_i('0),
 .comm_except_raised_i(1'b0), .comm_except_pc_i('0)
  );
  assign correction = dut.predecode_discard_younger;

  assign req_ready = !res_valid || res_ready;
  assign output_ready = elapsed >= 14;
  assign words = response_address == 64'h100 ?
      {32'h00000013, 32'h0380006f, 32'h00000013, 32'h00000013} : {4{32'h00000013}};

  always @(posedge clk_i) begin
    if (!rst_n) begin
      res_valid <= 1'b0;
      elapsed <= 0;
    end else begin
      elapsed <= elapsed + 1;
      if (req_ready) begin
        res_valid <= req;
        if (req) response_address <= address;
      end
    end
  end

  function automatic logic [63:0] expected_pc(int unsigned index);
    case (index)
      0: return 64'h104;
      1: return 64'h108;
      default: return 64'h140 + ((64'(index) - 64'd2) << 2);
    endcase
  endfunction

  always @(posedge clk_i) begin
    if (rst_n && !done_o) begin
      if (correction) corrections++;
      if (output_ready && output_valid) begin
        for (int i = 0; i < 4; i++) begin
          if (lane_valid[i]) begin
            assert (pred.first_pc + 64'(4*i) == expected_pc(received))
              else $fatal(1, "unexpected delivered PC %h at index %0d", pred.first_pc + 64'(4*i), received);
            assert (pred.taken[i] == (received == 1));
            received++;
          end
        end
      end
      if (received >= 10) begin
        assert (corrections == 1);
        done_o = 1'b1;
      end
    end
  end

  initial begin
    repeat (3) @(negedge clk_i);
    rst_n = 1'b1;
  end
endmodule

module fetch_path_tb;
  logic clk = 1'b0;
  wire drain_done, cancel_done;
  always #5 clk = ~clk;
  fetch_path_case #(.Drain(1'b1)) drain (.clk_i(clk), .done_o(drain_done));
  fetch_path_case #(.Drain(1'b0)) cancel (.clk_i(clk), .done_o(cancel_done));
  initial begin
    wait (drain_done && cancel_done);
    $display("PASS revised fetch path, interior start, local correction and backpressure in both flush modes");
    $finish;
  end
  initial #2000 $fatal(1, "fetch path timeout");
endmodule
