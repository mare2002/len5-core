// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: SHL-2.0
`include "len5_typedef.svh"

package block_exec_test_pkg;
  import len5_config_pkg::*;

  function automatic len5_cfg configuration(bit ex_rr, bit cdb_rr, bit skip);
    len5_user_cfg_t cfg;

    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.BB_COMMIT_EN = 1;
    cfg.BB_DEPTH = 8;
    cfg.ISSUE_WIDTH = 2;
    cfg.BU_RS_DEPTH = 4;
    cfg.BU_USE_FIFO = 0;
    cfg.BU_ISSUE_WIDTH = 2;
    cfg.BU_EX_RR_ARBITER = ex_rr;
    cfg.BU_CDB_RR_ARBITER = cdb_rr;
    cfg.BU_SPILL_SKIP = skip;
    cfg.ALU_USE_FIFO = 1;
    cfg.ALU_FIFO_DEPTH = 4;
    cfg.ALU_ISSUE_WIDTH = 2;
    cfg.DIV_RS_DEPTH = 4;
    cfg.DIV_NUM_UNITS = 1;
    cfg.DIV_ISSUE_WIDTH = 2;
    cfg.DIV_USE_FIFO = 0;
    cfg.FPU_RS_DEPTH = 4;
    cfg.FPU_NUM_UNITS = 1;
    cfg.FPU_ISSUE_WIDTH = 2;
    cfg.FPU_USE_FIFO = 0;
    cfg.ROB_DEPTH = 32;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = configuration(0, 0, 0);
  typedef `LEN5_BB_IDX_T(Cfg) bb_idx_t;
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;
  typedef `LEN5_OP_DATA_T(Cfg) op_data_t;
  typedef `LEN5_CDB_DATA_T(Cfg) cdb_data_t;
  typedef `LEN5_BRANCH_EXEC_T(Cfg) branch_exec_t;
  typedef `LEN5_BRANCH_WRITEBACK_T(rob_idx_t) branch_writeback_t;
endpackage

