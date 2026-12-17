`include "len5_typedef.svh"
// Copyright 2021 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License.  You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//

module backend #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type fetch_pred_t = `LEN5_FETCH_PRED_T(Len5Cfg),
  localparam type branch_exec_t = `LEN5_BRANCH_EXEC_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type ras_checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg),
  localparam type cfi_id_t = `LEN5_CFI_ID_T(Len5Cfg),
  localparam type bp_meta_t = `LEN5_BP_META_T(Len5Cfg),
  localparam type history_ptr_t = `LEN5_BP_PTR_T(Len5Cfg),
  localparam type history_resolve_t = `LEN5_BP_RESOLVE_T(Len5Cfg)
) (
  // Clock, reset, and flush
  input logic clk_i,
  input logic rst_ni,

  // Frontend
  input logic fetch_valid_i,
  output logic fetch_ready_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_valid_instr_i,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][len5_pkg::ILEN-1:0] fetch_instr_i,
  input fetch_pred_t fetch_pred_i,
  input cfi_id_t fetch_cfi_base_i,
  input bp_meta_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_bp_meta_i,
  input history_ptr_t fetch_history_ptr_i,
  input ras_checkpoint_t fetch_ras_checkpoint_i,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_except_raised_i,
  input len5_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_except_code_i,

  // Predictor training
  output fetch_pkg::compact_training_t target_train_o,
  output logic                         l1_train_valid_o,
  output bp_meta_t                     bp_train_meta_o,
  output history_ptr_t                 bp_train_history_ptr_o,
  output logic                         bp_dir_train_valid_o,
  input  logic                         bp_dir_train_ready_i,

  // Frontend recovery
  output history_ptr_t                                fetch_restore_history_ptr_o,
  output history_resolve_t                            fetch_history_resolve_o,
  output ras_checkpoint_t                             fetch_restore_ras_checkpoint_o,
  output cfi_id_t                                     fetch_safe_frontier_o,
  output logic                                        fetch_cfi_restart_o,
  output cfi_id_t                                     fetch_cfi_cut_o,
  input  logic                                        fetch_pcgen_ready_i,
  output logic                                        fetch_bpu_valid_o,
  output logic                                        fetch_pcgen_valid_o,
  output logic                                        fetch_mis_flush_o,
  output logic                                        fetch_except_flush_o,
  output fetch_pkg::resolution_t                      fetch_res_o,
  output logic                                        fetch_call_confirm_o,
  output logic                                        fetch_ret_confirm_o,
  output logic                   [len5_pkg::ALEN-1:0] fetch_link_addr_o,
  output logic                                        fetch_except_raised_o,
  output logic                   [len5_pkg::XLEN-1:0] fetch_except_pc_o,

  /* Memory system */
  output logic                                              mem_load_flush_o,
  output logic                                              mem_load_valid_o,
  input  logic                                              mem_load_ready_i,
  input  logic                                              mem_load_valid_i,
  output logic                                              mem_load_ready_o,
  output logic                                              mem_load_we_o,
  output logic                   [      len5_pkg::XLEN-1:0] mem_load_addr_o,
  output logic                   [                     7:0] mem_load_be_o,
  output logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] mem_load_tag_o,
  input  logic                   [      len5_pkg::XLEN-1:0] mem_load_rdata_i,
  input  logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] mem_load_tag_i,
  input  logic                                              mem_load_except_raised_i,
  input  len5_pkg::except_code_t                            mem_load_except_code_i,

  output logic                                              mem_store_valid_o,
  input  logic                                              mem_store_ready_i,
  input  logic                                              mem_store_valid_i,
  output logic                                              mem_store_ready_o,
  output logic                                              mem_store_we_o,
  output logic                   [      len5_pkg::XLEN-1:0] mem_store_addr_o,
  output logic                   [                     7:0] mem_store_be_o,
  output logic                   [      len5_pkg::XLEN-1:0] mem_store_wdata_o,
  input  logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] mem_store_tag_i,
  output logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] mem_store_tag_o,
  input  logic                                              mem_store_except_raised_i,
  input  len5_pkg::except_code_t                            mem_store_except_code_i
);

  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;
  import fetch_pkg::resolution_t;
  import csr_pkg::*;
  import memory_pkg::*;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  // Issue logic <--> integer register status register
  // -------------------------------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  il_int_regstat_valid;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  int_regstat_il_rs1_busy;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  int_regstat_il_rs1_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  int_regstat_il_rs2_busy;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  int_regstat_il_rs2_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_int_regstat_rd_idx;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  il_int_regstat_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_int_regstat_rs1_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_int_regstat_rs2_idx;

  // Integer register status register <--> commit logic
  // --------------------------------------------------
  logic                                                  comm_intrs_valid;
  rob_idx_t                                              comm_regstat_rob_idx;

  // Issue logic <--> integer register file
  // --------------------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] intrf_il_rs1_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] intrf_il_rs2_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_intrf_rs1_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_intrf_rs2_idx;

  // Integer register file <--> commit logic
  // ---------------------------------------
  logic                                                  comm_intrf_valid;

  // Issue logic <--> floating-point register status register
  // --------------------------------------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  il_fp_regstat_valid;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  fp_regstat_il_rs1_busy;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  fp_regstat_il_rs1_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  fp_regstat_il_rs2_busy;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  fp_regstat_il_rs2_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  fp_regstat_il_rs3_busy;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  fp_regstat_il_rs3_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fp_regstat_rd_idx;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  il_fp_regstat_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fp_regstat_rs1_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fp_regstat_rs2_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fp_regstat_rs3_idx;

  // Floating-point register status register <--> commit logic
  // ---------------------------------------------------------
  logic                                                  comm_fprs_valid;
  // logic                       fp_regstat_comm_ready;

  // Issue logic <--> floating-point register file
  // ---------------------------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] fprf_il_rs1_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] fprf_il_rs2_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] fprf_il_rs3_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fprf_rs1_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fprf_rs2_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][REG_IDX_LEN-1:0] il_fprf_rs3_idx;

  // Floating-point register file <--> commit logic
  // ----------------------------------------------
  logic                                                  comm_fprf_valid;

  // Issue stage <--> commit stage
  // -----------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_ready;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_valid;
  logic                                                  comm_issue_resume;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_rob_tail_idx;
  rob_entry_t [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_rob_data;
  cfi_id_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_cfi_id;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_rs1_ready;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_rs1_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] comm_issue_rs1_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_rs2_ready;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_rs2_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] comm_issue_rs2_value;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_rs3_ready;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_rs3_rob_idx;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0][       XLEN-1:0] comm_issue_rs3_value;

  // Issue stage <--> execution units
  // --------------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  ex_issue_ready;
  logic                                                  ex_issue_mis;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] il_ex_req, il_ex_valid;
  expipe_pkg::issue_eu_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_assigned_eu;
  expipe_pkg::eu_ctl_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_eu_ctl;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][csr_pkg::FCSR_FRM_LEN-1:0] issue_ex_frm;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_rs1;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_rs2;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_rs3;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_ex_imm_value;
  rob_idx_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_rob_idx;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_ex_curr_pc;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] issue_ex_pred_taken;

  // Issue stage <--> CSRs
  // ---------------------
  csr_priv_t csr_il_priv_mode;
  logic csr_il_fp_enabled;

  // Execution stage <--> CDB
  // ------------------------
  logic [CDB_SOURCE_COUNT-1:0] cdb_ex_ready;
  logic [CDB_SOURCE_COUNT-1:0] ex_cdb_valid;
  cdb_data_t [CDB_SOURCE_COUNT-1:0] ex_cdb_data;

  // Execution stage <--> commit stage
  // ---------------------------------
  rob_idx_t sb_comm_mem_idx;
  logic comm_sb_mem_clear;

  // Execution stage <--> CSRs
  // -------------------------
  logic [FCSR_FRM_LEN-1:0] csr_ex_frm;

  // CDB <--> commit stage
  // ---------------------
  logic comm_cdb_ready;

  // CDB <--> others
  // ---------------
  logic cdb_others_valid;
  cdb_data_t cdb_others_data;

  // Commit logic --> (both) register files
  // --------------------------------------
  logic [REG_IDX_LEN-1:0] comm_rf_rd_idx;
  logic [XLEN-1:0] comm_rf_rd_value;

  // Commit logic <--> CSRs
  // ----------------------
  logic comm_csr_valid;
  logic comm_csr_trap_enter;
  logic comm_csr_mret_commit;
  logic [XLEN-1:0] csr_comm_data;
  csr_mtvec_t csr_comm_mtvec;
  csr_mepc_t csr_comm_mepc;
  comm_csr_instr_t comm_csr_comm_insn;
  //logic                                 comm_csr_comm_jb; // TODO: check
  csr_op_t comm_csr_op;
  logic [CSR_ADDR_LEN-1:0] comm_csr_addr;
  logic [REG_IDX_LEN-1:0] comm_csr_rs1_idx;
  logic [XLEN-1:0] comm_csr_data;
  logic [REG_IDX_LEN-1:0] comm_csr_rd_idx;

  // Commit logic <--> others
  // ------------------------
  logic ex_mis_flush;  // flush on misprediction
  logic except_flush;  // flush on exception

  // -------
  // MODULES
  // -------
  //                                                 / memory
  // front-end > ISSUE STAGE > EXECUTION STAGE > CDB - COMMIT STAGE > REGISTER FILE(S)

  // -----------
  // ISSUE STAGE
  // -----------
  // Issue queue and issue logic (includes the instruction decoder)

  bp_meta_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_bp_meta;
  history_ptr_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_history_ptr;
  ras_checkpoint_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_ras_checkpoint;

  issue_stage #(
    .Len5Cfg(Len5Cfg)
  ) u_issue_stage (
    .clk_i  (clk_i),
    .rst_ni (rst_ni),
    .flush_i(except_flush),

    .fetch_mis_flush_o(fetch_mis_flush_o),

    .fetch_valid_i         (fetch_valid_i),
    .fetch_ready_o         (fetch_ready_o),
    .fetch_valid_instr_i   (fetch_valid_instr_i),
    .fetch_pred_i          (fetch_pred_i),
    .fetch_cfi_base_i      (fetch_cfi_base_i),
    .fetch_bp_meta_i       (fetch_bp_meta_i),
    .fetch_history_ptr_i   (fetch_history_ptr_i),
    .comm_history_ptr_o    (issue_history_ptr),
    .comm_bp_meta_o        (issue_bp_meta),
    .fetch_ras_checkpoint_i(fetch_ras_checkpoint_i),
    .comm_ras_checkpoint_o (issue_ras_checkpoint),
    .comm_cfi_id_o         (issue_cfi_id),
    .fetch_instr_i         (fetch_instr_i),
    .fetch_except_raised_i (fetch_except_raised_i),
    .fetch_except_code_i   (fetch_except_code_i),

    .int_regstat_valid_o      (il_int_regstat_valid),
    .int_regstat_rs1_busy_i   (int_regstat_il_rs1_busy),
    .int_regstat_rs1_rob_idx_i(int_regstat_il_rs1_rob_idx),
    .int_regstat_rs2_busy_i   (int_regstat_il_rs2_busy),
    .int_regstat_rs2_rob_idx_i(int_regstat_il_rs2_rob_idx),
    .int_regstat_rd_idx_o     (il_int_regstat_rd_idx),
    .int_regstat_rob_idx_o    (il_int_regstat_rob_idx),
    .int_regstat_rs1_idx_o    (il_int_regstat_rs1_idx),
    .int_regstat_rs2_idx_o    (il_int_regstat_rs2_idx),

    .intrf_rs1_value_i(intrf_il_rs1_value),
    .intrf_rs2_value_i(intrf_il_rs2_value),
    .intrf_rs1_idx_o  (il_intrf_rs1_idx),
    .intrf_rs2_idx_o  (il_intrf_rs2_idx),

    .fp_regstat_valid_o      (il_fp_regstat_valid),
    .fp_regstat_rs1_busy_i   (fp_regstat_il_rs1_busy),
    .fp_regstat_rs1_rob_idx_i(fp_regstat_il_rs1_rob_idx),
    .fp_regstat_rs2_busy_i   (fp_regstat_il_rs2_busy),
    .fp_regstat_rs2_rob_idx_i(fp_regstat_il_rs2_rob_idx),
    .fp_regstat_rs3_busy_i   (fp_regstat_il_rs3_busy),
    .fp_regstat_rs3_rob_idx_i(fp_regstat_il_rs3_rob_idx),
    .fp_regstat_rd_idx_o     (il_fp_regstat_rd_idx),
    .fp_regstat_rob_idx_o    (il_fp_regstat_rob_idx),
    .fp_regstat_rs1_idx_o    (il_fp_regstat_rs1_idx),
    .fp_regstat_rs2_idx_o    (il_fp_regstat_rs2_idx),
    .fp_regstat_rs3_idx_o    (il_fp_regstat_rs3_idx),

    .fprf_rs1_value_i(fprf_il_rs1_value),
    .fprf_rs2_value_i(fprf_il_rs2_value),
    .fprf_rs3_value_i(fprf_il_rs3_value),
    .fprf_rs1_idx_o  (il_fprf_rs1_idx),
    .fprf_rs2_idx_o  (il_fprf_rs2_idx),
    .fprf_rs3_idx_o  (il_fprf_rs3_idx),

    .ex_ready_i      (ex_issue_ready),
    .ex_mis_i        (ex_issue_mis),
    .ex_req_o        (il_ex_req),
    .ex_valid_o      (il_ex_valid),
    .ex_assigned_eu_o(issue_ex_assigned_eu),
    .ex_eu_ctl_o     (issue_ex_eu_ctl),
    .ex_frm_o        (issue_ex_frm),
    .ex_rs1_o        (issue_ex_rs1),
    .ex_rs2_o        (issue_ex_rs2),
    .ex_rs3_o        (issue_ex_rs3),
    .ex_imm_value_o  (issue_ex_imm_value),
    .ex_rob_idx_o    (issue_ex_rob_idx),
    .ex_curr_pc_o    (issue_ex_curr_pc),
    .ex_pred_taken_o (issue_ex_pred_taken),

    .comm_ready_i      (comm_issue_ready),
    .comm_valid_o      (issue_comm_valid),
    .comm_resume_i     (comm_issue_resume),
    .comm_tail_idx_i   (comm_issue_rob_tail_idx),
    .comm_data_o       (issue_comm_rob_data),
    .comm_rs1_rob_idx_o(issue_comm_rs1_rob_idx),
    .comm_rs1_ready_i  (comm_issue_rs1_ready),
    .comm_rs1_value_i  (comm_issue_rs1_value),
    .comm_rs2_rob_idx_o(issue_comm_rs2_rob_idx),
    .comm_rs2_ready_i  (comm_issue_rs2_ready),
    .comm_rs2_value_i  (comm_issue_rs2_value),
    .comm_rs3_rob_idx_o(issue_comm_rs3_rob_idx),
    .comm_rs3_ready_i  (comm_issue_rs3_ready),
    .comm_rs3_value_i  (comm_issue_rs3_value),

    .csr_priv_mode_i (csr_il_priv_mode),
    .csr_fp_enabled_i(csr_il_fp_enabled)
  );

  // --------------------------------------------
  // REGISTER STATUS REGISTERS AND REGISTER FILES
  // --------------------------------------------

  // Integer register status register
  // --------------------------------
  int_regstat #(
    .Len5Cfg(Len5Cfg)
  ) u_int_regstat (
    .clk_i              (clk_i),
    .rst_ni             (rst_ni),
    .flush_i            (ex_mis_flush),
    .issue_valid_i      (il_int_regstat_valid),
    .issue_rd_idx_i     (il_int_regstat_rd_idx),
    .issue_rob_idx_i    (il_int_regstat_rob_idx),
    .issue_rs1_idx_i    (il_int_regstat_rs1_idx),
    .issue_rs2_idx_i    (il_int_regstat_rs2_idx),
    .issue_rs1_busy_o   (int_regstat_il_rs1_busy),
    .issue_rs1_rob_idx_o(int_regstat_il_rs1_rob_idx),
    .issue_rs2_busy_o   (int_regstat_il_rs2_busy),
    .issue_rs2_rob_idx_o(int_regstat_il_rs2_rob_idx),
    .comm_valid_i       (comm_intrs_valid),
    .comm_rd_idx_i      (comm_rf_rd_idx),
    .comm_rob_idx_i     (comm_regstat_rob_idx)
  );

  // Integer register file
  // ---------------------
  int_rf #(
    .Len5Cfg(Len5Cfg)
  ) u_int_rf (
    .clk_i            (clk_i),
    .rst_ni           (rst_ni),
    .comm_valid_i     (comm_intrf_valid),
    .comm_rd_idx_i    (comm_rf_rd_idx),
    .comm_rd_value_i  (comm_rf_rd_value),
    .issue_rs1_idx_i  (il_intrf_rs1_idx),
    .issue_rs2_idx_i  (il_intrf_rs2_idx),
    .issue_rs1_value_o(intrf_il_rs1_value),
    .issue_rs2_value_o(intrf_il_rs2_value)
  );

  generate
    if (Len5Cfg.LEN5_D_EN | Len5Cfg.LEN5_F_EN) begin : gen_fp_rf
      logic [Len5Cfg.ISSUE_WIDTH-1:0][Len5Cfg.FLEN-1:0] fp_rs1_value, fp_rs2_value, fp_rs3_value;

      // Floating-point register status register
      // ---------------------------------------
      fp_regstat #(
        .Len5Cfg(Len5Cfg)
      ) u_fp_regstat (
        .clk_i              (clk_i),
        .rst_ni             (rst_ni),
        .flush_i            (ex_mis_flush),
        .issue_valid_i      (il_fp_regstat_valid),
        .issue_rd_idx_i     (il_fp_regstat_rd_idx),
        .issue_rob_idx_i    (il_fp_regstat_rob_idx),
        .issue_rs1_idx_i    (il_fp_regstat_rs1_idx),
        .issue_rs2_idx_i    (il_fp_regstat_rs2_idx),
        .issue_rs3_idx_i    (il_fp_regstat_rs3_idx),
        .issue_rs1_busy_o   (fp_regstat_il_rs1_busy),
        .issue_rs1_rob_idx_o(fp_regstat_il_rs1_rob_idx),
        .issue_rs2_busy_o   (fp_regstat_il_rs2_busy),
        .issue_rs2_rob_idx_o(fp_regstat_il_rs2_rob_idx),
        .issue_rs3_busy_o   (fp_regstat_il_rs3_busy),
        .issue_rs3_rob_idx_o(fp_regstat_il_rs3_rob_idx),
        .comm_valid_i       (comm_fprs_valid),
        .comm_rd_idx_i      (comm_rf_rd_idx),
        .comm_rob_idx_i     (comm_regstat_rob_idx)
      );

      // Floating-point register file
      // ----------------------------
      fp_rf #(
        .Len5Cfg(Len5Cfg)
      ) u_fp_rf (
        .clk_i            (clk_i),
        .rst_ni           (rst_ni),
        .comm_valid_i     (comm_fprf_valid),
        .comm_rd_idx_i    (comm_rf_rd_idx),
        .comm_rd_value_i  (comm_rf_rd_value[Len5Cfg.FLEN-1:0]),
        .issue_rs1_idx_i  (il_fprf_rs1_idx),
        .issue_rs2_idx_i  (il_fprf_rs2_idx),
        .issue_rs3_idx_i  (il_fprf_rs3_idx),
        .issue_rs1_value_o(fp_rs1_value),
        .issue_rs2_value_o(fp_rs2_value),
        .issue_rs3_value_o(fp_rs3_value)
      );

      for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_fp_read_values
        assign fprf_il_rs1_value[i] = XLEN'(fp_rs1_value[i]);
        assign fprf_il_rs2_value[i] = XLEN'(fp_rs2_value[i]);
        assign fprf_il_rs3_value[i] = XLEN'(fp_rs3_value[i]);
      end
    end else begin : gen_no_fp_rf
      assign fp_regstat_il_rs1_busy    = '0;
      assign fp_regstat_il_rs1_rob_idx = '0;
      assign fp_regstat_il_rs2_busy    = '0;
      assign fp_regstat_il_rs2_rob_idx = '0;
      assign fp_regstat_il_rs3_busy    = '0;
      assign fp_regstat_il_rs3_rob_idx = '0;
      assign fprf_il_rs1_value         = '0;
      assign fprf_il_rs2_value         = '0;
      assign fprf_il_rs3_value         = '0;
    end
  endgenerate

  // ---------------
  // EXECUTION STAGE
  // ---------------

  // Execution units
  // ---------------
  typedef `LEN5_BRANCH_WRITEBACK_T(rob_idx_t) branch_writeback_t;

  branch_exec_t      branch_exec;
  branch_writeback_t branch_writeback;
  cfi_id_t           branch_restart_cfi;
  logic              retire_valid;

  localparam int unsigned BuWidth = Len5Cfg.BU_ISSUE_WIDTH;
  localparam int unsigned PcKeyBits = bp_pc_key_bits(Len5Cfg.BP, Len5Cfg.LEN5_MULTIPLE_ISSUES);

  logic                 [BuWidth-1:0]                btq_valid;
  rob_idx_t             [BuWidth-1:0]                btq_rob;
  logic                 [BuWidth-1:0][PcKeyBits-1:0] btq_key;
  fetch_pkg::cfi_kind_t [BuWidth-1:0]                btq_kind;
  bp_meta_t             [BuWidth-1:0]                btq_meta;
  history_ptr_t         [BuWidth-1:0]                btq_history_ptr;

  exec_stage #(
    .Len5Cfg(Len5Cfg)
  ) u_exec_stage (
    .clk_i         (clk_i),
    .rst_ni        (rst_ni),
    .mis_flush_i   (ex_mis_flush),
    .except_flush_i(except_flush),

    .fe_pcgen_ready_i  (fetch_pcgen_ready_i),
    .fe_bpu_valid_o    (fetch_bpu_valid_o),
    .fe_pcgen_valid_o  (fetch_pcgen_valid_o),
    .fe_restart_cfi_o  (branch_restart_cfi),
    .branch_exec_o     (branch_exec),
    .branch_writeback_o(branch_writeback),
    .fe_res_o          (fetch_res_o),
    .fe_call_confirm_o (fetch_call_confirm_o),
    .fe_ret_confirm_o  (fetch_ret_confirm_o),
    .fe_link_addr_o    (fetch_link_addr_o),

    .issue_req_i        (il_ex_req),
    .issue_valid_i      (il_ex_valid),
    .issue_ready_o      (ex_issue_ready),
    .issue_assigned_eu_i(issue_ex_assigned_eu),
    .issue_eu_ctl_i     (issue_ex_eu_ctl),
    .issue_frm_i        (issue_ex_frm),
    .issue_rs1_i        (issue_ex_rs1),
    .issue_rs2_i        (issue_ex_rs2),
    .issue_rs3_i        (issue_ex_rs3),
    .issue_imm_value_i  (issue_ex_imm_value),
    .issue_rob_idx_i    (issue_ex_rob_idx),
    .issue_cfi_id_i     (issue_cfi_id),
    .issue_curr_pc_i    (issue_ex_curr_pc),
    .issue_pred_taken_i (issue_ex_pred_taken),
    .issue_mis_o        (ex_issue_mis),

    .issue_bp_meta_i    (issue_bp_meta),
    .issue_history_ptr_i(issue_history_ptr),
    .btq_valid_o        (btq_valid),
    .btq_rob_o          (btq_rob),
    .btq_key_o          (btq_key),
    .btq_kind_o         (btq_kind),
    .btq_meta_o         (btq_meta),
    .btq_history_ptr_o  (btq_history_ptr),

    .cdb_ready_i(cdb_ex_ready),
    .cdb_valid_i(cdb_others_valid),
    .cdb_valid_o(ex_cdb_valid),
    .cdb_data_i (cdb_others_data),
    .cdb_data_o (ex_cdb_data),

    .comm_sb_mem_idx_o  (sb_comm_mem_idx),
    .comm_sb_mem_clear_i(comm_sb_mem_clear),
    .csr_frm_i          (csr_ex_frm),

    .mem_load_valid_o        (mem_load_valid_o),
    .mem_load_ready_i        (mem_load_ready_i),
    .mem_load_valid_i        (mem_load_valid_i),
    .mem_load_ready_o        (mem_load_ready_o),
    .mem_load_we_o           (mem_load_we_o),
    .mem_load_addr_o         (mem_load_addr_o),
    .mem_load_be_o           (mem_load_be_o),
    .mem_load_tag_o          (mem_load_tag_o),
    .mem_load_rdata_i        (mem_load_rdata_i),
    .mem_load_tag_i          (mem_load_tag_i),
    .mem_load_except_raised_i(mem_load_except_raised_i),
    .mem_load_except_code_i  (mem_load_except_code_i),

    .mem_store_valid_o        (mem_store_valid_o),
    .mem_store_ready_i        (mem_store_ready_i),
    .mem_store_valid_i        (mem_store_valid_i),
    .mem_store_ready_o        (mem_store_ready_o),
    .mem_store_we_o           (mem_store_we_o),
    .mem_store_addr_o         (mem_store_addr_o),
    .mem_store_be_o           (mem_store_be_o),
    .mem_store_wdata_o        (mem_store_wdata_o),
    .mem_store_tag_o          (mem_store_tag_o),
    .mem_store_tag_i          (mem_store_tag_i),
    .mem_store_except_raised_i(mem_store_except_raised_i),
    .mem_store_except_code_i  (mem_store_except_code_i)
  );

  // Common data bus (CDB)
  // ---------------------
  cdb #(
    .Len5Cfg(Len5Cfg)
  ) u_cdb (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .flush_i         (ex_mis_flush),
    .max_prio_valid_i(ex_cdb_valid[CDB_STORE_BUFFER]),
    .max_prio_ready_o(cdb_ex_ready[CDB_STORE_BUFFER]),
    .max_prio_data_i (ex_cdb_data[CDB_STORE_BUFFER]),
    .rs_valid_i      (ex_cdb_valid[CDB_SOURCE_COUNT-1:CDB_LOAD_BUFFER]),
    .rs_ready_o      (cdb_ex_ready[CDB_SOURCE_COUNT-1:CDB_LOAD_BUFFER]),
    .rs_data_i       (ex_cdb_data[CDB_SOURCE_COUNT-1:CDB_LOAD_BUFFER]),
    .rob_ready_i     (comm_cdb_ready),
    .valid_o         (cdb_others_valid),
    .data_o          (cdb_others_data)
  );

  // ----------------------------
  // BRANCH RECOVERY AND TRAINING
  // ----------------------------

  // Frontend recovery
  // -----------------
  cfi_id_t except_cfi_cut;

  assign fetch_cfi_restart_o = except_flush || fetch_pcgen_valid_o;
  assign fetch_cfi_cut_o     = except_flush ? except_cfi_cut : branch_restart_cfi;

