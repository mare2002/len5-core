// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module registered_commit_case #(
  parameter bit Skip = 1'b1
) (
  output bit done_o
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;
  import csr_pkg::*;
  import instr_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH       = 2;
    cfg.BU_ISSUE_WIDTH    = 2;
    cfg.CHECKPOINT_DEPTH  = 1;
    cfg.ROB_DEPTH         = 8;
    cfg.COMMIT_SPILL_SKIP = Skip;
    cfg.BP.RAS_EN         = 1'b1;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  localparam logic [31:0] Add = 32'h00108093;  // addi x1, x1, 1
  localparam logic [31:0] Nop = 32'h00000013;
  localparam logic [31:0] Jump = 32'h008000ef; // jal x1, 8
  localparam logic [31:0] MisalignedJump = 32'h002000ef; // jal x1, 2
  localparam logic [31:0] Load = 32'h00003083; // ld x1, 0(x0)
  localparam logic [31:0] Store = 32'h00103023; // sd x1, 0(x0)
  localparam logic [31:0] FAdd = 32'h00208053; // fadd.s f0, f1, f2
  localparam logic [31:0] Illegal = 32'h89ab_cdff;
  localparam logic [31:0] WrongPath = 32'h1234_56ff;
  localparam logic [31:0] CsrImm = {CSR_MSCRATCH, 5'd19, 3'b110, 5'd5, 7'h73};
  localparam logic [31:0] CsrReg = {CSR_MTVEC, 5'd9, 3'b011, 5'd7, 7'h73};
  localparam logic [XLEN-1:0] CsrValue = 64'hc0de_0123_fedc_ba98;
  typedef `LEN5_OP_DATA_T(Cfg) op_data_t;
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;
  typedef `LEN5_CDB_DATA_T(Cfg) cdb_data_t;
  typedef `LEN5_RAS_CHECKPOINT_T(Cfg) checkpoint_t;
  typedef `LEN5_BRANCH_EXEC_T(Cfg) branch_exec_t;
  typedef logic [$clog2(Cfg.PHYS_REGS)-1:0] phys_idx_t;

  bit clk, rst_n, cdb_valid;
  logic cdb_ready, wb_valid, flush, trap, retire, rd_valid, rd_fp;
  cdb_data_t cdb;
  rob_idx_t wb_tag, retire_tag;
  phys_idx_t wb_phys, retire_phys;
  logic [XLEN-1:0] wb_data, csr_data, issue_operand;
  logic [REG_IDX_LEN-1:0] rd_idx, csr_rs1;
  logic csr_valid, store_clear;
  csr_mtvec_t mtvec;
  logic redirect_valid;
  logic [XLEN-1:0] redirect_pc;
  rob_idx_t store_tag;
  logic [CSR_ADDR_LEN-1:0] csr_addr;
  csr_op_t csr_op;
  logic [1:0] issue_accept, issue_ready;
  rob_entry_t [1:0] issue_data;
  instr_t [1:0] issue_instr;
  rob_idx_t [1:0] tail;
  phys_idx_t [1:0] issue_phys;
  checkpoint_t [1:0] checkpoints;
  checkpoint_t restore;
  branch_exec_t resolution;

  rob_idx_t [1:0][2:0] source_tags;
  logic [1:0][2:0] pending;
  op_data_t [1:0][2:0] operands;
  int unsigned retired;

  commit_stage #(
    .Len5Cfg(Cfg)
  ) dut (
    .issue_cfi_i       ('0),
    .serial_i          ('0),
    .stores_busy_i     ('0),
    .branch_i          ('0),
    .branch_o          (),
    .bb_o              (),
    .issue_block_o     (),
    .first_o           (),
    .replay_o          (),
    .retired_o         (),
    .originals_o       (),
    .classes_o         (),
    .flags_o           (),
    .pending_o         (),
    .redirect_id_o     (),
    .clk_i                   (clk),
    .rst_ni                  (rst_n),
    .ex_mis_flush_o          (flush),
    .except_flush_o          (trap),
    .issue_ras_checkpoint_i  (checkpoints),
    .branch_exec_i           (resolution),
    .retire_valid_o          (retire),
    .safe_frontier_o         (),
    .except_cfi_cut_o        (),
    .history_resolve_o       (),
    .restore_history_ptr_o   (),
    .restore_ras_checkpoint_o(restore),
    .fe_ready_i              (1'b1),
    .fe_except_raised_o      (redirect_valid),
    .fe_except_pc_o          (redirect_pc),
    .issue_accept_i          (issue_accept),
    .issue_ready_o           (issue_ready),
    .issue_data_i            (issue_data),
    .issue_instr_i           (issue_instr),
    .issue_tail_idx_o        (tail),
    .issue_phys_i            (issue_phys),
    .issue_operand_i         (issue_operand),
    .issue_resume_o          (),
    .cdb_valid_i             (cdb_valid),
    .cdb_data_i              (cdb),
    .cdb_ready_o             (cdb_ready),
    .sb_mem_idx_i            (store_tag),
    .sb_mem_clear_o          (store_clear),
    .wb_valid_o              (wb_valid),
    .wb_phys_o               (wb_phys),
    .wb_rob_idx_o            (wb_tag),
    .wb_value_o              (wb_data),
    .rd_valid_o              (rd_valid),
    .rd_fp_o                 (rd_fp),
    .rd_idx_o                (rd_idx),
    .rd_rob_idx_o            (retire_tag),
    .rd_phys_o               (retire_phys),
    .csr_valid_o             (csr_valid),
    .csr_trap_enter_o        (),
    .csr_mret_commit_o       (),
    .csr_data_i              (csr_t'(CsrValue)),
    .csr_mtvec_i             (mtvec),
    .csr_mepc_i              ('0),
    .csr_comm_insn_o         (),
    .csr_op_o                (csr_op),
    .csr_addr_o              (csr_addr),
    .csr_rs1_idx_o           (csr_rs1),
    .csr_data_o              (csr_data)
  );

  operand_forwarding #(
    .Len5Cfg(Cfg)
  ) forwarding (
    .mapped_i     ({3'b000, 3'b111}),
    .pending_i    (pending),
    .rob_idx_i    (source_tags),
    .data_i       ('1),
    .cdb_valid_i  (cdb_valid && !cdb.except_raised && !flush),
    .cdb_rob_idx_i(cdb.rob_idx),
    .cdb_value_i  (cdb.res_value),
    .wb_valid_i   (wb_valid),
    .wb_rob_idx_i (wb_tag),
    .wb_value_i   (wb_data),
    .src_o        (operands)
  );

  task automatic tick(bit expect_fp = 0);
    #1;
    if (rst_n && retire) begin
      assert (rd_fp == expect_fp);
      if (retired < 7) begin
        assert (retire_tag == rob_idx_t'(retired));
        assert (rd_valid == (retired < 2));
        if (retired == 0) assert (retire_phys == '0);
      end
      retired++;
    end
    clk = 1;
    #1 clk = 0;
    #1;
  endtask

  // Check the discarded writers at the ROB boundary. The status test checks
  // reclamation independently, including the surviving jump destination.
  task automatic check_flush(logic [Cfg.PHYS_REGS-1:0] expected);
    assert (flush);
    for (int i = 0; i < Cfg.ROB_DEPTH; i++) begin
      if (dut.u_rob.data_valid[i] && dut.u_rob.data[i].rd_upd) begin
        if (rd_valid && retire_tag == rob_idx_t'(i)) begin
          assert (dut.u_rob.phys[i] == retire_phys);
        end else begin
          assert (expected[dut.u_rob.phys[i]]);
          expected[dut.u_rob.phys[i]] = 0;
        end
      end
    end
    assert (expected == '0);
    tick();
    for (int i = 0; i < Cfg.ROB_DEPTH; i++) assert (!dut.u_rob.data_valid[i]);
  endtask

  task automatic lane(int i, logic [31:0] insn, phys_idx_t p, logic [63:0] pc);
    issue_data[i]          = '0;
    issue_instr[i].raw     = insn;
    issue_data[i].rd_idx   = insn[11:7];
    issue_data[i].rd_upd   = insn inside {Add, Load, FAdd, Jump, MisalignedJump, CsrImm, CsrReg};
    issue_data[i].rd_fp    = insn == FAdd;
    issue_data[i].instr_pc = pc;
    issue_phys[i]          = p;
    checkpoints[i]         = '0;

    case (insn)
      Add, Nop: issue_data[i].comm_type = COMM_TYPE_INT_RF;
      Load:     issue_data[i].comm_type = COMM_TYPE_LOAD;
      Store:    issue_data[i].comm_type = COMM_TYPE_STORE;
      FAdd:     issue_data[i].comm_type = COMM_TYPE_FP;
      Jump, MisalignedJump: begin
        issue_data[i].comm_type  = COMM_TYPE_JUMP;
        checkpoints[i].action    = 1;
        checkpoints[i].top_valid = 1;
        checkpoints[i].top       = pc + 4;
      end
      CsrImm, CsrReg: begin
        issue_data[i].comm_type = COMM_TYPE_CSR;
        issue_data[i].res_ready = 1;
      end
      Illegal, WrongPath: begin
        issue_data[i].comm_type                    = COMM_TYPE_EXCEPT;
        issue_data[i].res_ready                    = 1;
        issue_data[i].result.exception_or_redirect = 1;
        issue_data[i].result.payload.except_code   = E_ILLEGAL_INSTRUCTION;
      end
      default: $fatal(1, "Unexpected test instruction %h", insn);
    endcase
  endtask

  task automatic push(rob_idx_t first, logic [1:0] mask);
    issue_accept = mask;
    #1;
    assert (tail[0] == first && tail[1] == first + 1'b1);
    assert ((issue_ready & mask) == mask);
    tick();
    issue_accept = '0;
    checkpoints = '0;
  endtask

  task automatic broadcast(rob_idx_t tag, logic [63:0] value, except_code_t code = E_UNKNOWN,
                           logic [FLAGS_LEN-1:0] flags = '0);
    cdb_valid = 1;
    cdb = '0;
    cdb.rob_idx = tag;
    cdb.res_value = value;
    cdb.except_raised = code inside {E_LD_ACCESS_FAULT, E_I_ADDR_MISALIGNED};
    cdb.except_code = code;
    cdb.flags.raw = flags;
    #1;
    assert (cdb_ready);
  endtask

  initial begin
    assert ($size(dut.gen_checkpoints.u_checkpoints.checkpoint_q) == Cfg.CHECKPOINT_DEPTH);
    retired = 0;
    pending = '0;
    source_tags = '0;
    issue_accept = '0;
    issue_data = '0;
    issue_instr = '0;
    issue_operand = '0;
    mtvec = '0;
    store_tag = '0;
    issue_phys = '0;
    checkpoints = '0;
    resolution = '0;
    cdb = '0;
    tick();
    rst_n = 1;
    tick();

    lane(0, Add, 0, 'h100);
    lane(1, Add, 65, 'h104);
    push(0, 2'b11);
    // A nonwriter's unused physical index must not enable a write.
    lane(0, Nop, 66, 'h108);
    push(2, 2'b01);

    // The store data operand (rs2) needs the previous CDB while rs1 uses
    // the new live value. Ready PRF sources ignore coincident tag matches.
    pending = {3'b011, 3'b011};
    source_tags[0][1] = 1;
    source_tags[1] = source_tags[0];
    broadcast(1, 'h55);
    assert (!wb_valid && !operands[0][0].ready);
    assert (operands[0][1].ready && operands[0][1].value == 'h55);
    assert (operands[1][0].ready && operands[1][0].value == '0);
    tick();
    broadcast(0, 'haa);
    assert (!dut.u_rob.data[1].res_ready && !retire);
    assert (wb_valid && wb_tag == 1 && wb_phys == 65 && wb_data == 'h55);
    assert (operands[0][1].ready && operands[0][1].value == 'h55);
    assert (operands[0][0].ready && operands[0][0].value == 'haa);
    assert (operands[0][2].ready && operands[0][2].value == '1);

    // Unmapped sources ignore the live result, registered result and stale PRF data.
    for (int j = 0; j < 3; j++) begin
      assert (operands[1][j].ready && operands[1][j].value == '0);
    end

    tick();
    cdb_valid = 0;
    #1;
    assert (dut.u_rob.data[1].res_ready && !dut.u_rob.data[0].res_ready);
    assert (wb_valid && wb_tag == 0 && wb_phys == '0 && wb_data == 'haa);
    assert (operands[0][0].ready && operands[0][0].value == 'haa);
    pending = '0;
    tick();
    assert (!wb_valid && dut.u_rob.data[0].res_ready);

    // The x0 result still completes. Advance the head to slot seven.
    for (int i = 2; i < 7; i++) begin
      if (i > 2) push(rob_idx_t'(i), 2'b01);
      broadcast(rob_idx_t'(i), 'hdead);
      tick();
      cdb_valid = 0;
      assert (!wb_valid);
      tick();
    end
    repeat (4) tick();
    assert (retired == 7);

    // The younger fault in slot zero arrives first across the wrap.
    lane(0, Load, 72, 'h200);
    lane(1, Load, 73, 'h204);
    push(7, 2'b11);
    broadcast(0, 'h8008, E_LD_ACCESS_FAULT);
    tick();
    broadcast(7, 'h9000, E_LD_ACCESS_FAULT);
    assert (!wb_valid);
    tick();
    cdb_valid = 0;
    assert (!wb_valid);
    tick();
    if (!Skip) tick();
    assert (trap && flush && !retire && !wb_valid);
    assert (csr_addr == CSR_MEPC && csr_data == 'h200);
    check_flush(128'h3 << 72);
    assert (csr_addr == CSR_MCAUSE && csr_data == XLEN'(E_LD_ACCESS_FAULT));
    tick();
    assert (csr_addr == CSR_MTVAL && csr_op == CSR_OP_SYSTEM && csr_data == 'h9000);
    repeat (5) tick();
    assert (retired == 7);

    // A misaligned fetch has no CDB transfer. Its mtval must not reuse the
    // previous trap address, even though its ROB slot has been recycled.
    lane(0, Nop, 0, 'h242);
    issue_data[0].comm_type = COMM_TYPE_EXCEPT;
    issue_data[0].res_ready = 1;
    issue_data[0].result.exception_or_redirect = 1;
    issue_data[0].result.payload.except_code = E_I_ADDR_MISALIGNED;
    push(0, 2'b01);
    tick();
    if (!Skip) tick();
    assert (trap && flush && !retire);
    tick();
    assert (csr_addr == CSR_MCAUSE && csr_data == XLEN'(E_I_ADDR_MISALIGNED));
    tick();
    assert (csr_addr == CSR_MTVAL && csr_op == CSR_OP_SYSTEM && csr_data == 'h242);
    repeat (5) tick();
    assert (retired == 7);

    // The same exception on a jump has a target on the CDB. Suppress the
    // link, reclaim its name and preserve that target through the trap.
    lane(0, MisalignedJump, 74, 'h280);
    push(0, 2'b01);
    broadcast(0, 'h282, E_I_ADDR_MISALIGNED);
    tick();
    cdb_valid = 0;
    assert (!wb_valid);
    tick();
    if (!Skip) tick();
    assert (trap && flush && !retire && !rd_valid);
    assert (csr_addr == CSR_MEPC && csr_data == 'h280);
    check_flush(128'h1 << 74);
    assert (csr_addr == CSR_MCAUSE && csr_data == XLEN'(E_I_ADDR_MISALIGNED));
    tick();
    assert (csr_addr == CSR_MTVAL && csr_op == CSR_OP_SYSTEM && csr_data == 'h282);
    repeat (5) tick();
    assert (retired == 7);

    // A single checkpoint blocks the second call until retirement, even
    // after the first resolves. Instructions without an action remain free.
    lane(0, Jump, 74, 'h300);
    lane(1, Jump, 75, 'h304);
    #1;
    assert (issue_ready == 2'b01);
    push(0, 2'b01);
    lane(0, Jump, 75, 'h304);
    resolution = '{valid: 1'b1, taken: 1'b1, default: '0};
    tick();
    resolution.valid = 0;
    assert (issue_ready == '0 && restore.top == 'h304);
    broadcast(0, 'h304);
    tick();
    cdb_valid = 0;
    assert (wb_valid && wb_phys == 74);
    tick();
    if (!Skip) tick();
    assert (retire && retire_tag == 0 && issue_ready == '0);
    tick();
    assert (issue_ready == '1);

    lane(1, Add, 76, 'h308);
    push(1, 2'b11);
    lane(0, Add, 77, 'h30c);
    lane(1, Add, 78, 'h310);
    push(3, 2'b11);
    // A younger serialized fault must lose to the older jump's redirect.
    lane(0, WrongPath, 0, 'h314);
    push(5, 2'b01);
    resolution.valid = 1;
    resolution.rob_idx = 1;
    broadcast(2, 'hbad);
    tick();
    resolution.valid = 0;
    assert (restore.top == 'h308 && wb_valid && wb_phys == 76);
    broadcast(1, 'h308, E_MISPREDICTION);
    tick();
    cdb_valid = 0;
    assert (wb_valid && wb_tag == 1 && wb_phys == 75 && wb_data == 'h308);
    if (!Skip) tick();

    // Cancel a registered result and an incoming result at the redirect.
    // All three younger WAW versions must be returned, including the READY one.
    broadcast(3, 'hbad);
    tick();
    broadcast(4, 'hbad);
    assert (flush && !trap && !wb_valid && retire && rd_valid);
    assert (retire_phys == 75 && retire_tag == 1);
    check_flush(128'h7 << 76);
    cdb_valid = 0;
    assert (!flush && !wb_valid && retired == 9);

    // Recycle the squashed integer destination for f0 in slot zero. After
    // the next trap resets the transfer cursor, this slot still holds flags.
    lane(0, FAdd, 76, 'h400);
    push(0, 2'b01);
    broadcast(0, 'h1234, E_UNKNOWN, 5'h18);
    tick();
    cdb_valid = 0;
    assert (wb_valid && wb_tag == 0 && wb_phys == 76 && wb_data == 'h1234);
    tick();
    if (!Skip) tick();
    assert (retire && rd_valid && rd_fp && rd_idx == 0 && retire_tag == 0);
    tick(1'b1);
    assert (retired == 10);

    // Two older instructions drain out of execution order. The accepted
    // illegal word must survive both retirements and the trap's first flush.
    mtvec = csr_mtvec_t'(64'h1001);
    lane(0, Load, 77, 'h404);
    lane(1, Add, 78, 'h408);
    push(1, 2'b11);
    lane(0, Illegal, 0, 'h40c);
    push(3, 2'b01);
    lane(0, WrongPath, 0, 'h410);
    broadcast(2, 'h55);
    tick();
    broadcast(1, 'haa);
    tick();
    cdb_valid = 0;
    tick();
    if (!Skip) tick();
    assert (retire && retire_tag == 1 && rd_valid && !rd_fp && !trap);
    tick();
    assert (retire && retire_tag == 2 && rd_valid && !rd_fp && !trap);
    tick();
    assert (trap && flush && !retire && !rd_valid && !wb_valid);
    assert (csr_addr == CSR_MEPC && csr_data == 'h40c);
    check_flush('0);
    assert (csr_addr == CSR_MCAUSE && csr_data == XLEN'(E_ILLEGAL_INSTRUCTION));
    tick();
    assert (csr_addr == CSR_MTVAL && csr_op == CSR_OP_SYSTEM && csr_data == XLEN'(Illegal));
    // Synchronous exceptions target BASE even in vectored mode. The stale
    // flags in the invalid slot zero must never supply a vector offset.
    tick();
    assert (redirect_valid && redirect_pc == 64'h1000)
    else $fatal(1, "Synchronous trap at PC %h instead of mtvec.BASE, skip=%b", redirect_pc, Skip);
    repeat (4) tick();
    mtvec = '0;
    assert (retired == 12);

    // The serialized CSR fields and operand belong to the accepted word.
    // Change the inputs without acceptance while the older NOP drains.
    lane(0, Nop, 0, 'h500);
    push(0, 2'b01);
    lane(0, CsrImm, 79, 'h504);
    push(1, 2'b01);
    lane(0, CsrReg, 80, 'h508);
    issue_operand = 64'h1122_3344_5566_7788;
    broadcast(0, '0);
    tick();
    cdb_valid = 0;
    tick();
    if (!Skip) tick();
    assert (retire && retire_tag == 0 && !rd_valid && !csr_valid);
    tick();
    assert (retire && retire_tag == 1 && rd_valid && !rd_fp && rd_idx == 5);
    assert (csr_valid && csr_op == CSR_OP_CSRRSI && csr_addr == CSR_MSCRATCH && csr_rs1 == 19);
    assert (wb_valid && wb_phys == 79 && wb_tag == 1 && wb_data == CsrValue);
    tick();
    push(2, 2'b01);
    lane(0, CsrImm, 81, 'h50c);
    issue_operand = '0;
    tick();
    if (!Skip) tick();
    assert (retire && retire_tag == 2 && rd_valid && !rd_fp && rd_idx == 7);
    assert (csr_valid && csr_op == CSR_OP_CSRRC && csr_addr == CSR_MTVEC && csr_rs1 == 9);
    assert (csr_data == 64'h1122_3344_5566_7788);
    assert (wb_valid && wb_phys == 80 && wb_tag == 2 && wb_data == CsrValue);
    tick();
    assert (retired == 15);

    // The FP flags have the same bits as E_MISPREDICTION. Hold them in
    // the ROB behind an incomplete NOP, then check the first safe store
    // cycle, including when the FP result is in the commit spill cell.
    store_tag = 5;
    lane(0, Nop, 0, 'h50c);
    lane(1, FAdd, 81, 'h510);
    push(3, 2'b11);
    lane(0, Store, 0, 'h514);
    push(5, 2'b01);
    broadcast(4, 'h1, E_UNKNOWN, 5'h18);
    tick();
    broadcast(3, '0);
    assert (!store_clear && wb_valid && wb_tag == 4 && wb_phys == 81);
    tick();
    cdb_valid = 0;
    tick();
    assert (!store_clear && !flush);
    tick();
    assert (store_clear && !flush);
    if (!Skip) tick();
    assert (retire && retire_tag == 4 && rd_valid && rd_fp && rd_idx == 0);
    assert (csr_valid && csr_op == CSR_OP_CSRRS && csr_addr == CSR_FFLAGS && csr_data == 'h18);
    assert (store_clear && !flush && !trap);
    broadcast(5, '0);
    tick(1'b1);
    cdb_valid = 0;
    assert (!wb_valid && !flush);
    tick();
    if (!Skip) tick();
    assert (retire && retire_tag == 5 && !rd_valid && !flush);
    tick();
    assert (retired == 18);
    $display("PASS registered commit COMMIT_SPILL_SKIP=%b", Skip);
    done_o = 1;
  end
endmodule

// Both live entries can be downstream of the transfer cursor at once.
module buffered_rob_wrap_case #(
  parameter bit Blocks = 1'b0
) (
  output bit done_o
);
  import len5_config_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH       = 1;
    cfg.ROB_DEPTH         = 2;
    cfg.COMMIT_SPILL_SKIP = 1'b0;
    cfg.BB_COMMIT_EN      = Blocks;
    cfg.BB_MERGE_MODE     = Blocks ? BB_MERGE_FORWARD : BB_MERGE_OFF;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_BB_EVENT_T(Cfg) bb_event_t;
  typedef `LEN5_BB_IDX_T(Cfg) slot_t;

  bit clk, rst_n, flush, push, transfer, retire;
  logic ready, valid, tag, head, store_clear;
  bb_event_t bb;
  slot_t issue_block, lookup_block;
  bit lookup;
  logic lookup_valid;
  logic [1:0] pc_we;
  commit_entry_t entry;

  rob #(
    .Len5Cfg(Cfg)
  ) dut (
    .bb_i            (bb),
    .issue_block_i   (issue_block),
    .lookup_block_o  (lookup_block),
    .pending_o       (),
    .clk_i           (clk),
    .rst_ni          (rst_n),
    .flush_i         (flush),
    .issue_accept_i  (push),
    .issue_ready_o   (ready),
    .issue_data_i    (rob_entry_t'{res_ready: !bb.active, comm_type: COMM_TYPE_FP,
                                   rd_idx: 5'd31, rd_fp: 1'b1, rd_upd: 1'b1, default: '0}),
    .issue_phys_i    ('0),
    .issue_tail_idx_o(),
    .pc_we_o         (pc_we),
    .pc_write_o      (),
    .comm_pc_i       ('0),
    .lookup_idx_i    (lookup),
    .lookup_valid_o  (lookup_valid),
    .lookup_write_o  (),
    .lookup_phys_o   (),
    .complete_i      (1'b0),
    .complete_idx_i  ('0),
    .except_raised_i (1'b0),
    .except_code_i   (len5_pkg::E_UNKNOWN),
    .flags_i         ('0),
    .sb_mem_idx_i    (1'b0),
    .sb_mem_clear_o  (store_clear),
    .comm_valid_o    (valid),
    .comm_ready_i    (transfer),
    .comm_data_o     (entry),
    .comm_phys_o     (),
    .comm_idx_o      (tag),
    .retire_i        (retire),
    .head_idx_o      (head)
  );

  task automatic tick();
    #1 clk = 1;
    #1 clk = 0;
    #1;
  endtask

  initial begin
    bb          = '0;
    issue_block = '0;
    tick();
    rst_n = 1;

    if (Blocks) begin
      // Retag a surviving producer and allocate another slot on the same edge.
      bb.active   = 1;
      push        = 1;
      issue_block = 2;
      tick();
      assert (!valid && pc_we == '0 && lookup_valid && lookup_block == 2);
      issue_block = 5;
      bb.combine  = 1;
      bb.absorbed = 2;
      bb.survivor = 6;
      #1;
      assert (lookup_block == 6);
      tick();
      push       = 0;
      bb.combine = 0;
      #1;
      assert (lookup_valid && lookup_block == 6);
      lookup = 1;
      #1;
      assert (lookup_valid && lookup_block == 5);
      bb.kill[5] = 1;
      tick();
      assert (!lookup_valid);
      lookup = 0;
      #1;
      assert (lookup_valid && lookup_block == 6);

      // Replay must restore a full architectural register name in the same slots.
      flush = 1;
      tick();
      bb    = '0;
      flush = 0;
    end

    for (int pass = 0; pass < 2; pass++) begin
      push = 1;
      repeat (2) tick();
      push = 0;
      assert (!ready && valid && !tag && store_clear);
      assert (entry == commit_entry_t'{comm_type: COMM_TYPE_FP, rd_idx: 5'd31, rd_fp: 1'b1, rd_upd: 1'b1, default: '0});
      transfer = 1;
      tick();
      assert (valid && tag && !store_clear);
      tick();
      repeat (2) begin
        assert (!ready && !valid && !store_clear);
        tick();
      end
      // Release a full transfer window through either recovery or retirement.
      flush = pass == 0;
      retire = pass == 1;
      tick();
      if (retire) begin
        assert (ready && head && !valid);
        tick();
      end
      flush = 0;
      retire = 0;
      transfer = 0;
      assert (ready && !valid && !head);
    end

    // Retire slot zero while slot one transfers. Reuse zero on the next edge.
    push = 1;
    tick();
    transfer = 1;
    tick();
    push = 0;
    retire = 1;
    assert (valid && tag && !head);
    tick();
    assert (ready && head && !valid);
    push = 1;
    tick();
    assert (valid && !tag && !head && store_clear);
    $display("PASS two-entry buffered ROB wrap, squash and reuse BB_COMMIT_EN=%b", Blocks);
    done_o = 1;
  end
endmodule

module shared_ras_case #(
  parameter int unsigned OrderedDepth = 2,
  parameter int unsigned BlockDepth = 4
) (
  output bit done_o
);
  import len5_config_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;

    cfg                  = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH      = 2;
    cfg.BU_ISSUE_WIDTH   = 2;
    cfg.BP.RAS_EN        = 1'b1;
    cfg.BB_COMMIT_EN     = 1'b1;
    cfg.BB_DEPTH         = BlockDepth;
    cfg.CHECKPOINT_DEPTH = OrderedDepth;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  localparam int unsigned Rows = OrderedDepth > BlockDepth ? OrderedDepth : BlockDepth;

  typedef `LEN5_RAS_CHECKPOINT_T(Cfg) checkpoint_t;
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;

  bit clk, rst_n, flush, block_mode, retire;
  logic [1:0] issue_valid, issue_ready;
  rob_idx_t [1:0] issue_idx;
  checkpoint_t [1:0] issue_data;
  checkpoint_t resolved, retired;
  logic [BlockDepth-1:0] block_we;
  checkpoint_t block_write[BlockDepth], block_read[BlockDepth];

  branch_checkpoints #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i        (clk),
    .rst_ni       (rst_n),
    .flush_i      (flush),
    .issue_valid_i(issue_valid),
    .issue_ready_o(issue_ready),
    .issue_idx_i  (issue_idx),
    .checkpoint_i (issue_data),
    .resolve_idx_i(rob_idx_t'(OrderedDepth-1)),
    .resolved_o   (resolved),
    .retire_i     (retire),
    .retire_idx_i ('0),
    .retired_o    (retired),
    .block_mode_i (block_mode),
    .block_we_i   (block_we),
    .block_write_i(block_write),
    .block_read_o (block_read)
  );

  task automatic tick();
    #1 clk = 1;
    #1 clk = 0;
    #1;
  endtask

  initial begin
    assert ($bits(dut.checkpoint_q) == Rows * ($bits(checkpoint_t) - 1));
    block_mode  = 1;
    issue_valid = '0;
    issue_data  = '0;
    issue_idx   = '0;
    block_we    = '0;
    tick();
    rst_n = 1;

    // Fill both shared and block-only rows, then copy the last exit on a merge.
    foreach (block_write[b]) begin
      block_write[b] = '{count: 1, top: 64'hfedc_ba98_0000_0000 + 64'(b) * 4,
                         top_valid: 1, committed: b[0], writer: '1, default: '0};
    end

    block_we = '1;
    tick();
    foreach (block_read[b]) assert (block_read[b] == block_write[b]);

    block_we                  = BlockDepth'(1);
    block_write[0]            = block_read[BlockDepth-1];
    block_write[0].action     = 1;
    block_write[BlockDepth-1] = '0;
    tick();
    block_write[0].action = 0;
    assert (block_read[0] == block_write[0] && block_read[BlockDepth-1] == block_write[0]);

    // Replay starts with no ROB owners. Fill ordered checkpoints in lane pairs.
    block_we = '0;
    flush    = 1;
    tick();
    flush      = 0;
    block_mode = 0;
    assert (!resolved.action && !retired.action);

    for (int b = 0; b < OrderedDepth; b += 2) begin
      for (int i = 0; i < 2; i++) begin
        issue_idx[i]  = rob_idx_t'(b + i);
        issue_data[i] = '{action: 1, count: 1, top: 64'h1000 + 64'(b + i) * 4, top_valid: 1, default: '0};
      end

      issue_valid = '1;
      #1;
      assert (&issue_ready);
      tick();
    end

    issue_valid = '0;
    assert (issue_ready == '0 && resolved == issue_data[1]);
    assert (retired == checkpoint_t'{action: 1, count: 1, top: 64'h1000, top_valid: 1, default: '0});
    retire = 1;
    tick();
    assert (!retired.action && resolved == issue_data[1] && issue_ready == 2'b01);

    // A flush drops the other ordered tags before their rows are overwritten.
    retire = 0;
    flush  = 1;
    tick();
    flush      = 0;
    block_mode = 1;
    block_we   = '1;
    tick();
    assert (!resolved.action && !retired.action);
    foreach (block_read[b]) assert (block_read[b] == block_write[b]);
    $display("PASS shared RAS payload, %0d ordered and %0d block rows", OrderedDepth, BlockDepth);
    done_o = 1;
  end
endmodule

// Four physical input registers, block publication and precise replay.
module parallel_commit_case (
  output bit done_o
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;
  import csr_pkg::*;
  import instr_pkg::*;

  function automatic len5_cfg configuration();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;

    cfg.LEN5_MULTIPLE_ISSUES = 4;
    cfg.ISSUE_WIDTH          = 4;
    cfg.ALU_NUM_UNITS        = 4;
    cfg.FPU_NUM_UNITS        = 2;
    cfg.ROB_DEPTH            = 8;
    cfg.BB_COMMIT_EN         = 1;
    cfg.BB_MAX_INSTR         = 4;
    cfg.COMMIT_SPILL_SKIP    = 1;
    cfg.NUM_CDB              = 4;
    cfg.CDB_ROWS[0]          = cdb_row_t'({cdb_pair(PORT_FPU, 1), PORT_DIV, PORT_MUL, PORT_ALU});

    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = configuration();
  localparam bit ConfigValid = check_build(Cfg);
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;
  typedef `LEN5_CDB_DATA_T(Cfg) cdb_data_t;
  typedef `LEN5_BB_EVENT_T(Cfg) event_t;
  typedef `LEN5_BB_COUNT_T(Cfg) count_t;
  typedef `LEN5_BRANCH_WRITEBACK_T(rob_idx_t) branch_t;
  typedef `LEN5_OP_DATA_T(Cfg) operand_t;
  typedef logic [$clog2(Cfg.PHYS_REGS)-1:0] phys_idx_t;

  bit clk, rst_n;
  logic [3:0] issue_accept, issue_ready, cdb_valid, cdb_ready, wb_valid, live;
  rob_entry_t [3:0] issue_data;
  phys_idx_t [3:0] issue_phys, wb_phys;
  rob_idx_t [3:0] tail, wb_tag, live_tag;
  logic [3:0][XLEN-1:0] wb_data, live_data;
  cdb_data_t [3:0] cdb;
  branch_t branch, resolved;
  event_t bb;
  count_t retired;
  flags_t accrued;
  logic replay, retire, flush, trap, redirect_valid;
  rob_idx_t retire_tag;
  logic [XLEN-1:0] redirect_pc, csr_data;
  logic [CSR_ADDR_LEN-1:0] csr_addr;
  csr_op_t csr_op;
  rob_idx_t [3:0][2:0] source_tags;
  operand_t [3:0][2:0] operands;

  commit_stage #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i                   (clk),
    .rst_ni                  (rst_n),
    .ex_mis_flush_o          (flush),
    .except_flush_o          (trap),

    .issue_cfi_i             ('0),
    .serial_i                ('0),
    .stores_busy_i           ('0),
    .branch_i                (branch),
    .branch_o                (resolved),
    .bb_o                    (bb),
    .issue_block_o           (),
    .first_o                 (),
    .replay_o                (replay),
    .retired_o               (retired),
    .originals_o             (),
    .classes_o               (),
    .flags_o                 (accrued),
    .pending_o               (),
    .redirect_id_o           (),

    .issue_ras_checkpoint_i  ('0),
    .branch_exec_i           ('0),
    .retire_valid_o          (retire),
    .safe_frontier_o         (),
    .except_cfi_cut_o        (),
    .history_resolve_o       (),
    .restore_history_ptr_o   (),
    .restore_ras_checkpoint_o(),

    .fe_ready_i              (1'b1),
    .fe_except_raised_o      (redirect_valid),
    .fe_except_pc_o          (redirect_pc),

    .issue_accept_i          (issue_accept),
    .issue_ready_o           (issue_ready),
    .issue_data_i            (issue_data),
    .issue_instr_i           ('0),
    .issue_tail_idx_o        (tail),
    .issue_phys_i            (issue_phys),
    .issue_operand_i         ('0),
    .issue_resume_o          (),

    .cdb_valid_i             (cdb_valid),
    .cdb_data_i              (cdb),
    .cdb_ready_o             (cdb_ready),

    .sb_mem_idx_i            ('0),
    .sb_mem_clear_o          (),

    .wb_valid_o              (wb_valid),
    .wb_phys_o               (wb_phys),
    .wb_rob_idx_o            (wb_tag),
    .wb_value_o              (wb_data),

    .rd_valid_o              (),
    .rd_fp_o                 (),
    .rd_idx_o                (),
    .rd_rob_idx_o            (retire_tag),
    .rd_phys_o               (),

    .csr_valid_o             (),
    .csr_trap_enter_o        (),
    .csr_mret_commit_o       (),
    .csr_data_i              ('0),
    .csr_mtvec_i             ('0),
    .csr_mepc_i              ('0),
    .csr_comm_insn_o         (),
    .csr_op_o                (csr_op),
    .csr_addr_o              (csr_addr),
    .csr_rs1_idx_o           (),
    .csr_data_o              (csr_data)
  );

  for (genvar k = 0; k < 4; k++) begin : gen_live
    assign live[k]      = cdb_valid[k] && cdb_ready[k] && !cdb[k].except_raised && !flush;
    assign live_tag[k]  = cdb[k].rob_idx;
    assign live_data[k] = cdb[k].res_value;
  end

  operand_forwarding #(
    .Len5Cfg(Cfg)
  ) forwarding (
    .mapped_i     ('1),
    .pending_i    ('1),
    .rob_idx_i    (source_tags),
    .data_i       ('1),
    .cdb_valid_i  (live),
    .cdb_rob_idx_i(live_tag),
    .cdb_value_i  (live_data),
    .wb_valid_i   (wb_valid),
    .wb_rob_idx_i (wb_tag),
    .wb_value_i   (wb_data),
    .src_o        (operands)
  );

  task automatic tick();
    #1;
    if (rst_n) begin
      assert (!(|(issue_accept & ~issue_ready)));
      assert (cdb_ready == '1);
    end
    clk = 1;
    #1 clk = 0;
    #1;
  endtask

  task automatic bundle(int first_tag, logic [63:0] pc, comm_type_t [3:0] classes, int count = 4);
    issue_accept = 4'((1 << count) - 1);
    for (int i = 0; i < 4; i++) begin
      issue_phys[i] = phys_idx_t'(70 + first_tag + i);
      issue_data[i] = '{comm_type: classes[i], instr_pc: pc + 64'(4*i), rd_idx: 5'(i+1),
                        rd_fp: classes[i] == COMM_TYPE_FP,
                        rd_upd: !(classes[i] inside {COMM_TYPE_STORE, COMM_TYPE_BRANCH}), default: '0};
    end
    #1;
    for (int i = 0; i < count; i++) assert (tail[i] == rob_idx_t'(first_tag+i));
    tick();
    issue_accept = '0;
  endtask

  task automatic results(rob_idx_t [3:0] tags);
    cdb_valid = '1;
    for (int k = 0; k < 4; k++) begin
      cdb[k] = '{rob_idx: tags[k], res_value: 64'(tags[k])*16, except_code: E_UNKNOWN, default: '0};
    end
  endtask

  task automatic check_operands(rob_idx_t [2:0] tags);
    source_tags[0] = tags;
    #1;
    for (int j = 0; j < 3; j++) begin
      assert (operands[0][j].ready && operands[0][j].value == 64'(tags[j])*16);
    end
  endtask

  initial begin
    assert (ConfigValid);
    cdb_valid = '0;
    issue_accept = '0;
    issue_data = '0;
    issue_phys = '0;
    branch = '0;
    cdb = '0;
    source_tags = '0;
    tick();
    rst_n = 1;
    tick();

    // Four completions to A. B and C issue together at CDB capture.
    bundle(0, 'h100, {COMM_TYPE_INT_RF, COMM_TYPE_INT_RF, COMM_TYPE_FP, COMM_TYPE_FP});
    results({3'd0, 3'd2, 3'd3, 3'd1});
    cdb[0].flags.raw = 5'b10000;
    cdb[3].flags.raw = 5'b00001;
    check_operands({3'd3, 3'd0, 3'd1});
    assert (!bb.publish && wb_valid == '0 && dut.complete == '0);
    bundle(4, 'h110, {COMM_TYPE_INT_RF, COMM_TYPE_FP, COMM_TYPE_BRANCH, COMM_TYPE_INT_RF});
    assert (wb_valid == '1 && dut.complete == '1 && !bb.publish && dut.u_rob.occupied == '1);
    for (int k = 0; k < 4; k++) begin
      assert (wb_tag[k] == cdb[k].rob_idx && wb_data[k] == cdb[k].res_value);
      assert (wb_phys[k] == phys_idx_t'(70 + 32'(cdb[k].rob_idx)));
    end

    // Back-to-back inputs. B's branch redirects while C's younger results
    // occupy channels both below and above the resolving channel.
    results({3'd6, 3'd5, 3'd7, 3'd4});
    cdb[2].except_code = E_MISPREDICTION;
    cdb[3].flags.raw = '1;
    branch = '{valid: 1, rob_idx: 5, pc: 'h114, target: 'h200, taken: 1};
    check_operands({3'd4, 3'd0, 3'd2});
    assert (!bb.redirect && !resolved.valid);
    tick();
    cdb_valid = '0;
    assert (bb.publish && bb.head == 0 && retired == 4 && accrued.raw == 5'b10001);
    assert (bb.redirect && bb.restart == 1 && bb.kill == 4 && resolved == branch);
    assert (dut.cdb_valid_q == '1 && dut.complete == 4'b0101 && dut.u_rob.occupied == 8'hf0);
    assert (wb_valid == 4'b0001 && wb_tag[0] == 4 && wb_phys[0] == 74 && wb_data[0] == 64);
    branch = '0;
    tick();
    assert (bb.publish && bb.head == 1 && retired == 2 && accrued.raw == '0);
    assert (!bb.redirect && wb_valid == '0 && dut.u_rob.occupied == '0);
    tick();
    assert (!bb.publish && !replay);

    // A correct branch preserves both blocks. Each consumes two results
    // as the younger block accepts two more instructions.
    bundle(0, 'h200, {COMM_TYPE_FP, COMM_TYPE_INT_RF, COMM_TYPE_BRANCH, COMM_TYPE_FP});
    results({3'd3, 3'd1, 3'd2, 3'd0});
    branch = '{valid: 1, rob_idx: 1, pc: 'h204, target: 'h208, taken: 0};
    cdb[0].flags.raw = 5'b00011;
    cdb[3].flags.raw = 5'b01100;
    tick();
    assert (dut.complete == '1 && wb_valid == 4'b1011 && resolved == branch && !bb.redirect);
    cdb_valid = '0;
    branch = '0;
    bundle(4, 'h210, {4{COMM_TYPE_INT_RF}}, 2);
    assert (bb.publish && retired == 2 && accrued.raw == 5'b00011 && dut.u_rob.occupied == 8'h30);
    results({3'd5, 3'd0, 3'd0, 3'd4});
    cdb_valid = 4'b1001;
    tick();
    cdb_valid = '0;
    assert (!bb.publish && wb_valid == 4'b1001);
    tick();
    assert (bb.publish && retired == 4 && accrued.raw == 5'b01100 && dut.u_rob.occupied == '0);
    tick();

    // Repeat two concurrent faults in ordered replay. The older store
    // (channel 2) must win over the younger load (channel 1).
    for (int attempt = 0; attempt < 2; attempt++) begin
      assert (replay == (attempt == 1) && bb.active == (attempt == 0));
      bundle(0, 'h200, {COMM_TYPE_INT_RF, COMM_TYPE_LOAD, COMM_TYPE_STORE, COMM_TYPE_INT_RF});
      results({3'd3, 3'd1, 3'd2, 3'd0});
      cdb[1].except_raised = 1;
      cdb[1].except_code = E_LD_ACCESS_FAULT;
      cdb[1].res_value = 'h4000;
      cdb[2].except_raised = 1;
      cdb[2].except_code = E_ST_ADDR_MISALIGNED;
      cdb[2].res_value = 'h5001;
      tick();
      cdb_valid = '0;
      assert (dut.complete == '1 && wb_valid == 4'b1001 && !bb.publish);
      tick();
      if (attempt == 0) begin
        assert (!bb.publish && !retire && flush && redirect_valid && redirect_pc == 'h200);
        tick();
      end
    end
    assert (retire && retire_tag == 0 && dut.u_rob.occupied == 8'h0f);
    tick();
    assert (trap && flush && !retire && csr_addr == CSR_MEPC && csr_data == 'h204);
    tick();
    assert (csr_addr == CSR_MCAUSE && csr_data == XLEN'(E_ST_ADDR_MISALIGNED));
    tick();
    assert (csr_addr == CSR_MTVAL && csr_op == CSR_OP_SYSTEM && csr_data == 'h5001);
    repeat (4) tick();
    assert (bb.active && !replay && !bb.publish && !retire && dut.u_rob.occupied == '0);
    $display("PASS four registered CDBs, forwarding, FP flags, selective cancellation, fault age and ordered replay");
    done_o = 1;
  end
endmodule

module registered_commit_tb;
  wire direct, buffered, wrapped, shared, more_blocks, more_ordered, parallel_done;
  parallel_commit_case u_parallel (.done_o(parallel_done));
  registered_commit_case #(.Skip(1'b1)) u_direct (.done_o(direct));
  registered_commit_case #(.Skip(1'b0)) u_buffered (.done_o(buffered));
  buffered_rob_wrap_case u_wrap (.done_o(wrapped));
  buffered_rob_wrap_case #(.Blocks(1'b1)) u_shared (.done_o(shared));
  shared_ras_case u_more_blocks (.done_o(more_blocks));
  shared_ras_case #(
    .OrderedDepth(4),
    .BlockDepth  (2)
  ) u_more_ordered (
    .done_o(more_ordered)
  );

  initial begin
    wait (direct && buffered && wrapped && shared && more_blocks && more_ordered && parallel_done);
    $finish;
  end
endmodule