module block_branch_case #(
  parameter bit EX_RR = 0,
  parameter bit CDB_RR = 0,
  parameter bit SKIP = 0
) (
  input  logic clk_i,
  input  logic rst_ni,
  output logic done_o
);
  import block_exec_test_pkg::*;
  import expipe_pkg::*;
  import len5_pkg::*;

  localparam len5_config_pkg::len5_cfg BranchCfg = configuration(EX_RR, CDB_RR, SKIP);

  logic [1:0] valid, ready;
  bb_idx_t [1:0] block_id;
  rob_idx_t [1:0] tag;
  op_data_t [1:0] rs1, rs2;
  eu_ctl_t [1:0] ctl;
  logic [1:0][XLEN-1:0] pc, imm;
  logic merge, wake, take, offer, mis, redirect, train;
  logic [7:0] kill;
  cdb_data_t cdb_in, result;
  branch_exec_t ex;
  branch_writeback_t wb;

  branch_unit #(
    .Len5Cfg(BranchCfg)
  ) dut (
    .clk_i               (clk_i),
    .rst_ni              (rst_ni),
    .flush_i             (1'b0),
    .block_mode_i        (1'b1),
    .issue_block_i       (block_id),
    .kill_i              (kill),
    .merge_i             (merge),
    .absorbed_i          (3'd5),
    .survivor_i          (3'd4),
    .fe_pcgen_ready_i    (1'b0),
    .fe_bpu_valid_o      (train),
    .fe_pcgen_valid_o    (redirect),
    .fe_restart_cfi_o    (),
    .branch_exec_o       (ex),
    .branch_writeback_o  (wb),
    .fe_res_o            (),
    .fe_call_confirm_o   (),
    .fe_ret_confirm_o    (),
    .fe_link_addr_o      (),
    .issue_valid_i       (valid),
    .issue_ready_o       (ready),
    .issue_eu_ctl_i      (ctl),
    .issue_rs1_i         (rs1),
    .issue_rs2_i         (rs2),
    .issue_imm_value_i   (imm),
    .issue_dest_rob_idx_i(tag),
    .issue_cfi_id_i      ('0),
    .issue_curr_pc_i     (pc),
    .issue_pred_taken_i  ('0),
    .issue_mis_o         (mis),
    .cdb_ready_i         (take),
    .cdb_valid_i         (wake),
    .cdb_valid_o         (offer),
    .cdb_data_i          (cdb_in),
    .cdb_data_o          (result)
  );

  always @(posedge clk_i) begin
    if (rst_ni) begin
      assert (!(mis || redirect || train)) else $fatal(1, "branch bypassed commit redirect");
      assert (wb.valid == (take && offer));
      assert ((valid & ~ready) == 0);
    end
  end

  task automatic step();
    @(negedge clk_i);
    #1;
  endtask

  task automatic check_result(rob_idx_t id, logic [63:0] addr, logic [63:0] target);
    assert (offer && result.rob_idx == id && wb.rob_idx == id &&
            wb.taken && wb.pc == addr && wb.target == target && result.res_value == addr + 4 &&
            !result.except_raised && result.except_code == E_MISPREDICTION)
      else $fatal(1, "wrong result tag=%0d expected=%0d pc=%h target=%h", result.rob_idx, id, wb.pc, wb.target);
  endtask

  initial begin
    done_o = 0;
    merge = 0;
    kill = '0;
    wake = 0;
    take = 0;
    valid = 0;
    block_id = {3'd5, 3'd1};
    tag = {5'd2, 5'd1};
    rs1 = '0;
    rs2 = '0;
    ctl = '0;
    ctl[0].bu = BU_JALR;
    ctl[1].bu = BU_JAL;
    pc = {64'h104, 64'h100};
    imm = {64'h80, 64'h20};
    rs1[0].rob_idx = 15;
    rs1[1].ready = 1;
    rs2[0].ready = 1;
    rs2[1].ready = 1;
    cdb_in = '0;
    cdb_in.rob_idx = 15;
    cdb_in.res_value = 'h200;

    // The younger ready jump must execute while the older JALR is asleep.
    wait (rst_ni);
    step();
    valid = 3;
    step();
    valid = 0;
    assert (ex.valid && ex.rob_idx == 2);
    step();
    if (!SKIP) step();
    check_result(2, 'h104, 'h184);

    // Retag a stalled result and wake the older branch on the same edge.
    merge = 1;
    wake = 1;
    step();
    merge = 0;
    wake = 0;
    kill[5] = 1;
    #1;
    check_result(2, 'h104, 'h184);
    assert (ex.valid && ex.rob_idx == 1);
    step();
    kill = '0;
    repeat (3) begin
      check_result(2, 'h104, 'h184);
      assert (!ex.valid);
      step();
    end

    // Kill the current grant. The older result must survive intact.
    kill[4] = 1;
    #1;
    check_result(1, 'h100, 'h220);
    step();
    kill = '0;
    take = 1;
    #1;
    check_result(1, 'h100, 'h220);
    step();
    take = 0;
    assert (!offer && !ex.valid);

    // Four ready branches occupy slots 3,2,1,0. RR retains unserved
    // requests from the first pair ahead of newly eligible requests.
    ctl[0].bu = BU_JAL;
    rs1[0].ready = 1;
    block_id = {3'd2, 3'd1};
    tag = {5'd4, 5'd3};
    imm = {64'h40, 64'h40};
    pc = {64'h304, 64'h300};
    valid = 3;
    step();
    assert (ex.valid && ex.rob_idx == (EX_RR ? 4 : 3));
    block_id = {3'd4, 3'd3};
    tag = {5'd6, 5'd5};
    pc = {64'h30c, 64'h308};
    step();
    valid = 0;
    assert (ex.valid && ex.rob_idx == (EX_RR ? 3 : 4));
    step();
    assert (ex.valid && ex.rob_idx == (EX_RR ? 6 : 5));
    step();
    assert (ex.valid && ex.rob_idx == (EX_RR ? 5 : 6));
    repeat (3) step();
    assert (!ex.valid && ready == 0);

    // Backpressure locks the first result. Remaining grants use their
    // independently configured policy once the first transfer completes.
    take = 1;
    #1;
    check_result(EX_RR ? 4 : 3, EX_RR ? 'h304 : 'h300, EX_RR ? 'h344 : 'h340);
    step();
    for (int k = 0; k < 3; k++) begin
      int id;
      logic [63:0] addr;
      id = CDB_RR ? 6-k : 4+k;
      if (EX_RR && id == 4) id = 3;
      addr = 'h300 + (64'(id) - 3) * 4;
      check_result(rob_idx_t'(id), addr, addr + 'h40);
      step();
    end

    // Reuse a killed tag on a misaligned jump. Its address, not its link,
    // must be returned even after execution through the spill register.
    assert (!offer);
    valid = 1;
    tag[0] = 2;
    pc[0] = 'h400;
    imm[0] = 2;
    step();
    valid = 0;
    assert (ex.valid && ex.fault && ex.rob_idx == 2);
    step();
    if (!SKIP) step();
    assert (offer && wb.valid && result.rob_idx == 2 && result.except_raised &&
            result.except_code == E_I_ADDR_MISALIGNED && result.res_value == 'h402);
    step();
    assert (!offer && !ex.valid);
    $display("PASS block branch EX_RR=%0b CDB_RR=%0b SKIP=%0b", EX_RR, CDB_RR, SKIP);
    done_o = 1;
  end
endmodule

module block_div_case (
  input  logic clk_i,
  input  logic rst_ni,
  output logic done_o
);
  import block_exec_test_pkg::*;
  import expipe_pkg::*;

  logic [1:0] valid, ready;
  op_data_t [1:0] rs1, rs2;
  logic [7:0] kill;
  logic merge, offer;
  cdb_data_t result;
  int launches, responses, transfers;

  div_unit #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i               (clk_i),
    .rst_ni              (rst_ni),
    .flush_i             (1'b0),
    .block_mode_i        (1'b1),
    .issue_block_i       ({3'd5, 3'd5}),
    .kill_i              (kill),
    .merge_i             (merge),
    .absorbed_i          (3'd5),
    .survivor_i          (3'd4),
    .issue_valid_i       (valid),
    .issue_ready_o       (ready),
    .issue_eu_ctl_i      ({DIV_DIVU, DIV_DIVU}),
    .issue_rs1_i         (rs1),
    .issue_rs2_i         (rs2),
    .issue_dest_rob_idx_i({5'd8, 5'd7}),
    .cdb_ready_i         (1'b1),
    .cdb_valid_i         (1'b0),
    .cdb_valid_o         (offer),
    .cdb_data_i          ('0),
    .cdb_data_o          (result)
  );

  always @(posedge clk_i) begin
    if (rst_ni) begin
      assert ((valid & ~ready) == 0);
      if (dut.rs_div_valid && dut.div_rs_ready) begin
        if (launches == 2) assert (dut.rs_div_rs1_value == 27);
        launches++;
      end
      if (dut.div_rs_valid && dut.rs_div_ready) responses++;
      if (offer) begin
        assert (!result.except_raised);
        case (transfers)
          0: assert (result.rob_idx == 7 && result.res_value == 27);
          1: assert (result.rob_idx == 8 && result.res_value == 9);
          default: $fatal(1, "duplicate or canceled DIV result");
        endcase
        transfers++;
      end
    end
  end

  initial begin
    done_o = 0;
    valid = 0;
    launches = 0;
    responses = 0;
    transfers = 0;
    kill = 0;
    merge = 0;
    rs1 = '0;
    rs2 = '0;
    rs1[0].ready = 1;
    rs1[0].value = 64'h7fff_ffff_ffff_ffff;
    rs1[1].rob_idx = 7;
    rs2[0].ready = 1;
    rs2[0].value = 3;
    rs2[1] = rs2[0];

    wait (rst_ni);
    @(negedge clk_i);
    valid = 1;
    @(negedge clk_i);
    valid = 0;
    repeat (3) @(negedge clk_i);
    assert (launches == 1 && responses == 0);
    merge = 1;
    @(negedge clk_i);
    merge = 0;
    kill[4] = 1;
    @(negedge clk_i);

    // Reuse the ROB and former block tags before the long divide returns.
    // Its response must neither broadcast nor wake the new dependent.
    kill = 0;
    rs1[0].value = 81;
    valid = 3;
    @(negedge clk_i);
    valid = 0;
    assert (responses == 0);
    wait (transfers == 2);
    repeat (4) @(negedge clk_i);
    assert (launches == 3 && responses == 3 && transfers == 2 && &dut.u_div_rs.empty);
    $display("PASS DIV killed after merge, late response discarded before local wakeup or CDB");
    done_o = 1;
  end
endmodule

module block_fp_case (
  input  logic clk_i,
  input  logic rst_ni,
  output logic done_o
);
  import block_exec_test_pkg::*;

  logic [1:0] valid, ready;
  op_data_t [1:0] operands, rs3;
  logic [7:0] kill;
  logic merge, grant, offer, complete, returned, request;
  logic [1:0] slot, response, canceled, producer, dependent;
  logic [63:0] answer, operand;
  cdb_data_t result;

  arith_rs_fpu #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i               (clk_i),
    .rst_ni              (rst_ni),
    .flush_i             (1'b0),
    .block_mode_i        (1'b1),
    .issue_block_i       ({3'd5, 3'd5}),
    .kill_i              (kill),
    .merge_i             (merge),
    .absorbed_i          (3'd5),
    .survivor_i          (3'd4),
    .issue_valid_i       (valid),
    .issue_ready_o       (ready),
    .issue_eu_ctl_i      ('0),
    .issue_frm_i         ('0),
    .issue_rs1_i         (operands),
    .issue_rs2_i         (operands),
    .issue_rs3_i         (rs3),
    .issue_dest_rob_idx_i({5'd8, 5'd7}),
    .cdb_ready_i         (1'b0),
    .cdb_valid_i         (1'b0),
    .cdb_valid_o         (offer),
    .cdb_data_i          ('0),
    .cdb_data_o          (result),
    .eu_ready_i          (grant),
    .eu_valid_i          (complete),
    .eu_valid_o          (request),
    .eu_ready_o          (returned),
    .eu_rs_idx_i         (response),
    .eu_result_i         (answer),
    .eu_except_raised_i  ('0),
    .eu_except_code_i    ('0),
    .eu_fflags_i         ('0),
    .eu_ctl_o            (),
    .eu_frm_o            (),
    .eu_rs1_o            (),
    .eu_rs2_o            (),
    .eu_rs3_o            (operand),
    .eu_rs_idx_o         (slot)
  );

  task automatic step();
    @(negedge clk_i);
    #1;
  endtask

  initial begin
    done_o = 0;
    valid = 0;
    kill = 0;
    merge = 0;
    grant = 0;
    complete = 0;
    response = 0;
    answer = 0;
    operands = '0;
    operands[0].ready = 1;
    operands[1].ready = 1;
    rs3 = operands;
    rs3[1].ready = 0;
    rs3[1].rob_idx = 7;

    wait (rst_ni);
    step();
    valid = 1;
    step();
    valid = 0;
    assert (request);
    canceled = slot;
    merge = 1;
    step();
    merge = 0;
    grant = 1;
    assert (request && slot == canceled);
    step();
    kill[4] = 1;
    step();
    kill = 0;
    valid = 3;
    assert (ready == 3);
    step();
    valid = 0;
    assert (request && slot != canceled);
    producer = slot;
    step();

    // A response for an old occupant cannot wake rs3 of the new consumer.
    response = canceled;
    complete = 1;
    answer = 'hdead;
    step();
    assert (returned && !request && !offer);
    response = producer;
    answer = 'h1234;
    step();
    complete = 0;
    dependent = slot;
    assert (request && operand == 'h1234 && offer && result.rob_idx == 7);
    merge = 1;
    step();
    merge = 0;
    response = dependent;
    answer = 'h5678;
    complete = 1;
    step();
    complete = 0;
    assert (offer && result.rob_idx == 7 && result.res_value == 'h1234);
    kill[4] = 1;
    #1;
    assert (!offer);
    step();
    kill = 0;
    assert (&dut.empty && !request && !offer);
    $display("PASS FP stalled request and result retagging, stale response, rs3 wakeup");
    done_o = 1;
  end
endmodule

module block_fifo_case (
  input  logic clk_i,
  input  logic rst_ni,
  output logic done_o
);
  import block_exec_test_pkg::*;

  logic [1:0] valid, ready, take, offer;
  bb_idx_t [1:0] incoming, outgoing;
  logic [7:0] kill;
  logic merge;

  rs_alloc_fifo #(
    .Len5Cfg(Cfg),
    .EU     (expipe_pkg::EU_INT_ALU)
  ) dut (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .flush_i     (1'b0),
    .block_mode_i(1'b1),
    .kill_i      (kill),
    .merge_i     (merge),
    .absorbed_i  (3'd5),
    .survivor_i  (3'd4),
    .block_i     (incoming),
    .block_o     (outgoing),
    .valid_i     (valid),
    .ready_o     (ready),
    .payload_i   ('0),
    .operands_i  ('0),
    .valid_o     (offer),
    .ready_i     (take),
    .payload_o   (),
    .operands_o  (),
    .cdb_valid_i (1'b0),
    .cdb_data_i  ('0)
  );

  task automatic step();
    @(negedge clk_i);
    #1;
  endtask

  initial begin
    done_o = 0;
    valid = 0;
    kill = 0;
    merge = 0;
    take = 0;

    wait (rst_ni);
    step();
    incoming = {3'd2, 3'd1};
    valid = 3;
    step();
    assert (offer == 3 && outgoing == incoming);
    take = 3;
    incoming = {3'd5, 3'd3};
    step();
    take = 0;
    merge = 1;
    incoming = {3'd6, 3'd5};
    step();
    merge = 0;
    valid = 0;
    assert (ready == 0 && offer == 3 && outgoing == {3'd4, 3'd3});

    // Remove the wrapped suffix [4,4,6] while dispatching the oldest.
    kill[4] = 1;
    kill[6] = 1;
    take = 3;
    #1;
    assert (ready == 0 && offer == 1 && outgoing[0] == 3);
    step();
    kill = 0;
    take = 0;
    assert (ready == 3 && offer == 0);
    incoming = {3'd5, 3'd4};
    valid = 3;
    step();
    valid = 0;
    assert (offer == 3 && outgoing == incoming);
    $display("PASS FIFO wrapped suffix kill with merge, concurrent pop and tag reuse");
    done_o = 1;
  end
endmodule

module block_cdb_case (
  input  logic clk_i,
  input  logic rst_ni,
  output logic done_o
);
  import block_exec_test_pkg::*;
  import expipe_pkg::*;

  logic [CDB_SOURCE_COUNT-1:0] valid, ready;
  cdb_data_t [CDB_SOURCE_COUNT-1:0] data;
  cdb_data_t result;
  logic offer;

  cdb #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .flush_i         (1'b0),
    .rs_valid_i (valid),
    .rs_ready_o (ready),
    .rs_data_i  (data),
    .rob_ready_i     (1'b1),
    .valid_o         (offer),
    .data_o          (result)
  );

  task automatic check_transfer(cdb_source_t source);
    #1;
    assert (offer && result.rob_idx == rob_idx_t'(source) &&
            ready[source] && $onehot(valid & ready));
    @(negedge clk_i);
  endtask

  initial begin
    done_o = 0;
    valid = '0;
    data = '0;
    foreach (data[i]) data[i].rob_idx = rob_idx_t'(i);
    wait (rst_ni);
    @(negedge clk_i);

    // A redirect withdraws the branch. An arriving load outranks the
    // waiting ALU on the next grant. The ALU still outranks a divide.
    valid[CDB_STORE_BUFFER] = 1;
    valid[CDB_BRANCH_UNIT] = 1;
    valid[CDB_INT_ALU] = 1;
    check_transfer(CDB_STORE_BUFFER);
    valid[CDB_STORE_BUFFER] = 0;
    valid[CDB_BRANCH_UNIT] = 0;
    valid[CDB_LOAD_BUFFER] = 1;
    check_transfer(CDB_LOAD_BUFFER);
    valid[CDB_LOAD_BUFFER] = 0;
    valid[CDB_INT_DIV] = 1;
    check_transfer(CDB_INT_ALU);
    valid[CDB_INT_ALU] = 0;
    check_transfer(CDB_INT_DIV);

    // Admit a new live request.
    valid = '0;
    valid[CDB_FPU] = 1;
    check_transfer(CDB_FPU);
    valid[CDB_STORE_BUFFER] = 1;
    check_transfer(CDB_STORE_BUFFER);
    valid = '0;
    #1;
    assert (!offer);
    $display("PASS global CDB ignores cancellation and honors fixed priorities");
    done_o = 1;
  end
endmodule

module block_exec_tb;
  logic clk, rst_n;
  logic [7:0] branch_done;
  logic div_done, fp_done, fifo_done, cdb_done, rr_done;
  logic [3:0] requests, grant;
  logic [1:0] winner;
  logic accept, selected;

  // Force a stalled execution interface independently of BU spill timing.
  rr_arbiter #(
    .N         (4),
    .HOLD_GRANT(1'b1)
  ) u_rr (
    .clk_i   (clk),
    .rst_ni  (rst_n),
    .flush_i (1'b0),
    .valid_i (requests),
    .ready_o (grant),
    .valid_o (selected),
    .ready_i (accept),
    .served_o(winner)
  );

  task automatic check_request(logic [3:0] mask, logic take, logic [1:0] expected);
    requests = mask;
    accept = take;
    #1;
    assert (selected && winner == expected && grant == (take ? 4'b1 << expected : 4'b0));
    @(negedge clk);
  endtask

  initial begin
    rr_done = 0;
    requests = 0;
    accept = 0;
    wait (rst_n);
    @(negedge clk);
    check_request(4'b1100, 0, 2);
    check_request(4'b1101, 0, 2);
    // The canceled request never started a round. Slot 0 wins over 3.
    check_request(4'b1001, 1, 0);
    // The acceptance did start a round. Slot 3 now precedes slot 1.
    check_request(4'b1010, 0, 3);
    check_request(4'b1010, 1, 3);
    check_request(4'b0110, 1, 1);
    check_request(4'b0001, 1, 0);
    requests = 0;
    $display("PASS RR execution grants advance only on acceptance and skip withdrawn requests");
    rr_done = 1;
  end

  block_cdb_case u_cdb (
    .clk_i (clk),
    .rst_ni(rst_n),
    .done_o(cdb_done)
  );

  block_div_case u_div (
    .clk_i (clk),
    .rst_ni(rst_n),
    .done_o(div_done)
  );

  block_fp_case u_fp (
    .clk_i (clk),
    .rst_ni(rst_n),
    .done_o(fp_done)
  );

  block_fifo_case u_fifo (
    .clk_i (clk),
    .rst_ni(rst_n),
    .done_o(fifo_done)
  );

  for (genvar i = 0; i < 8; i++) begin : gen_branch
    block_branch_case #(
      .EX_RR (i[0]),
      .CDB_RR(i[1]),
      .SKIP  (i[2])
    ) u_case (
      .clk_i (clk),
      .rst_ni(rst_n),
      .done_o(branch_done[i])
    );
  end

  initial begin
    clk = 0;
    forever #5 clk = ~clk;
  end

  initial begin
    rst_n = 0;
    repeat (3) @(negedge clk);
    rst_n = 1;
    repeat (300) @(negedge clk);
    assert (&branch_done && div_done && fp_done && fifo_done && cdb_done && rr_done)
      else $fatal(1, "missing required block execution event");
    $finish;
  end
endmodule