`ifndef SYNTHESIS
  // A squashed branch must never resolve for a reused ROB slot, even at the same PC.
  cfi_id_t issued_cfi_id[Len5Cfg.ROB_DEPTH];

  always_ff @(posedge clk_i) begin : branch_owner
    for (int lane = 0; lane < Len5Cfg.ISSUE_WIDTH; lane++) begin
      if (issue_comm_valid[lane] && comm_issue_ready[lane])
        issued_cfi_id[comm_issue_rob_tail_idx[lane]] <= issue_cfi_id[lane];
    end
  end

  assert property (@(posedge clk_i) disable iff (!rst_ni)
      branch_exec.valid |-> !ex_mis_flush && u_commit_stage.u_rob.data_valid[branch_exec.rob_idx] &&
      !u_commit_stage.u_rob.data[branch_exec.rob_idx].res_ready &&
      u_commit_stage.u_rob.data[branch_exec.rob_idx].instr_pc == u_exec_stage.u_branch_unit.rs_bu_curr_pc &&
      issued_cfi_id[branch_exec.rob_idx] == u_exec_stage.u_branch_unit.rs_bu_cfi_id);
`endif

  // Branch training queue
  // ---------------------
  if (Len5Cfg.BP.L0_EN || Len5Cfg.BP.L1_EN) begin : gen_btq
    localparam int unsigned Depth = Len5Cfg.BP.BTQ_DEPTH;
    localparam logic [1:0] TargetClients = {Len5Cfg.BP.L1_EN, Len5Cfg.BP.L0_EN};
    localparam bit HasDirection = Len5Cfg.BP.DIR_PRED != len5_config_pkg::BP_OFF;
    localparam bp_meta_t MetaLayout = '0;
    localparam int unsigned MetaBits = Len5Cfg.BP.DIR_PRED == len5_config_pkg::BP_TAGE ? $bits(bp_meta_t) :
        $bits({MetaLayout.l1_valid, MetaLayout.l1_way, MetaLayout.l1_counter, MetaLayout.dir_valid, MetaLayout.dir_counter});

    logic [2:0] train_valid, train_ready;

    assign train_ready          = {bp_dir_train_ready_i, TargetClients[1:0]};
    assign bp_dir_train_valid_o = train_valid[2];

    // Commit carries the ROB tag through the spill cell. Writeback makes the
    // BTQ record ready before the ROB can select it for retirement.
    branch_training_queue #(
      .Depth        (Depth),
      .IssueWidth   (BuWidth),
      .AllocWidth   (Len5Cfg.BP.BTQ_ALLOC_WIDTH),
      .FetchWidth   (Len5Cfg.LEN5_MULTIPLE_ISSUES),
      .PcKeyBits    (PcKeyBits),
      .MetaBits     (MetaBits),
      .HasExtended  (Len5Cfg.BP.L1_EN && Len5Cfg.BP.EBTB_ENTRIES != 0),
      .HasDirection (HasDirection),
      .TargetClients(TargetClients),
      .ROB_T        (rob_idx_t),
      .META_T       (bp_meta_t),
      .PTR_T        (history_ptr_t)
    ) u_btq (
      .clk_i              (clk_i),
      .rst_ni             (rst_ni),
      .issue_valid_i      (btq_valid),
      .issue_rob_i        (btq_rob),
      .issue_key_i        (btq_key),
      .issue_kind_i       (btq_kind),
      .issue_meta_i       (btq_meta),
      .issue_history_ptr_i(btq_history_ptr),
      .branch_writeback_i (branch_writeback),
      .observe_valid_i    (retire_valid),
      .observe_rob_i      (comm_regstat_rob_idx),
      .flush_i            (ex_mis_flush),
      .train_valid_o      (train_valid),
      .train_ready_i      (train_ready),
      .train_done_i       (train_valid & train_ready),
      .train_o            (target_train_o),
      .train_meta_o       (bp_train_meta_o),
      .train_history_ptr_o(bp_train_history_ptr_o)
    );

    assign l1_train_valid_o = train_valid[1];

