`include "len5_typedef.svh"
// Copyright 2019 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License.  You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: commit_stage.sv
// Author: Michele Caon
// Date: 20/11/2019

module commit_stage #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type branch_exec_t = `LEN5_BRANCH_EXEC_T(Len5Cfg),
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type ras_checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg),
  localparam type cfi_id_t = `LEN5_CFI_ID_T(Len5Cfg),
  localparam type history_ptr_t = `LEN5_BP_PTR_T(Len5Cfg),
  localparam type history_resolve_t = `LEN5_BP_RESOLVE_T(Len5Cfg)
) (
  input logic clk_i,
  input logic rst_ni,

  // Flush signals
  output logic ex_mis_flush_o,  // flush after misprediction
  output logic except_flush_o,  // flush after exception

  // Allocation and branch execution
  input  ras_checkpoint_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ras_checkpoint_i,
  input  branch_exec_t                              branch_exec_i,

  // Predictor retirement and recovery
  output logic                        retire_valid_o,
  output cfi_id_t                     safe_frontier_o,
  output cfi_id_t                     except_cfi_cut_o,
  output history_resolve_t            history_resolve_o,
  output history_ptr_t                restore_history_ptr_o,
  output ras_checkpoint_t             restore_ras_checkpoint_o,

  // Data to frontend
  input  logic                      fe_ready_i,
  output logic                      fe_except_raised_o,
  output logic [len5_pkg::XLEN-1:0] fe_except_pc_o,

  // Issue logic <--> commit stage
  input  logic                   [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_valid_i,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_ready_o,
  input  expipe_pkg::rob_entry_t [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_data_i,
  output rob_idx_t               [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_tail_idx_o,
  input  rob_idx_t               [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs1_rob_idx_i,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs1_ready_o,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_rs1_value_o,
  input  rob_idx_t               [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs2_rob_idx_i,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs2_ready_o,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_rs2_value_o,
  input  rob_idx_t               [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs3_rob_idx_i,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs3_ready_o,
  output logic                   [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_rs3_value_o,

  // resume execution after stall
  output logic issue_resume_o,

  /* Common data bus (CDB) */
  input  logic      cdb_valid_i,
  input  cdb_data_t cdb_data_i,
  output logic      cdb_ready_o,

  // Commit logic <--> store buffer
  input  rob_idx_t sb_mem_idx_i,   // executing store ROB index
  output logic     sb_mem_clear_o, // store is clear to execute

  // Commit logic <--> int register files and status
  output logic int_rs_valid_o,
  output logic int_rf_valid_o,
  // Commit logic <--> fp register files and status
  output logic fp_rs_valid_o,
  output logic fp_rf_valid_o,

  // Data to the register files and status tables
  output logic [len5_pkg::REG_IDX_LEN-1:0] rd_idx_o,  // the index of the destination register (rd)
  output rob_idx_t rd_rob_idx_o,  // ROB tag of the committing register-status update
  output logic [len5_pkg::XLEN-1:0] rd_value_o,  // the value to be stored in rd

  // CSRs
  output logic csr_valid_o,
  output logic csr_trap_enter_o,
  output logic csr_mret_commit_o,
  input csr_pkg::csr_t csr_data_i,
  input csr_pkg::csr_mtvec_t csr_mtvec_i,  // mtvec data
  input csr_pkg::csr_mepc_t csr_mepc_i,
  output expipe_pkg::comm_csr_instr_t csr_comm_insn_o,  // committing instruction type
  output csr_pkg::csr_op_t csr_op_o,
  output logic [csr_pkg::CSR_ADDR_LEN-1:0] csr_addr_o,
  output logic [len5_pkg::REG_IDX_LEN-1:0] csr_rs1_idx_o,
  output logic [len5_pkg::XLEN-1:0] csr_data_o,
  output logic [len5_pkg::REG_IDX_LEN-1:0] csr_rd_idx_o
);

  import len5_config_pkg::*;
  import expipe_pkg::*;
  import len5_pkg::*;
  import csr_pkg::*;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------
  // Retirement restores the RAS top as committed. Execution also needs the writer ID.
  typedef struct packed {
    `LEN5_RAS_SP_T(Len5Cfg)                    sp;
    `LEN5_RAS_COUNT_T(Len5Cfg)                 count;
    logic [(Len5Cfg.BP.RAS_EN ? ALEN : 1)-1:0] top;
    logic                                      top_valid;
  } ras_top_t;

  // Input register data
  // -------------------
  typedef struct packed {
    ras_top_t      ras_top;
    logic          ras_action;
    logic          selected_head;
    commit_entry_t data;
    rob_idx_t      rob_idx;
  } inreg_data_t;

  // The buffered output exposes only the result and ROB tag at the low end.
  typedef struct packed {
    commit_result_t result;
    rob_idx_t       rob_idx;
  } spill_forward_t;

  inreg_data_t inreg_data_in, inreg_data_out;

  // Commit decoder
  // --------------
  comm_type_t cd_comm_type;
  commit_effect_t cu_effect;
  csr_op_t    cd_csr_op;

  // Branch retirement
  // -----------------
  ras_checkpoint_t branch_ras_checkpoint;
  logic retire, work_retire, head_retire, branch_restart, discard;
  logic branch_resolved;
  logic retire_cfi, confirm_prefix, clear_work;
  cfi_id_t safe_cfi_q, closed_cfi;
  rob_idx_t work_cfi_count_q;

  // ROB <--> input register
  // -----------------------
  logic          rob_reg_valid;
  logic          reg_rob_ready;
  commit_entry_t rob_reg_head_entry;
  rob_idx_t      rob_reg_idx;

  // Store write authorization
  // -------------------------
  logic rob_sb_mem_clear;
  logic inreg_blocks_store, spill_blocks_store;

  // ROB <--> operand forwarding logic
  // ---------------------------------
  logic [Len5Cfg.ISSUE_WIDTH-1:0] rob_opfwd_rs1_valid, rob_opfwd_rs1_ready;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][XLEN-1:0] rob_opfwd_rs1_value;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] rob_opfwd_rs2_valid, rob_opfwd_rs2_ready;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][XLEN-1:0] rob_opfwd_rs2_value;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] rob_opfwd_rs3_valid, rob_opfwd_rs3_ready;
  logic        [Len5Cfg.ISSUE_WIDTH-1:0][XLEN-1:0] rob_opfwd_rs3_value;

  // Input register <--> commit CU
  // -----------------------------
  logic                                            inreg_cu_mispredicted;
  logic                                            cu_inreg_ready;
  logic                                            inreg_cu_valid;

  // Input registers <--> outputs
  // ----------------------------
  logic           inreg_buff_full;
  spill_forward_t inreg_buff_data;

  // Committing instruction register
  // -------------------------------
  logic comm_reg_en, comm_reg_clr;
  inreg_data_t comm_reg_data;
  csr_op_t     comm_reg_csr_op;
  logic        comm_reg_valid;

  // Commit adder
  // ------------
  logic [XLEN-1:0] adder_op, adder_out;

  // Destination register MUX
  // ------------------------
  comm_rd_sel_t                     cu_rd_sel;
  logic          [        XLEN-1:0] rd_value;

  // CSR data MUX
  // ------------
  comm_csr_sel_t                    cu_csr_sel;
  logic          [CSR_ADDR_LEN-1:0] cu_csr_addr;
  logic          [        XLEN-1:0] csr_data;
  logic          [CSR_ADDR_LEN-1:0] csr_addr;

  // Commit CU <--> others
  // ---------------------
  logic                             cu_csr_override;
  logic                             cu_mis_flush;
  logic                             cu_except_flush;
  logic                             cu_pc_sel_mepc;

  // ---------------
  // COMMIT PIPELINE
  // ---------------
  //     cdb    \                            /    COMMIT CU   \     / register file(s)
  //              } > ROB > ROB HEAD BUFFER { COMMIT REGISTER  } > { csrs
  // issue logic /                           \ COMMIT DECODER /     \ special cases

  // Reorder buffer (ROB)
  // --------------------
  rob #(
    .Len5Cfg(Len5Cfg)
  ) u_rob (
    .clk_i                  (clk_i),
    .rst_ni                 (rst_ni),
    .flush_i                (cu_mis_flush),
    .issue_valid_i          (issue_valid_i),
    .issue_ready_o          (issue_ready_o),
    .issue_data_i           (issue_data_i),
    .issue_tail_idx_o       (issue_tail_idx_o),
    .issue_rs1_rob_idx_i    (issue_rs1_rob_idx_i),
    .opfwd_rs1_valid_o      (rob_opfwd_rs1_valid),
    .opfwd_rs1_ready_o      (rob_opfwd_rs1_ready),
    .opfwd_rs1_value_o      (rob_opfwd_rs1_value),
    .issue_rs2_rob_idx_i    (issue_rs2_rob_idx_i),
    .opfwd_rs2_valid_o      (rob_opfwd_rs2_valid),
    .opfwd_rs2_ready_o      (rob_opfwd_rs2_ready),
    .opfwd_rs2_value_o      (rob_opfwd_rs2_value),
    .issue_rs3_rob_idx_i    (issue_rs3_rob_idx_i),
    .opfwd_rs3_valid_o      (rob_opfwd_rs3_valid),
    .opfwd_rs3_ready_o      (rob_opfwd_rs3_ready),
    .opfwd_rs3_value_o      (rob_opfwd_rs3_value),
    .sb_mem_idx_i           (sb_mem_idx_i),
    .sb_mem_clear_o         (rob_sb_mem_clear),
    .comm_valid_o           (rob_reg_valid),
    .comm_ready_i           (reg_rob_ready),
    .comm_data_o            (rob_reg_head_entry),
    .comm_idx_o             (rob_reg_idx),
    .branch_slot_i          (branch_exec_i.rob_idx),
    .issue_ras_checkpoint_i (issue_ras_checkpoint_i),
    .branch_ras_checkpoint_o(branch_ras_checkpoint),
    .commit_ras_action_o    (inreg_data_in.ras_action),
    .commit_ras_sp_o        (inreg_data_in.ras_top.sp),
    .commit_ras_count_o     (inreg_data_in.ras_top.count),
    .commit_ras_top_o       (inreg_data_in.ras_top.top),
    .commit_ras_top_valid_o (inreg_data_in.ras_top.top_valid),
    .comm_selected_head_o   (inreg_data_in.selected_head),
    .cdb_valid_i            (cdb_valid_i),
    .cdb_data_i             (cdb_data_i),
    .cdb_ready_o            (cdb_ready_o)
  );

  // ROB head buffer
  // ---------------
  assign inreg_data_in.data    = rob_reg_head_entry;
  assign inreg_data_in.rob_idx = rob_reg_idx;

  // Input spill cell
  spill_cell_ext #(
    .DATA_T  (inreg_data_t),
    .SKIP    (Len5Cfg.COMMIT_SPILL_SKIP),
    .BUFFER_T(spill_forward_t)
  ) u_input_reg (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .flush_i    (cu_mis_flush),
    .valid_i    (rob_reg_valid),
    .ready_i    (cu_inreg_ready),
    .valid_o    (inreg_cu_valid),
    .ready_o    (reg_rob_ready),
    .data_i     (inreg_data_in),
    .data_o     (inreg_data_out),
    .buff_full_o(inreg_buff_full),
    .buff_data_o(inreg_buff_data)
  );

  // Operand forwarding
  // ------------------
  operand_forwarding #(
    .Len5Cfg(Len5Cfg)
  ) u_operand_forwarding (
    .issue_rs1_rob_idx_i  (issue_rs1_rob_idx_i),
    .issue_rs1_ready_o    (issue_rs1_ready_o),
    .issue_rs1_value_o    (issue_rs1_value_o),
    .issue_rs2_rob_idx_i  (issue_rs2_rob_idx_i),
    .issue_rs2_ready_o    (issue_rs2_ready_o),
    .issue_rs2_value_o    (issue_rs2_value_o),
    .issue_rs3_rob_idx_i  (issue_rs3_rob_idx_i),
    .issue_rs3_ready_o    (issue_rs3_ready_o),
    .issue_rs3_value_o    (issue_rs3_value_o),
    .rob_opfwd_rs1_valid_i(rob_opfwd_rs1_valid),
    .rob_opfwd_rs1_ready_i(rob_opfwd_rs1_ready),
    .rob_opfwd_rs1_value_i(rob_opfwd_rs1_value),
    .rob_opfwd_rs2_valid_i(rob_opfwd_rs2_valid),
    .rob_opfwd_rs2_ready_i(rob_opfwd_rs2_ready),
    .rob_opfwd_rs2_value_i(rob_opfwd_rs2_value),
    .rob_opfwd_rs3_valid_i(rob_opfwd_rs3_valid),
    .rob_opfwd_rs3_ready_i(rob_opfwd_rs3_ready),
    .rob_opfwd_rs3_value_i(rob_opfwd_rs3_value),
    .cdb_valid_i          (cdb_valid_i),
    .cdb_rob_idx_i        (cdb_data_i.rob_idx),
    .cdb_value_i          (cdb_data_i.res_value),
    .inreg_buff_full_i    (inreg_buff_full),
    .inreg_buff_rob_idx_i (inreg_buff_data.rob_idx),
    .inreg_buff_value_i   (inreg_buff_data.result.res_value),
    .inreg_cu_valid_i     (inreg_cu_valid),
    .inreg_rob_idx_i      (inreg_data_out.rob_idx),
    .inreg_value_i        (inreg_data_out.data.result.res_value),
    .comm_reg_valid_i     (comm_reg_valid),
    .comm_reg_rob_idx_i   (comm_reg_data.rob_idx),
    .comm_reg_value_i     (comm_reg_data.data.result.res_value)
  );

  // Committing instruction register
  // -------------------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : comm_reg
    if (!rst_ni) begin
      comm_reg_data   <= 'h0;
      comm_reg_csr_op <= CSR_OP_CSRRW;
      comm_reg_valid  <= 1'b0;
    end else if (comm_reg_clr) begin
      comm_reg_data   <= 'h0;
      comm_reg_csr_op <= CSR_OP_CSRRW;
      comm_reg_valid  <= 1'b0;
    end else if (comm_reg_en) begin
      comm_reg_data   <= inreg_data_out;
      comm_reg_csr_op <= cd_csr_op;
      comm_reg_valid  <= inreg_cu_valid;
    end
  end

  // Commit decoder
  // --------------
  commit_decoder u_comm_decoder (
    .instruction_i  (inreg_data_out.data.instruction),
    .except_raised_i(inreg_data_out.data.result.except_raised),
    .comm_type_o    (cd_comm_type),
    .csr_op_o       (cd_csr_op)
  );

  // Commit control unit
  // -------------------
  // NOTE: the commit CU is a Moore FSM that receives inputs from the commit
  //       logic input register (spill cell). Since its output will only be
  //       available the next cycle, the instruction is buffered inside the
  //       'comm_reg' register above.

  // Misprediction detection
  assign inreg_cu_mispredicted = inreg_data_out.data.result.except_code == E_MISPREDICTION;

  // Control unit
  commit_cu u_commit_cu (
    .effect_o           (cu_effect),
    .clk_i             (clk_i),
    .rst_ni            (rst_ni),
    .comm_type_i       (cd_comm_type),
    .mispredict_i      (inreg_cu_mispredicted),
    .comm_reg_en_o     (comm_reg_en),
    .comm_reg_clr_o    (comm_reg_clr),
    .comm_rd_sel_o     (cu_rd_sel),
    .comm_csr_sel_o    (cu_csr_sel),
    .valid_i           (inreg_cu_valid),
    .ready_o           (cu_inreg_ready),
    .res_ready_i       (inreg_data_out.data.res_ready),
    // Exception recovery continues after the input spill cell has been flushed.
    .except_code_i     (comm_reg_data.data.result.except_code),
    .int_rs_valid_o    (int_rs_valid_o),
    .int_rf_valid_o    (int_rf_valid_o),
    .fp_rs_valid_o     (fp_rs_valid_o),
    .fp_rf_valid_o     (fp_rf_valid_o),
    .csr_valid_o       (csr_valid_o),
    .csr_override_o    (cu_csr_override),
    .csr_trap_enter_o  (csr_trap_enter_o),
    .csr_mret_commit_o (csr_mret_commit_o),
    .csr_comm_insn_o   (csr_comm_insn_o),
    .csr_addr_o        (cu_csr_addr),
    .fe_ready_i        (fe_ready_i),
    .fe_except_raised_o(fe_except_raised_o),
    .fe_pc_sel_mepc_o  (cu_pc_sel_mepc),
    .ex_mis_flush_o    (cu_mis_flush),
    .except_flush_o    (cu_except_flush),
    .issue_resume_o    (issue_resume_o)
  );

  // ------------------
  // PREDICTOR RECOVERY
  // ------------------

  // Retirement and control flow IDs
  // -------------------------------
  // Work slots may retire before the head. Their predictor state becomes safe
  // when the head retires normally. A restart confirms only the retiring branch.
  assign retire         = comm_reg_valid && cu_effect == COMMIT_EFFECT_RETIRE;
  assign head_retire    = retire && comm_reg_data.selected_head;
  assign work_retire    = retire && !comm_reg_data.selected_head;
  assign branch_restart = comm_reg_valid && cu_effect == COMMIT_EFFECT_BRANCH_RESTART;
  assign discard        = comm_reg_valid && cu_effect == COMMIT_EFFECT_DISCARD;
  assign confirm_prefix = head_retire || branch_restart;
  assign clear_work     = confirm_prefix || discard;

  assign retire_valid_o  = retire || branch_restart;
  assign retire_cfi      = retire_valid_o &&
      csr_comm_insn_o inside {COMM_CSR_INSTR_TYPE_BRANCH, COMM_CSR_INSTR_TYPE_JUMP};
  assign branch_resolved = branch_exec_i.valid && !branch_exec_i.fault;

  // Fetch assigns consecutive CFI IDs. Include this cycle's confirmation for
  // RAS writer protection. An exception cuts at the last registered safe ID.
  assign closed_cfi       = safe_cfi_q + cfi_id_t'(retire_cfi) +
                            (head_retire ? cfi_id_t'(work_cfi_count_q) : '0);
  assign safe_frontier_o  = confirm_prefix ? closed_cfi : safe_cfi_q;
  assign except_cfi_cut_o = safe_cfi_q;

  always_ff @(posedge clk_i or negedge rst_ni) begin : cfi_frontier
    if (!rst_ni) begin
      safe_cfi_q       <= '1;  // ID before the first CFI
      work_cfi_count_q <= '0;
    end else begin
      if (confirm_prefix) safe_cfi_q <= closed_cfi;

      if (clear_work) work_cfi_count_q <= '0;
      else if (work_retire && retire_cfi) work_cfi_count_q <= work_cfi_count_q + 1'b1;
    end
  end

  // Conditional branch history
  // --------------------------
  if (Len5Cfg.BP.DIR_PRED != BP_OFF) begin : gen_history
    history_ptr_t resolved_q, confirmed_q, work_count_q;
    history_ptr_t closed_ptr, confirmed_ptr;
    logic resolve_conditional, retire_conditional;

    // Execution writes the actual direction at the next resolved history slot.
    assign resolve_conditional     = branch_resolved && branch_exec_i.conditional;
    assign history_resolve_o.valid = resolve_conditional;
    assign history_resolve_o.ptr   = resolved_q;
    assign history_resolve_o.taken = branch_exec_i.taken;

    // Count conditional branches in the same retirement prefix as the CFI IDs.
    assign retire_conditional = retire_valid_o && csr_comm_insn_o == COMM_CSR_INSTR_TYPE_BRANCH;
    assign closed_ptr         = confirmed_q + history_ptr_t'(retire_conditional) +
                                (head_retire ? work_count_q : '0);
    assign confirmed_ptr      = confirm_prefix ? closed_ptr : confirmed_q;

    always_ff @(posedge clk_i or negedge rst_ni) begin : confirmed_history
      if (!rst_ni) begin
        confirmed_q  <= '0;
        work_count_q <= '0;
      end else begin
        if (confirm_prefix) confirmed_q <= closed_ptr;

        if (clear_work) work_count_q <= '0;
        else if (work_retire && retire_conditional) work_count_q <= work_count_q + 1'b1;
      end
    end

    // Branch redirects keep resolved outcomes. An exception rewinds execution
    // and fetch to the confirmed pointer, including any same-cycle confirmation.
    assign restore_history_ptr_o = cu_except_flush ? confirmed_ptr : resolved_q;

    always_ff @(posedge clk_i or negedge rst_ni) begin : resolved_history
      if (!rst_ni) resolved_q <= '0;
      else if (cu_except_flush) resolved_q <= confirmed_ptr;
      else if (resolve_conditional) resolved_q <= resolved_q + 1'b1;
    end
  end else begin : gen_no_history
    logic unused_history;

    assign unused_history        = ^{branch_exec_i.conditional, branch_exec_i.taken};
    assign history_resolve_o     = '0;
    assign restore_history_ptr_o = '0;
  end

  // Return address stack
  // --------------------
  if (Len5Cfg.BP.RAS_EN) begin : gen_ras
    ras_top_t confirmed_q, confirmed_top, work_q;
    ras_checkpoint_t resolved_q, next_resolved, safe_checkpoint;
    logic retire_action, work_valid_q;

    // Keep the last work-slot RAS action until the head retires or flushes.
    assign retire_action = retire_cfi && comm_reg_data.ras_action;

    always_ff @(posedge clk_i) begin : work_checkpoint
      if (work_retire && retire_action) work_q <= comm_reg_data.ras_top;
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : work_checkpoint_valid
      if (!rst_ni) work_valid_q <= 1'b0;
      else if (clear_work) work_valid_q <= 1'b0;
      else if (work_retire && retire_action) work_valid_q <= 1'b1;
    end

    // A saved work-slot top is younger than the retiring head's own RAS action.
    always_comb begin : select_confirmed_top
      confirmed_top = confirmed_q;

      if (head_retire && work_valid_q) confirmed_top = work_q;
      else if (confirm_prefix && retire_action) confirmed_top = comm_reg_data.ras_top;
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : confirmed_ras
      if (!rst_ni) confirmed_q <= '0;
      else if (confirm_prefix) confirmed_q <= confirmed_top;
    end

    // Exception repair uses the confirmed top. Its writer is already safe.
    assign safe_checkpoint = '{
      sp:        confirmed_top.sp,
      count:     confirmed_top.count,
      top:       confirmed_top.top,
      top_valid: confirmed_top.top_valid,
      committed: 1'b1,
      default:   '0
    };
    assign restore_ras_checkpoint_o = cu_except_flush ? safe_checkpoint : resolved_q;

    // Branch redirects use the last resolved post-action checkpoint. Its writer
    // can become safe on a later retirement edge while the top stays the same.
    always_comb begin : resolved_checkpoint
      next_resolved = resolved_q;

      if (branch_resolved && branch_ras_checkpoint.action) next_resolved = branch_ras_checkpoint;

      next_resolved.committed |= $signed(next_resolved.writer - safe_frontier_o) <= 0;
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : resolved_ras
      if (!rst_ni) resolved_q <= '0;
      else if (cu_except_flush) resolved_q <= safe_checkpoint;
      else resolved_q <= next_resolved;
    end
  end else begin : gen_no_ras
    logic unused_checkpoints;

    assign unused_checkpoints = ^{branch_resolved, branch_ras_checkpoint,
                                  comm_reg_data.ras_action, comm_reg_data.ras_top};
    assign restore_ras_checkpoint_o = '0;
  end

  // ---------------
  // COMMIT DATAPATH
  // ---------------

  // Exception address
  // -----------------
  // NOTE: may be replaced with an or if mtvec.base is aligned to 64 bytes
  assign adder_op  = (csr_mtvec_i.mode == 0) ? 'h0 :
      {{(XLEN - 2 - EXCEPT_TYPE_LEN) {1'b0}}, comm_reg_data.data.result.except_code, 2'b00};
  assign adder_out = {csr_mtvec_i.base, 2'b00} + adder_op;

  // Destination register data
  // -------------------------
  always_comb begin : rd_value_mux
    case (cu_rd_sel)
      COMM_RD_SEL_EXCEPT: rd_value = adder_out;
      COMM_RD_SEL_CSR:    rd_value = csr_data_i;
      default:            rd_value = comm_reg_data.data.result.res_value;
    endcase
  end

  // CSR data
  // --------
  always_comb begin : csr_mux
    unique case (cu_csr_sel)
      COMM_CSR_SEL_INSN: begin
        csr_data = {{XLEN - ILEN{1'b0}}, comm_reg_data.data.instruction};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_PC: begin
        csr_data = comm_reg_data.data.instr_pc;
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_EXCEPT: begin
        csr_data = {{XLEN - EXCEPT_TYPE_LEN{1'b0}}, comm_reg_data.data.result.except_code};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_INT: begin
        csr_data = {1'b1, {XLEN - EXCEPT_TYPE_LEN - 1{1'b0}}, comm_reg_data.data.result.except_code};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_ZERO: begin
        csr_data = 'h0;
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_FP: begin
        csr_data = {{XLEN - FCSR_FFLAGS_LEN{1'b0}}, comm_reg_data.data.flags.fflags};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_FAULT_ADDR: begin
        csr_data = comm_reg_data.data.result.res_value;
        csr_addr = cu_csr_addr;
      end
      default: begin  // select zero
        csr_data = comm_reg_data.data.result.res_value;
        csr_addr = comm_reg_data.data.instruction.i.imm11;
      end
    endcase
  end

  assign csr_op_o       = (cu_csr_override) ? CSR_OP_SYSTEM : comm_reg_csr_op;

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Data to the frontend
  // --------------------
  assign fe_except_pc_o = cu_pc_sel_mepc ? csr_mepc_i : adder_out;

  // Data to the register files and status tables
  // --------------------------------------------
  assign rd_idx_o       = comm_reg_data.data.rd_idx;
  assign rd_rob_idx_o   = comm_reg_data.rob_idx;
  assign rd_value_o     = rd_value;

  // Data to CSRs
  // ------------
  assign csr_addr_o     = csr_addr;
  assign csr_rs1_idx_o  = comm_reg_data.data.instruction.r.rs1;
  assign csr_data_o     = csr_data;
  assign csr_rd_idx_o   = comm_reg_data.data.rd_idx;

  // Store authorization and pipeline flush
  // --------------------------------------
  // Mispredictions use except_code independently of except_raised.
  assign inreg_blocks_store = inreg_cu_valid &&
      (inreg_data_out.data.result.except_raised || inreg_data_out.data.result.except_code == E_MISPREDICTION);
  assign spill_blocks_store = inreg_buff_full &&
      (inreg_buff_data.result.except_raised || inreg_buff_data.result.except_code == E_MISPREDICTION);
  // CU ready stays high for ordinary commits and low throughout recovery/serialization.
  assign sb_mem_clear_o = rob_sb_mem_clear && cu_inreg_ready && !inreg_blocks_store && !spill_blocks_store;
  assign ex_mis_flush_o = cu_mis_flush;
  assign except_flush_o = cu_except_flush;

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
`ifndef VERILATOR
  property p_no_except;
    @(posedge clk_i) disable iff (!rst_ni) ex_mis_flush_o |=> !fe_except_raised_o
  endproperty
  a_no_except :
  assert property (p_no_except)
  else $display("WARNING: Committing exception: %s", comm_reg_data.data.result.except_code.name());

  // ISR address
  property p_except;
    @(posedge clk_i) disable iff (!rst_ni) fe_except_raised_o && !cu_pc_sel_mepc |->
      fe_except_pc_o == ((comm_reg_data.data.result.except_code << 2) + (csr_mtvec_i.base << 2))
  endproperty
  a_except :
  assert property (p_except);

  property p_mret;
    @(posedge clk_i) disable iff (!rst_ni) fe_except_raised_o && cu_pc_sel_mepc |->
      fe_except_pc_o == csr_mepc_i;
  endproperty
  a_mret :
  assert property (p_mret);

  // Detect deadlock (watchdog timer)
  property p_watchdog;
    @(posedge clk_i) disable iff (!rst_ni) u_commit_cu.curr_state == u_commit_cu.IDLE |->
      ##[1:100] u_commit_cu.curr_state != u_commit_cu.IDLE
  endproperty
  a_jb_instr :
  assert property (p_jb_instr);
  a_watchdog :
  assert property (p_watchdog)
  else
    $display(
        "IDLE timeout | pc: %h | instr: %h",
        comm_reg_data.data.instr_pc,
        comm_reg_data.data.instruction.raw
    );
`endif  /* VERILATOR */
`endif  /* SYNTHESIS */
endmodule
