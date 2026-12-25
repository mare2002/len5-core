// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module branch_result_ownership_case #(
  parameter bit Bypass = 1'b0,
  parameter bit Indirect = 1'b0,
  parameter bit Correct = 1'b0,
  parameter bit Conditional = 1'b0,
  parameter bit Fault = 1'b0,
  parameter bit Cancel = 1'b0
) (
  input logic clk_i,
  output bit done_o
);
  import len5_config_pkg::*;
  import expipe_pkg::*;
  import fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH = 4;
    cfg.BU_ISSUE_WIDTH = 2;
    cfg.BU_USE_FIFO = 1'b1;
    cfg.BU_FIFO_DEPTH = 4;
    cfg.BU_SPILL_SKIP = Bypass;
    return build_config(cfg);
  endfunction
  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_OP_DATA_T(Cfg) op_t;
  typedef `LEN5_ROB_IDX_T(Cfg) rob_t;
  typedef `LEN5_CFI_ID_T(Cfg) id_t;
  typedef `LEN5_CDB_DATA_T(Cfg) result_t;
  typedef `LEN5_BRANCH_EXEC_T(Cfg) execute_t;

  bit rst_n, flush, consume, reissue, redirect_ready;
  logic redirect, cdb_valid;
  logic [3:0] offer, ready;
  rob_t [3:0] rob_id;
  id_t [3:0] cfi_id;
  logic [3:0][63:0] pc;
  eu_ctl_t [3:0] commands;
  localparam logic [63:0] Base = Indirect ? 64'hfedc_ba98_7654_3120 : 64'h120;
  localparam logic [63:0] Target = Base + ((Conditional || Fault) ? 64'd2 : 64'd0);
  localparam bit Taken = !Conditional || Fault;
  op_t [3:0] operands, predictions;
  execute_t executed;
  result_t cdb;
  resolution_t restart;
  id_t restart_cfi;
  typedef `LEN5_BRANCH_WRITEBACK_T(rob_t) branch_writeback_t;
  branch_writeback_t writeback;
  int unsigned executions, completions;

  branch_unit #(.Len5Cfg(Cfg)) dut (
    .clk_i, .rst_ni(rst_n), .flush_i(flush), .fe_pcgen_ready_i(redirect_ready),
    .block_mode_i(1'b0), .issue_block_i('0), .kill_i('0),
    .merge_i(1'b0), .absorbed_i('0), .survivor_i('0),
    .fe_bpu_valid_o(), .fe_pcgen_valid_o(redirect), .branch_exec_o(executed), .fe_res_o(restart),
    .fe_restart_cfi_o(restart_cfi), .branch_writeback_o(writeback),
    .fe_call_confirm_o(), .fe_ret_confirm_o(), .fe_link_addr_o(),
    .issue_valid_i(offer), .issue_ready_o(ready), .issue_eu_ctl_i(commands),
    .issue_rs1_i(operands), .issue_rs2_i(predictions),
    .issue_imm_value_i({{3{64'd32}}, (Conditional && !reissue) ? 64'd34 : 64'd32}),
    .issue_dest_rob_idx_i(rob_id), .issue_cfi_id_i(cfi_id), .issue_curr_pc_i(pc),
    .issue_pred_taken_i({2'b00, Correct, Indirect || reissue}), .issue_mis_o(),
    .cdb_ready_i(consume), .cdb_valid_i(1'b0), .cdb_valid_o(cdb_valid), .cdb_data_i('0), .cdb_data_o(cdb)
  );

  always @(posedge clk_i) begin
    if (rst_n) begin
      if (executed.valid) begin
        assert (!flush);
        if (reissue || executions == 1) begin
          assert (executions == 1 && executed.rob_idx == rob_t'(3));
          assert (dut.rs_bu_cfi_id == (reissue ? id_t'(12) : id_t'(11)));
          assert (dut.rs_bu_curr_pc == 64'h104 && executed.taken && !executed.fault);
        end else begin
          assert (executions == 0 && executed.rob_idx == rob_t'(2));
          assert (dut.rs_bu_curr_pc == 64'h100 && executed.taken == Taken && executed.fault == Fault);
        end
        executions++;
      end
      assert (writeback.valid == (cdb_valid && consume && !flush));
      if (writeback.valid) begin
        assert (writeback.rob_idx == cdb.rob_idx);
        if (reissue || completions == 1) begin
          assert (completions == 1 && cdb.rob_idx == rob_t'(3) && cdb.res_value == 64'h108);
          assert (writeback.pc == 64'h104 && writeback.target == 64'h124 && writeback.taken);
        end else begin
          assert (completions == 0 && cdb.rob_idx == rob_t'(2));
          assert (writeback.pc == 64'h100 && writeback.target == Target && writeback.taken == Taken);
          assert (cdb.except_raised == Fault);
          if (Fault) begin
            assert (cdb.except_code == len5_pkg::E_I_ADDR_MISALIGNED && cdb.res_value == Target);
          end else begin
            assert (cdb.res_value == 64'h104);
            assert ((cdb.except_code == len5_pkg::E_MISPREDICTION) == !Correct);
          end
        end
        completions++;
      end
    end
  end

  initial begin : stimulus
    repeat (2) @(negedge clk_i);
    rst_n = 1;
    operands = '{default: '{ready: 1'b1, default: '0}};
    predictions = operands;
    operands[0].value = Target - 64'd31; // The nonzero immediate leaves bit zero set.
    predictions[0].value = Correct ? Target : Target ^ 64'h1000_0000_0000;
    if (Conditional) predictions[0].value = Fault ? operands[0].value : '0;
    commands[0].bu = Indirect ? BU_JALR : Conditional ? BU_BEQ : BU_JAL;
    commands[1].bu = BU_JAL;
    rob_id[0] = rob_t'(2);
    rob_id[1] = rob_t'(3);
    cfi_id[0] = id_t'(10);
    cfi_id[1] = id_t'(11);
    pc[0] = 64'h100;
    pc[1] = 64'h104;
    offer = 4'b0011;
    wait ((ready & offer) == offer);
    @(negedge clk_i);
    offer = '0;
    if (!Correct) begin
      wait (redirect);
      repeat (4) begin
        @(negedge clk_i);
        assert (redirect && restart_cfi == id_t'(10));
        assert (restart.pc == 64'h100 && restart.target == Target && restart.mispredict);
        assert (executions == 1 && completions == 0);
      end
      if (Cancel) begin
        flush = 1;
        @(negedge clk_i);
        flush = 0;
        redirect_ready = 1;
        consume = 1;
        repeat (4) @(negedge clk_i);
        assert (!redirect && restart_cfi == '0 && completions == 0 && executions == 1);
        $display("PASS backend flush cancels a stalled branch redirect and writeback");
        done_o = 1;
        disable stimulus;
      end else redirect_ready = 1;
    end else begin
      wait (executions == 2);
      assert (!redirect);
    end
    repeat (4) @(negedge clk_i);
    consume = 1;
    wait (completions == (Correct ? 2 : 1));
    @(negedge clk_i);
    flush = 1;
    @(negedge clk_i);
    flush = 0;
    repeat (8) @(negedge clk_i);
    assert (executions == (Correct ? 2 : 1) && completions == executions);
    if (!Correct) begin
      // Reissue the squashed second instruction with the same ROB slot and PC.
      reissue = 1;
      commands[0].bu = BU_JAL;
      rob_id[0] = rob_t'(3);
      cfi_id[0] = id_t'(12);
      pc[0] = 64'h104;
      offer = 4'b0001;
      wait (ready[0]);
      @(negedge clk_i);
      offer = '0;
      wait (completions == 2);
      repeat (4) @(negedge clk_i);
      assert (executions == 2 && completions == 2);
    end
    $display("PASS branch result and restart across squash, bypass=%0b indirect=%0b correct=%0b fault=%0b", Bypass, Indirect, Correct, Fault);
    done_o = 1;
  end
endmodule

module branch_result_ownership_tb;
  bit clk;
  wire [7:0] done;
  always #5 clk = ~clk;

  branch_result_ownership_case #(.Bypass(1'b0)) buffered (
    .clk_i (clk),
    .done_o(done[0])
  );

  branch_result_ownership_case #(.Bypass(1'b1)) direct (
    .clk_i (clk),
    .done_o(done[1])
  );

  branch_result_ownership_case #(.Bypass(1'b0), .Indirect(1'b1)) indirect_miss (
    .clk_i (clk),
    .done_o(done[2])
  );

  branch_result_ownership_case #(.Bypass(1'b1), .Indirect(1'b1), .Correct(1'b1)) indirect_hit (
    .clk_i (clk),
    .done_o(done[3])
  );

  branch_result_ownership_case #(.Correct(1'b1), .Conditional(1'b1)) not_taken (
    .clk_i (clk),
    .done_o(done[4])
  );

  branch_result_ownership_case #(.Bypass(1'b1), .Conditional(1'b1), .Fault(1'b1)) fault (
    .clk_i (clk),
    .done_o(done[5])
  );

  branch_result_ownership_case #(.Cancel(1'b1)) canceled (
    .clk_i (clk),
    .done_o(done[6])
  );

  branch_result_ownership_case #(.Indirect(1'b1), .Fault(1'b1)) indirect_fault (
    .clk_i (clk),
    .done_o(done[7])
  );

  initial begin
    wait (&done);
    $display("Branch RS payload: %0d bits. Branch result spill payload: %0d bits.",
        $bits(buffered.dut.u_branch_rs.data[0]), $bits(buffered.dut.bu_outreg_in));
    $finish;
  end
  initial #2000 $fatal(1, "branch ownership timeout");
endmodule