`ifndef SYNTHESIS
    // The ROB can reuse an index before its previous occupant leaves the commit spill.
    // Check the originating CFI independently of the queue's state and ROB comparisons.
    cfi_id_t cfi_id_q[Depth];
    cfi_id_t retired_cfi_id;

    assert property (@(posedge clk_i) disable iff (!rst_ni)
        branch_writeback.valid |-> cdb_others_valid && comm_cdb_ready &&
        cdb_others_data.rob_idx == branch_writeback.rob_idx);

    assign retired_cfi_id = u_commit_stage.safe_cfi_q + 1'b1 +
        (u_commit_stage.work_retire ? cfi_id_t'(u_commit_stage.work_cfi_count_q) : '0);

    // Check the packed channels against accepted instructions in original issue order.
    always @(posedge clk_i) begin : check_btq_issue
      int unsigned channel;

      channel = 0;

      if (rst_ni) begin
        for (int i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin
          if (il_ex_valid[i] && ex_issue_ready[i] && issue_ex_assigned_eu[i] == EU_BRANCH_UNIT) begin
            fetch_pkg::cfi_kind_t expected_kind;

            casez (issue_comm_rob_data[i].instruction)
              instr_pkg::BEQ, instr_pkg::BNE, instr_pkg::BLT, instr_pkg::BGE,
              instr_pkg::BLTU, instr_pkg::BGEU: expected_kind = fetch_pkg::CF_BRANCH;
              instr_pkg::JAL:  expected_kind = fetch_pkg::CF_JAL;
              instr_pkg::JALR: expected_kind = fetch_pkg::CF_JALR;
              default:         expected_kind = fetch_pkg::CF_NONE;
            endcase

            assert (channel < BuWidth && btq_valid[channel]);
            assert (btq_rob[channel] == comm_issue_rob_tail_idx[i] &&
                    btq_key[channel] == issue_comm_rob_data[i].instr_pc[ILEN_BIT_SUFF+:PcKeyBits] &&
                    btq_kind[channel] == expected_kind &&
                    btq_meta[channel] == issue_bp_meta[i] && btq_history_ptr[channel] == issue_history_ptr[i]);

            channel++;
          end
        end

        assert ($countones(btq_valid) == channel);
      end
    end

    always_ff @(posedge clk_i) begin : btq_owner
      for (int lane = 0; lane < BuWidth; lane++) begin
        if (u_btq.allocated[lane])
          cfi_id_q[u_btq.allocation_idx[lane]] <= u_exec_stage.rs_cfi_id[EU_BRANCH_UNIT][lane];
      end
    end

    for (genvar slot = 0; slot < Depth; slot++) begin : gen_btq_owner_check
      assert property (@(posedge clk_i) disable iff (!rst_ni)
          u_btq.resolve_match[slot] |->
          cfi_id_q[slot] == u_exec_stage.u_branch_unit.u_branch_rs.writeback_cfi_id);
      assert property (@(posedge clk_i) disable iff (!rst_ni)
          u_btq.observe_match[slot] |-> u_commit_stage.retire_cfi && cfi_id_q[slot] == retired_cfi_id);
    end
`endif
  end else begin : gen_no_btq
    logic unused_direction_training;

    assign unused_direction_training = ^{
      btq_valid, btq_rob, btq_key, btq_kind, btq_meta, btq_history_ptr,
      bp_dir_train_ready_i, retire_valid, branch_writeback
    };
    assign bp_train_meta_o           = '0;
    assign bp_train_history_ptr_o    = '0;
    assign bp_dir_train_valid_o      = 1'b0;
    assign target_train_o            = '0;
    assign l1_train_valid_o          = 1'b0;
  end

  // ------------
  // COMMIT STAGE
  // ------------
  commit_stage #(
    .Len5Cfg(Len5Cfg)
  ) u_commit_stage (
    .clk_i (clk_i),
    .rst_ni(rst_ni),

    .ex_mis_flush_o         (ex_mis_flush),
    .branch_exec_i          (branch_exec),
    .issue_ras_checkpoint_i (issue_ras_checkpoint),
    .retire_valid_o         (retire_valid),
    .safe_frontier_o        (fetch_safe_frontier_o),
    .except_cfi_cut_o       (except_cfi_cut),
    .history_resolve_o      (fetch_history_resolve_o),
    .restore_history_ptr_o  (fetch_restore_history_ptr_o),
    .restore_ras_checkpoint_o(fetch_restore_ras_checkpoint_o),
    .except_flush_o         (except_flush),

    .fe_ready_i        (fetch_pcgen_ready_i),
    .fe_except_raised_o(fetch_except_raised_o),
    .fe_except_pc_o    (fetch_except_pc_o),

    .issue_valid_i      (issue_comm_valid),
    .issue_ready_o      (comm_issue_ready),
    .issue_data_i       (issue_comm_rob_data),
    .issue_tail_idx_o   (comm_issue_rob_tail_idx),
    .issue_rs1_rob_idx_i(issue_comm_rs1_rob_idx),
    .issue_rs1_ready_o  (comm_issue_rs1_ready),
    .issue_rs1_value_o  (comm_issue_rs1_value),
    .issue_rs2_rob_idx_i(issue_comm_rs2_rob_idx),
    .issue_rs2_ready_o  (comm_issue_rs2_ready),
    .issue_rs2_value_o  (comm_issue_rs2_value),
    .issue_rs3_rob_idx_i(issue_comm_rs3_rob_idx),
    .issue_rs3_ready_o  (comm_issue_rs3_ready),
    .issue_rs3_value_o  (comm_issue_rs3_value),
    .issue_resume_o     (comm_issue_resume),

    .cdb_valid_i(cdb_others_valid),
    .cdb_data_i (cdb_others_data),
    .cdb_ready_o(comm_cdb_ready),

    .sb_mem_idx_i  (sb_comm_mem_idx),
    .sb_mem_clear_o(comm_sb_mem_clear),

    .int_rs_valid_o(comm_intrs_valid),
    .int_rf_valid_o(comm_intrf_valid),

    .fp_rs_valid_o(comm_fprs_valid),
    .fp_rf_valid_o(comm_fprf_valid),

    .rd_idx_o    (comm_rf_rd_idx),
    .rd_rob_idx_o(comm_regstat_rob_idx),
    .rd_value_o  (comm_rf_rd_value),

    .csr_valid_o      (comm_csr_valid),
    .csr_trap_enter_o (comm_csr_trap_enter),
    .csr_mret_commit_o(comm_csr_mret_commit),
    .csr_data_i       (csr_comm_data),
    .csr_mtvec_i      (csr_comm_mtvec),
    .csr_mepc_i       (csr_comm_mepc),
    .csr_comm_insn_o  (comm_csr_comm_insn),
    .csr_op_o         (comm_csr_op),
    .csr_addr_o       (comm_csr_addr),
    .csr_rs1_idx_o    (comm_csr_rs1_idx),
    .csr_data_o       (comm_csr_data),
    .csr_rd_idx_o     (comm_csr_rd_idx)
  );

  // ----------------------------
  // CONTROL AND STATUS REGISTERS
  // ----------------------------
  csrs #(
    .Len5Cfg(Len5Cfg)
  ) u_csrs (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .valid_i      (comm_csr_valid),
    .trap_enter_i (comm_csr_trap_enter),
    .mret_commit_i(comm_csr_mret_commit),
    .comm_insn_i  (comm_csr_comm_insn),
    .comm_op_i    (comm_csr_op),
    .addr_i       (comm_csr_addr),
    .rs1_idx_i    (comm_csr_rs1_idx),
    .data_i       (comm_csr_data),
    .rd_idx_i     (comm_csr_rd_idx),
    .data_o       (csr_comm_data),
    .mtvec_o      (csr_comm_mtvec),
    .mepc_o       (csr_comm_mepc),
    .csr_exc_o    (),                      // TODO: handle illegal CSR access exceptions
    .fpu_frm_o    (csr_ex_frm),
    .fp_enabled_o (csr_il_fp_enabled),
    .priv_mode_o  (csr_il_priv_mode)
  );

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Fetch and memory flush
  // ----------------------
  assign fetch_except_flush_o = except_flush;
  assign mem_load_flush_o     = ex_mis_flush;

endmodule
