// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module commit_effect_case #(parameter bit Skip = 1'b1) (
  input logic clk_i,
  output logic done_o
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.ROB_DEPTH = 8;
    user_cfg.BP.HISTORY_BITS = 8;
    user_cfg.COMMIT_SPILL_SKIP = Skip;
    return build_config(user_cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_CDB_DATA_T(Cfg) cdb_data_t;
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;

  logic rst_n = 1'b0;
  logic issue_valid, cdb_valid, issue_ready;
  logic ex_flush, except_flush;
  commit_effect_t effect;
  rob_entry_t [0:0] issue_entry;
  instr_t [0:0] issue_instr;
  logic [$clog2(Cfg.PHYS_REGS)-1:0] issue_phys;
  cdb_data_t result;
  typedef `LEN5_BRANCH_EXEC_T(Cfg) branch_exec_t;
  branch_exec_t branch_exec;
  logic retire_valid;
  typedef `LEN5_CFI_ID_T(Cfg) cfi_id_t;
  cfi_id_t frontier, cut_id;
  typedef `LEN5_RAS_CHECKPOINT_T(Cfg) ras_checkpoint_t;
  typedef `LEN5_BP_RESOLVE_T(Cfg) history_resolve_t;
  ras_checkpoint_t issued_checkpoint, ras_checkpoint, restore_checkpoint;
  history_resolve_t history_resolve;
  fetch_pkg::ras_action_t ras_action = fetch_pkg::RAS_NONE;
  cfi_id_t ras_id;
  logic ras_valid, ras_accept;
  logic [ALEN-1:0] ras_link, ras_top;
  typedef `LEN5_BP_PTR_T(Cfg) ptr_t;
  ptr_t confirmed, restore_ptr;
  logic branch_writeback;
  logic [ALEN-1:0] issued_pc[Cfg.ROB_DEPTH];
  logic [63:0] writeback_target;
  logic [7:0] confirmed_window;
  int unsigned observations, trap_flushes, restart_observations;
  int unsigned phase, writes;
  rob_idx_t issue_slot, retire_slot;
  fetch_pkg::cfi_kind_t issue_kind;
  fetch_pkg::compact_training_t training;
  typedef struct packed { logic dir_valid; } meta_t;
  logic [2:0] train;
  logic [3:0] occupancy;
  bit old_retired, replacement_retired;
  int unsigned reuse_writes;
  bit ecall_discard, ecall_flush;

  commit_stage #(.Len5Cfg(Cfg)) dut (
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
    .clk_i, .rst_ni(rst_n), .fe_ready_i(1'b1),
    .ex_mis_flush_o(ex_flush), .except_flush_o(except_flush),
    .branch_exec_i(branch_exec), .retire_valid_o(retire_valid),
    .issue_ras_checkpoint_i(issued_checkpoint),
    .safe_frontier_o(frontier), .except_cfi_cut_o(cut_id),
    .history_resolve_o(history_resolve), .restore_history_ptr_o(restore_ptr),
    .restore_ras_checkpoint_o(restore_checkpoint),
    .issue_accept_i(issue_valid && issue_ready),
    .issue_ready_o(issue_ready),
    .issue_data_i(issue_entry),
    .issue_instr_i(issue_instr),
    .issue_tail_idx_o(issue_slot), .rd_rob_idx_o(retire_slot),
    .issue_phys_i(issue_phys), .issue_operand_i('0),
    .sb_mem_idx_i('0), .cdb_valid_i(cdb_valid), .cdb_data_i(result),
    .csr_data_i('0), .csr_mtvec_i('0), .csr_mepc_i('0)
  );

  assign effect = dut.comm_reg_valid ? dut.cu_effect : COMMIT_EFFECT_NONE;
  assign confirmed = dut.gen_history.confirmed_q;

  bp_ras #(.Len5Cfg(Cfg)) u_ras (
    .clk_i, .rst_ni(rst_n), .valid_o(ras_valid), .top_o(ras_top),
    .accept_i(ras_accept), .action_i(ras_action), .action_id_i(ras_id), .link_i(ras_link),
    .checkpoint_o(ras_checkpoint), .safe_frontier_i(frontier),
    .restore_i(except_flush), .restore_cut_i(cut_id), .restore_checkpoint_i(restore_checkpoint)
  );

  always_ff @(posedge clk_i) begin
    if (issue_valid && issue_ready) issued_pc[issue_slot] <= issue_entry[0].instr_pc;
  end

  assign issue_kind = tb_fetch_pkg::cfi_kind(issue_instr[0]);

  branch_training_queue #(
    .Depth(8), .ROB_T(rob_idx_t), .META_T(meta_t), .PTR_T(ptr_t)
  ) u_btq (
    .bb_i              ('0),
    .issue_block_i     ('0),
    .clk_i, .rst_ni(rst_n), .issue_valid_i(issue_valid && issue_ready && issue_kind != fetch_pkg::CF_NONE),
    .issue_rob_i(issue_slot), .issue_key_i(issue_entry[0].instr_pc[29:2]), .issue_kind_i(issue_kind), .issue_meta_i('0), .issue_history_ptr_i('0),
    .branch_writeback_i('{valid: branch_writeback, rob_idx: result.rob_idx, taken: branch_exec.taken,
                         pc: issued_pc[result.rob_idx], target: writeback_target}),
    .observe_valid_i(retire_valid), .observe_rob_i(retire_slot),
    .flush_i(ex_flush),
    .train_valid_o(train), .train_ready_i('1), .train_done_i(train),
    .train_o(training), .train_meta_o(), .train_history_ptr_o()
  );

  assign occupancy = u_btq.count_q;

  bp_history_ring #(.Len5Cfg(Cfg)) u_history (
    .clk_i, .rst_ni(rst_n), .advance_i(1'b0), .count_i('0), .taken_i(1'b0),
    .restore_i(1'b0), .restore_ptr_i(confirmed), .resolve_i(history_resolve.valid),
    .resolve_ptr_i(history_resolve.ptr), .resolve_taken_i(history_resolve.taken),
    .train_ptr_i('0), .lookup_ptr_o(), .restored_history_o(confirmed_window),
    .train_history_o(), .departing_o()
  );

  task automatic issue(int unsigned number, logic [31:0] insn, logic ready);
    @(negedge clk_i);
    issue_valid = 1'b1;
    issue_entry = '0;
    issue_instr[0].raw = insn;
    issue_entry[0].instr_pc = 64'(number) << 2;
    issue_entry[0].rd_idx = insn[11:7];
    issue_entry[0].res_ready = ready;
    issue_phys = '0;

    casez (insn)
      instr_pkg::ADDI:  issue_entry[0].comm_type = COMM_TYPE_INT_RF;
      instr_pkg::LD:    issue_entry[0].comm_type = COMM_TYPE_LOAD;
      instr_pkg::BEQ:   issue_entry[0].comm_type = COMM_TYPE_BRANCH;
      instr_pkg::ECALL: issue_entry[0].comm_type = COMM_TYPE_ECALL;
      instr_pkg::JAL, instr_pkg::JALR: begin
        issue_entry[0].comm_type = COMM_TYPE_JUMP;
        issue_entry[0].rd_upd = |insn[11:7];
        if (issue_entry[0].rd_upd) issue_phys = $bits(issue_phys)'(64 + number);
      end
      default: $fatal(1, "Unexpected test instruction %h", insn);
    endcase

    do @(posedge clk_i); while (!issue_ready);
    @(negedge clk_i);
    issue_valid = 1'b0;
  endtask

  task automatic complete(rob_idx_t owner, logic fault, except_code_t code,
                          bit cfi = 0, logic [63:0] target = 0);
    @(negedge clk_i);
    result = '0;
    result.rob_idx = owner;
    result.except_raised = fault;
    result.except_code = code;
    cdb_valid = 1'b1;
    branch_writeback = cfi;
    writeback_target = target;
    #1;
    if (cfi) assert ($onehot(u_btq.resolve_match));
    @(negedge clk_i);
    cdb_valid = 1'b0;
    branch_writeback = 1'b0;
  endtask

  task automatic predict_ras(fetch_pkg::ras_action_t action, cfi_id_t id, logic [ALEN-1:0] link);
    @(negedge clk_i);
    ras_accept = 1'b1;
    ras_action = action;
    ras_id = id;
    ras_link = link;
    #1;
    issued_checkpoint = ras_checkpoint;
    @(negedge clk_i);
    ras_accept = 1'b0;
    ras_action = fetch_pkg::RAS_NONE;
  endtask

  always @(posedge clk_i) begin
    if (rst_n && !done_o) begin
      if (|train) begin
        assert (train == 3'b011);
        case (phase)
          0: begin
            assert (observations >= writes + 2 && confirmed > ptr_t'(writes));
            assert (training.pc == (64'(writes + 1) << 2));
            assert (training.taken == !writes[0]);
          end
          1: assert (writes == 7 && restart_observations == 1 && training.pc == 36);
          3: begin
            assert (reuse_writes == 0 ? old_retired && training.pc == 0 :
                reuse_writes == 1 && replacement_retired && training.pc == 32);
            reuse_writes++;
          end
          4: assert (training.pc inside {64'd4, 64'd8});
          default: $fatal(1, "training after discard");
        endcase
        writes++;
      end
      if (except_flush) begin
        trap_flushes++;
        if (phase == 5) begin
          assert (ecall_discard && ex_flush && occupancy == 1 && !retire_valid);
          ecall_flush = 1;
        end
      end
      if (effect != COMMIT_EFFECT_NONE) begin
        logic [63:0] pc;
        pc = dut.comm_reg_data.data.instr_pc;
        case (phase)
          0: begin
            assert (effect == COMMIT_EFFECT_RETIRE);
            assert (retire_valid);
            assert (pc == (64'(observations) << 2));
            if (observations == 0 || observations == 8) begin
              assert (u_btq.observe_match == '0);
            end else begin
              assert ($onehot(u_btq.observe_match));
            end
          end
          1: begin
            assert (effect == COMMIT_EFFECT_BRANCH_RESTART && ex_flush && pc == 64'd36);
            assert (retire_valid);
            restart_observations++;
          end
          2: assert (effect == COMMIT_EFFECT_DISCARD && except_flush && pc == 64'd44);
          3: begin
            assert (effect == COMMIT_EFFECT_RETIRE);
            if (pc == 0) old_retired = 1;
            if (pc == 32) replacement_retired = 1;
          end
          4: if (except_flush && effect == COMMIT_EFFECT_DISCARD)
            assert (cut_id == cfi_id_t'(1) && restore_checkpoint.top == 64'h204 &&
                    restore_checkpoint.count == 2 && restore_checkpoint.top_valid);
          5: if (effect == COMMIT_EFFECT_DISCARD) begin
            assert (!ex_flush && occupancy == 1 && !retire_valid);
            ecall_discard = 1;
          end
          6: assert (effect == COMMIT_EFFECT_DISCARD && except_flush && !retire_valid);
          default: $fatal(1, "unexpected commit observation");
        endcase
        if (phase == 1) assert (frontier == cfi_id_t'(7));
        observations++;
      end
    end
  end

  initial begin
    repeat (3) @(negedge clk_i);
    rst_n = 1'b1;
    issue(0, 32'h00000013, 1'b0);
    for (int i = 1; i < 8; i++) begin
      issue(i, 32'h00000063, 1'b0);
      branch_exec = '{valid: 1'b1, rob_idx: rob_idx_t'(i),
                      conditional: 1'b1,
                      taken: i[0], default: '0};
      @(negedge clk_i);
      branch_exec.valid = 1'b0;
      complete(rob_idx_t'(i), 1'b0, E_I_ADDR_MISALIGNED, 1'b1, 64'(i)*4);
    end
    repeat (8) @(negedge clk_i);
    assert (observations == 0 && writes == 0 && occupancy == 7 && frontier == '1 && confirmed == '0);
    complete(0, 1'b0, E_I_ADDR_MISALIGNED);
    issue(8, 32'h00000013, 1'b1);
    repeat (15) @(negedge clk_i);
    assert (observations == 9 && confirmed == ptr_t'(7) && confirmed_window == 8'h55 && frontier == cfi_id_t'(6));

    phase = 1;
    issue(9, 32'h00000063, 1'b0);
    issue(10, 32'h00000013, 1'b1);
    // Slot 1 has been reused for the branch at PC 36.
    assert (dut.u_rob.data_valid[1] && dut.u_rob.data[1].instr_pc == 64'd36);
    branch_exec = '{valid: 1'b1, rob_idx: rob_idx_t'(1), conditional: 1'b1,
        taken: 1'b1, default: '0};
    @(negedge clk_i);
    branch_exec.valid = 1'b0;
    complete(1, 1'b0, E_MISPREDICTION, 1'b1, 64'd28);
    repeat (10) @(negedge clk_i);
    assert (observations == 10 && restart_observations == 1 && writes == 8 && occupancy == 0 &&
        confirmed == ptr_t'(8) && confirmed_window == 8'hAB && frontier == cfi_id_t'(7));

    phase = 2;
    issue(11, 32'h00003003, 1'b0);
    issue(12, 32'h00000063, 1'b0);
    branch_exec = '{valid: 1'b1, rob_idx: rob_idx_t'(1),
        conditional: 1'b1, default: '0};
    @(negedge clk_i);
    branch_exec.valid = 0;
    assert (history_resolve.ptr == ptr_t'(9) && confirmed == ptr_t'(8));
    complete(1, 1'b0, E_I_ADDR_MISALIGNED, 1'b1, 64'd48);
    complete(0, 1'b1, E_LD_ADDR_MISALIGNED);
    repeat (14) @(negedge clk_i);
    assert (trap_flushes == 2 && observations == 11 && writes == 8 && occupancy == 0 && confirmed == ptr_t'(8) && confirmed_window == 8'hAB &&
        restore_ptr == confirmed && cut_id == cfi_id_t'(7));
    // Fill the ROB, then reissue its head slot on the first available cycle.
    // The old retirement must precede execution of the replacement.
    phase = 3;
    rst_n = 0;
    repeat (3) @(negedge clk_i);
    rst_n = 1;
    issue(0, 32'h00000063, 1'b0);
    branch_exec = '{valid: 1'b1, rob_idx: '0, conditional: 1'b1,
        taken: 1'b1, default: '0};
    @(negedge clk_i);
    branch_exec.valid = 0;
    for (int i = 1; i < 8; i++) issue(i, 32'h00000013, 1'b0);
    complete(0, 1'b0, E_I_ADDR_MISALIGNED, 1'b1);
    issue(8, 32'h00000063, 1'b0);
    branch_exec = '{valid: 1'b1, rob_idx: '0, conditional: 1'b1,
        default: '0};
    #1;
    assert (history_resolve.valid && !history_resolve.taken);
    assert (old_retired && frontier == cfi_id_t'(0));
    @(negedge clk_i);
    branch_exec.valid = 0;
    repeat (2) @(negedge clk_i);
    assert (reuse_writes == 1 && occupancy == 1 && train == 0);
    for (int i = 1; i < 8; i++) complete(rob_idx_t'(i), 1'b0, E_I_ADDR_MISALIGNED);
    complete(0, 1'b0, E_I_ADDR_MISALIGNED, 1'b1, 64'd32);
    repeat (6) @(negedge clk_i);
    assert (reuse_writes == 2 && occupancy == 0);
    // Two calls wait behind the stalled head. Both checkpoints
    // become confirmed in order. An older trap then discards a
    // resolved return and restores its overwritten top.
    phase = 4;
    rst_n = 0;
    repeat (3) @(negedge clk_i);
    rst_n = 1;
    issue(0, 32'h00000013, 1'b0);
    for (int i = 1; i <= 2; i++) begin
      predict_ras(fetch_pkg::RAS_PUSH, cfi_id_t'(i-1), 64'(i)*256 + 4);
      issue(i, 32'h000000ef, 1'b0);
      branch_exec = '{valid: 1'b1, rob_idx: rob_idx_t'(i),
          taken: 1'b1, default: '0};
      @(negedge clk_i);
      branch_exec.valid = 0;
      complete(rob_idx_t'(i), 1'b0, E_I_ADDR_MISALIGNED, 1'b1, 64'(i)*4);
    end
    repeat (6) @(negedge clk_i);
    assert (frontier == '1 && !u_ras.cells_q[2].committed && occupancy == 2);
    complete(0, 1'b0, E_I_ADDR_MISALIGNED);
    repeat (6) @(negedge clk_i);
    assert (frontier == cfi_id_t'(1) && u_ras.cells_q[2].committed);

    issued_checkpoint = '0;
    issue(3, 32'h00003003, 1'b0);
    predict_ras(fetch_pkg::RAS_POP, cfi_id_t'(2), '0);
    issue(4, 32'h00008067, 1'b0);
    branch_exec = '{valid: 1'b1, rob_idx: rob_idx_t'(4),
        taken: 1'b1, default: '0};
    @(negedge clk_i);
    branch_exec.valid = 0;
    assert (restore_checkpoint.top == 64'h104 && restore_checkpoint.count == 1);
    complete(4, 1'b0, E_I_ADDR_MISALIGNED, 1'b1, 64'd16);
    for (int i = 3; i <= 6; i++)
      predict_ras(fetch_pkg::RAS_PUSH, cfi_id_t'(i), 64'(i)*256 + 4);
    assert (u_ras.cells_q[2].address == 64'h304 && u_ras.cells_q[1].address == 64'h604);
    complete(rob_idx_t'(3), 1'b1, E_LD_ADDR_MISALIGNED);
    repeat (14) @(negedge clk_i);
    assert (ras_valid && ras_top == 64'h204 && !u_ras.cells_q[1].valid && occupancy == 0);
    predict_ras(fetch_pkg::RAS_POP, cfi_id_t'(2), '0);
    assert (!ras_valid);

    // ECALL's actual backend flush follows the first trap CSR update.
    phase = 5;
    issued_checkpoint = '0;
    issue(5, 32'h00000073, 1'b0);
    issue(6, 32'h00000063, 1'b0);
    branch_exec = '{valid: 1'b1, rob_idx: rob_idx_t'(1),
        conditional: 1'b1, default: '0};
    @(negedge clk_i);
    branch_exec.valid = 0;
    complete(1, 1'b0, E_I_ADDR_MISALIGNED, 1'b1, 64'd24);
    complete('0, 1'b0, E_I_ADDR_MISALIGNED);
    repeat (14) @(negedge clk_i);
    assert (ecall_discard && ecall_flush && occupancy == 0 && frontier == cfi_id_t'(1));

    // A faulting conditional can write back to the BTQ, but cannot train.
    phase = 6;
    issue(7, 32'h00000163, 1'b0);
    branch_exec = '{valid: 1'b1, fault: 1'b1, conditional: 1'b1, rob_idx: '0,
        taken: 1'b1};
    #1;
    assert (!history_resolve.valid);
    @(negedge clk_i);
    branch_exec.valid = 0;
    complete('0, 1'b1, E_I_ADDR_MISALIGNED, 1'b1, 64'd30);
    assert (occupancy == 1 && train == 0);
    repeat (14) @(negedge clk_i);
    assert (occupancy == 0 && train == 0);

    $display("PASS ordered BTQ training, safe history and RAS recovery, restart, discard and ROB reuse, COMMIT_SPILL_SKIP=%b", Skip);
    done_o = 1'b1;
  end
endmodule

module commit_effect_tb;
  logic clk = 1'b0;
  wire direct_done, spill_done;
  always #5 clk = ~clk;
  commit_effect_case #(.Skip(1'b1)) direct (.clk_i(clk), .done_o(direct_done));
  commit_effect_case #(.Skip(1'b0)) spill (.clk_i(clk), .done_o(spill_done));
  initial begin
    wait (direct_done && spill_done);
    $finish;
  end
  initial #3000 $fatal(1, "commit effects timeout");
endmodule
