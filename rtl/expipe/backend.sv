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
  localparam int unsigned Channels = Len5Cfg.NUM_CDB,
  localparam int unsigned Sources = expipe_pkg::CDB_SOURCE_COUNT * Len5Cfg.CDB_PORTS,
  localparam int unsigned BranchChannel = len5_config_pkg::cdb_channel(Len5Cfg, expipe_pkg::CDB_BRANCH_UNIT, 0),
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam type phys_idx_t = logic [$clog2(Len5Cfg.PHYS_REGS)-1:0],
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

  // Block ownership and retirement
  // ------------------------------
  typedef `LEN5_BB_IDX_T(Len5Cfg) slot_t;
  typedef `LEN5_BB_COUNT_T(Len5Cfg) count_t;
  typedef `LEN5_BB_EVENT_T(Len5Cfg) bb_event_t;

  bb_event_t bb;
  slot_t [Width-1:0] issue_block;
  logic [Width-1:0] first, reuse_name;
  logic [Len5Cfg.PHYS_REGS-1:0] bb_confirm, bb_release;
  logic block_mode, replay, serial, stores_busy, csr_read;
  logic bb_redirect, bb_publish, bb_merge;
  slot_t bb_head, bb_survivor, bb_absorbed;
  logic [Len5Cfg.BB_DEPTH-1:0] bb_kill;
  count_t bb_retired, bb_originals;
  count_t [3:0] bb_classes;
  flags_t bb_flags;
  retirement_pending_t pending_instr;
  logic [CSR_ADDR_LEN-1:0] read_addr;
  cfi_id_t bb_restart_cfi;
  logic issue_flush, bu_pcgen_valid;
  resolution_t bu_res;

  assign block_mode  = bb.active;
  assign bb_redirect = bb.redirect;
  assign bb_publish  = bb.publish;
  assign bb_head     = bb.head;
  assign bb_kill     = bb.kill;
  assign bb_merge    = bb.combine;
  assign bb_absorbed = bb.absorbed;
  assign bb_survivor = bb.survivor;

  // Register renaming and operand lookup
  // ------------------------------------
  logic       [Width-1:0]                 rob_ready, rename_ready, issue_write, alloc_valid;
  arch_idx_t  [Width-1:0]                 alloc_arch;
  phys_idx_t  [Width-1:0]                 alloc_phys, free_phys;
  arch_idx_t  [Width-1:0][2:0]            src_arch;
  phys_idx_t  [Width-1:0][2:0]            src_phys;
  logic       [Width-1:0][2:0]            src_mapped, src_pending;
  rob_idx_t   [Width-1:0][2:0]            src_rob_idx;
  logic       [Width-1:0][2:0][XLEN-1:0] src_data;
  op_data_t   [Width-1:0][2:0]            src;

  // Physical writeback and retirement
  // ---------------------------------
  logic      [Channels-1:0]           wb_valid, wb_enable;
  rob_idx_t  [Channels-1:0]           wb_rob_idx;
  phys_idx_t [Channels-1:0]           wb_phys;
  logic      [Channels-1:0][XLEN-1:0] wb_value;

  logic            retire_write, release_valid, retire_fp;
  rob_idx_t        comm_regstat_rob_idx;
  phys_idx_t       retire_phys, release_phys;
  logic [XLEN-1:0] issue_operand;
  logic [REG_IDX_LEN-1:0] comm_rf_rd_idx;

  // Issue stage <--> commit stage
  // -----------------------------
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_ready;
  logic       [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_valid;
  logic                                                  comm_issue_resume;
  rob_idx_t   [Len5Cfg.ISSUE_WIDTH-1:0]                  comm_issue_rob_tail_idx;
  rob_entry_t [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_rob_data;
  instr_t     [Len5Cfg.ISSUE_WIDTH-1:0]                  issue_comm_instr;
  cfi_id_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_cfi_id;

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
  logic [Sources-1:0] cdb_ex_ready;
  logic [Sources-1:0] ex_cdb_valid;
  cdb_data_t [Sources-1:0] ex_cdb_data;

  // Execution stage <--> commit stage
  // ---------------------------------
  rob_idx_t sb_comm_mem_idx;
  logic comm_sb_mem_clear;

  // Execution stage <--> CSRs
  // -------------------------
  logic [FCSR_FRM_LEN-1:0] csr_ex_frm;

  // CDB <--> commit stage
  // ---------------------
  logic [Channels-1:0] comm_cdb_ready;

  // CDB <--> others
  // ---------------
  logic      [Channels-1:0]           cdb_others_valid, operand_valid;
  cdb_data_t [Channels-1:0]           cdb_others_data;
  rob_idx_t  [Channels-1:0]           live_tag;
  logic      [Channels-1:0][XLEN-1:0] live_value;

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
    .flush_i(except_flush || bb_redirect),

    .serial_o   (serial),
    .csr_read_o (csr_read),
    .read_addr_o(read_addr),
    .read_data_i(csr_comm_data),
    .pending_i  (pending_instr),
    .csr_busy_i (comm_csr_valid),

    .fetch_mis_flush_o(issue_flush),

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

    .src_arch_o    (src_arch),
    .src_i         (src),
    .issue_write_o (issue_write),
    .comm_operand_o(issue_operand),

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
    .comm_instr_o      (issue_comm_instr),

    .csr_priv_mode_i (csr_il_priv_mode),
    .csr_fp_enabled_i(csr_il_fp_enabled)
  );

  // -----------------
  // REGISTER RENAMING
  // -----------------
  assign comm_issue_ready = rob_ready & rename_ready;

  for (genvar i = 0; i < Width; i++) begin : gen_destinations
    assign alloc_arch[i] = {issue_comm_rob_data[i].rd_fp, issue_comm_rob_data[i].rd_idx};
  end

  rename_map #(
    .Len5Cfg(Len5Cfg)
  ) u_rename_map (
    .clk_i          (clk_i),
    .rst_ni         (rst_ni),
    .flush_i        (ex_mis_flush),

    .src_arch_i     (src_arch),
    .src_mapped_o   (src_mapped),
    .src_phys_o     (src_phys),
    .alloc_valid_i  (alloc_valid),
    .alloc_arch_i   (alloc_arch),
    .alloc_phys_i   (free_phys),
    .bb_i           (bb),
    .issue_block_i  (issue_block),
    .first_i        (first),
    .accept_i       (issue_comm_valid),
    .write_i        (issue_write),
    .reuse_o        (reuse_name),
    .assigned_phys_o(alloc_phys),
    .confirm_o      (bb_confirm),
    .release_o      (bb_release),

    .retire_valid_i (retire_write),
    .retire_arch_i  ({retire_fp, comm_rf_rd_idx}),
    .retire_phys_i  (retire_phys),
    .release_valid_o(release_valid),
    .release_phys_o (release_phys)
  );

  physical_reg_status #(
    .Len5Cfg(Len5Cfg)
  ) u_physical_reg_status (
    .clk_i          (clk_i),
    .rst_ni         (rst_ni),
    .flush_i        (ex_mis_flush),

    .issue_write_i  (issue_write),
    .issue_accept_i (issue_comm_valid),
    .issue_rob_idx_i(comm_issue_rob_tail_idx),
    .issue_ready_o  (rename_ready),
    .alloc_valid_o  (alloc_valid),
    .alloc_phys_o   (free_phys),
    .bb_i           (bb),
    .issue_block_i  (issue_block),
    .reuse_i        (reuse_name),
    .assigned_phys_i(alloc_phys),
    .confirm_i      (bb_confirm),
    .release_i      (bb_release),

    .src_phys_i     (src_phys),
    .src_pending_o  (src_pending),
    .src_rob_idx_o  (src_rob_idx),

    .wb_valid_i     (wb_valid),
    .wb_phys_i      (wb_phys),
    .wb_rob_idx_i   (wb_rob_idx),
    .wb_enable_o    (wb_enable),

    .retire_valid_i (retire_write),
    .retire_phys_i  (retire_phys),
    .release_valid_i(release_valid),
    .release_phys_i (release_phys)
  );

  // Channel k drives PRF port k. Zero-extend all unused write ports.
  physical_reg_file #(
    .Len5Cfg(Len5Cfg)
  ) u_physical_reg_file (
    .clk_i        (clk_i),
    .write_valid_i(Width'(wb_enable)),
    .write_phys_i ((Width*$bits(phys_idx_t))'(wb_phys)),
    .write_data_i ((Width*XLEN)'(wb_value)),
    .src_phys_i   (src_phys),
    .src_data_o   (src_data)
  );

  // A fault carries the address for precise replay. Commit captures it,
  // but neither an issuing operand nor a waiting station can use it as data.
  // Superseded writers still wake consumers of their original tags.
  for (genvar k = 0; k < Channels; k++) begin : gen_broadcast
    assign operand_valid[k] = cdb_others_valid[k] && comm_cdb_ready[k] && !cdb_others_data[k].except_raised && !ex_mis_flush;
    assign live_tag[k]      = cdb_others_data[k].rob_idx;
    assign live_value[k]    = cdb_others_data[k].res_value;
  end

  operand_forwarding #(
    .Len5Cfg(Len5Cfg)
  ) u_operand_forwarding (
    .mapped_i     (src_mapped),
    .pending_i    (src_pending),
    .rob_idx_i    (src_rob_idx),
    .data_i       (src_data),
    .cdb_valid_i  (operand_valid),
    .cdb_rob_idx_i(live_tag),
    .cdb_value_i  (live_value),
    .wb_valid_i   (wb_valid),
    .wb_rob_idx_i (wb_rob_idx),
    .wb_value_i   (wb_value),
    .src_o        (src)
  );

`ifndef SYNTHESIS
  // The retirement trace observes the PRF without adding a hardware port.
  logic [XLEN-1:0] comm_rf_rd_value;

  always_comb begin : trace_value
    comm_rf_rd_value = u_physical_reg_file.rf_data[retire_phys];

    for (int k = 0; k < Channels; k++) begin
      if (wb_enable[k] && wb_phys[k] == retire_phys) comm_rf_rd_value = wb_value[k];
    end
  end

  // Check confirmed names against the map and speculative names against the ROB.
  always @(posedge clk_i) begin : check_ownership
    logic [Len5Cfg.PHYS_REGS-1:0] owned;
    phys_idx_t idx;

    if (rst_ni) begin
      owned = '0;

      for (int a = 0; a < XREG_NUM + FREG_NUM; a++) begin
        if (u_rename_map.confirmed_q[a].valid) begin
          idx = u_rename_map.confirmed_q[a].phys;
          assert (!owned[idx] && !u_physical_reg_status.pending[idx]);
          owned[idx] = 1'b1;
        end

        if (u_rename_map.speculative_q[a].valid) begin
          assert (u_physical_reg_status.used[u_rename_map.speculative_q[a].phys]);
        end
      end

      assert (owned == u_physical_reg_status.confirmed);

      if (!block_mode && !bb.reclaim) begin
        for (int r = 0; r < Len5Cfg.ROB_DEPTH; r++) begin
          if (u_commit_stage.u_rob.data_valid[r] && u_commit_stage.u_rob.data[r].rd_upd) begin
            idx = u_commit_stage.u_rob.phys[r];
            assert (!owned[idx]);
            owned[idx] = 1'b1;
          end
        end

        assert (owned == u_physical_reg_status.used);
        assert (wb_valid == wb_enable);
      end else begin
        assert (!retire_write && !(|(bb_confirm & bb_release)));
        for (int k = 0; k < Channels; k++) begin
          if (wb_valid[k] && !wb_enable[k]) assert (u_physical_reg_status.used[wb_phys[k]]);
        end
      end
    end
  end

  // Account for every allocation, including displaced names retained through
  // a merge. A killed group remains charged until its own cleanup edge.
  if (Len5Cfg.BB_COMMIT_EN) begin : gen_check_group_ownership
    typedef logic [Len5Cfg.PHYS_REGS-1:0] names_t;
    names_t [Len5Cfg.BB_DEPTH-1:0] names_q, names_d;

    always_comb begin : account
      names_d = names_q;

      if (bb.publish) names_d[bb.head] = '0;
      if (bb.reclaim) names_d[bb.released] = '0;

      if (bb.combine) begin
        names_d[bb.survivor] |= names_q[bb.absorbed];
        names_d[bb.absorbed]  = '0;
      end

      for (int i = 0; i < Width; i++) begin
        if (block_mode && alloc_valid[i] && !reuse_name[i]) names_d[issue_block[i]][alloc_phys[i]] = 1'b1;
      end
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : remember
      if (!rst_ni) names_q <= '0;
      else if (ex_mis_flush) names_q <= '0;
      else names_q <= names_d;
    end

    always @(posedge clk_i) begin : conservation
      names_t allocated;

      if (rst_ni && block_mode) begin
        allocated = u_physical_reg_status.confirmed;

        foreach (names_q[b]) begin
          assert (!(|(allocated & names_q[b])));
          allocated |= names_q[b];
        end

        assert (allocated == u_physical_reg_status.used);
        assert (!bb.publish || !(|(bb_confirm & ~names_q[bb.head])));

        for (int i = 0; i < Width; i++) begin
          if (alloc_valid[i] && reuse_name[i]) begin
            assert (names_d[issue_block[i]][alloc_phys[i]]);
          end
        end
      end
    end
  end
`endif

  // ---------------
  // EXECUTION STAGE
  // ---------------

  // Execution units
  // ---------------
  typedef `LEN5_BRANCH_WRITEBACK_T(rob_idx_t) branch_writeback_t;

  branch_exec_t      branch_exec;
  branch_writeback_t branch_writeback, observed_branch;
  cfi_id_t           branch_restart_cfi;
  logic              retire_valid;

  localparam int unsigned BuWidth = Len5Cfg.BU_ISSUE_WIDTH;
  localparam int unsigned PcKeyBits = bp_pc_key_bits(Len5Cfg.BP, Len5Cfg.LEN5_MULTIPLE_ISSUES);

  slot_t                [BuWidth-1:0]                btq_block;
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

    .block_mode_i   (block_mode),
    .issue_block_i  (issue_block),
    .kill_i         (bb_kill),
    .merge_i        (bb_merge),
    .absorbed_i     (bb_absorbed),
    .survivor_i     (bb_survivor),
    .publish_i      (bb_publish),
    .publish_block_i(bb_head),
    .stores_busy_o  (stores_busy),

    .fe_pcgen_ready_i  (fetch_pcgen_ready_i),
    .fe_bpu_valid_o    (fetch_bpu_valid_o),
    .fe_pcgen_valid_o  (bu_pcgen_valid),
    .fe_restart_cfi_o  (branch_restart_cfi),
    .branch_exec_o     (branch_exec),
    .branch_writeback_o(branch_writeback),
    .fe_res_o          (bu_res),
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
    .btq_block_o        (btq_block),
    .btq_valid_o        (btq_valid),
    .btq_rob_o          (btq_rob),
    .btq_key_o          (btq_key),
    .btq_kind_o         (btq_kind),
    .btq_meta_o         (btq_meta),
    .btq_history_ptr_o  (btq_history_ptr),

    .cdb_ready_i(cdb_ex_ready),
    .cdb_valid_i(operand_valid),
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

  // Common data buses (CDBs)
  // ------------------------
  cdb #(
    .Len5Cfg(Len5Cfg)
  ) u_cdb (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .flush_i    (ex_mis_flush),
    .rs_valid_i (ex_cdb_valid),
    .rs_ready_o (cdb_ex_ready),
    .rs_data_i  (ex_cdb_data),
    .rob_ready_i(comm_cdb_ready),
    .valid_o    (cdb_others_valid),
    .data_o     (cdb_others_data)
  );

  // ----------------------------
  // BRANCH RECOVERY AND TRAINING
  // ----------------------------

  // Frontend recovery
  // -----------------
  cfi_id_t except_cfi_cut;

  assign fetch_mis_flush_o   = issue_flush || bb_redirect;
  assign fetch_pcgen_valid_o = block_mode ? bb_redirect : bu_pcgen_valid;
  assign fetch_res_o         = block_mode ? resolution_t'{
    pc: observed_branch.pc, target: observed_branch.target,
    taken: observed_branch.taken, mispredict: bb_redirect
  } : bu_res;
  assign fetch_cfi_restart_o = except_flush || fetch_pcgen_valid_o;
  assign fetch_cfi_cut_o     = except_flush ? except_cfi_cut : (block_mode ? bb_restart_cfi : branch_restart_cfi);

`ifndef SYNTHESIS
  // A squashed branch must never resolve for a reused ROB slot, even at the same PC.
  cfi_id_t issued_cfi_id[Len5Cfg.ROB_DEPTH];

  always_ff @(posedge clk_i) begin : branch_owner
    for (int lane = 0; lane < Len5Cfg.ISSUE_WIDTH; lane++) begin
      if (issue_comm_valid[lane])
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
      .Len5Cfg      (Len5Cfg),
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
      .bb_i               (bb),
      .issue_block_i      (btq_block),
      .issue_valid_i      (btq_valid),
      .issue_rob_i        (btq_rob),
      .issue_key_i        (btq_key),
      .issue_kind_i       (btq_kind),
      .issue_meta_i       (btq_meta),
      .issue_history_ptr_i(btq_history_ptr),
      .branch_writeback_i (observed_branch),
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
    // Check the originating CFI independently of the queue's state and ROB comparisons.
    cfi_id_t cfi_id_q[Depth];
    cfi_id_t retired_cfi_id;

    assert property (@(posedge clk_i) disable iff (!rst_ni)
        branch_writeback.valid |-> cdb_others_valid[BranchChannel] && comm_cdb_ready[BranchChannel] &&
        cdb_others_data[BranchChannel].rob_idx == branch_writeback.rob_idx);

    assign retired_cfi_id = u_commit_stage.safe_cfi_q + 1'b1;

    // Check the packed channels against accepted instructions in original issue order.
    always @(posedge clk_i) begin : check_btq_issue
      int unsigned channel;

      channel = 0;

      if (rst_ni) begin
        for (int i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin
          if (il_ex_valid[i] && ex_issue_ready[i] && issue_ex_assigned_eu[i] == EU_BRANCH_UNIT) begin
            fetch_pkg::cfi_kind_t expected_kind;

            casez (issue_comm_instr[i])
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
          cfi_id_q[slot] == (block_mode ? bb_restart_cfi : u_exec_stage.u_branch_unit.u_branch_rs.writeback_cfi_id));
      assert property (@(posedge clk_i) disable iff (!rst_ni)
          u_btq.observe_match[slot] |-> (bb_publish && $signed(cfi_id_q[slot] - fetch_safe_frontier_o) <= 0) ||
              (u_commit_stage.retire_cfi && cfi_id_q[slot] == retired_cfi_id));
    end
`endif
  end else begin : gen_no_btq
    logic unused_direction_training;

    assign unused_direction_training = ^{
      btq_block, btq_valid, btq_rob, btq_key, btq_kind, btq_meta, btq_history_ptr,
      bp_dir_train_ready_i, retire_valid, observed_branch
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

    .bb_o             (bb),
    .issue_block_o    (issue_block),
    .first_o          (first),
    .serial_i         (serial),
    .stores_busy_i    (stores_busy),
    .issue_cfi_i      (issue_cfi_id),
    .branch_i         (branch_writeback),
    .branch_o         (observed_branch),
    .redirect_id_o    (bb_restart_cfi),
    .replay_o         (replay),
    .retired_o        (bb_retired),
    .originals_o      (bb_originals),
    .classes_o        (bb_classes),
    .flags_o          (bb_flags),
    .pending_o        (pending_instr),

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

    .issue_accept_i     (issue_comm_valid),
    .issue_ready_o      (rob_ready),
    .issue_data_i       (issue_comm_rob_data),
    .issue_instr_i      (issue_comm_instr),
    .issue_tail_idx_o   (comm_issue_rob_tail_idx),
    .issue_phys_i       (alloc_phys),
    .issue_operand_i    (issue_operand),
    .issue_resume_o     (comm_issue_resume),

    .cdb_valid_i(cdb_others_valid),
    .cdb_data_i (cdb_others_data),
    .cdb_ready_o(comm_cdb_ready),

    .sb_mem_idx_i  (sb_comm_mem_idx),
    .sb_mem_clear_o(comm_sb_mem_clear),

    .wb_valid_o    (wb_valid),
    .wb_phys_o     (wb_phys),
    .wb_rob_idx_o  (wb_rob_idx),
    .wb_value_o    (wb_value),

    .rd_valid_o    (retire_write),
    .rd_fp_o       (retire_fp),
    .rd_idx_o      (comm_rf_rd_idx),
    .rd_rob_idx_o  (comm_regstat_rob_idx),
    .rd_phys_o     (retire_phys),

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
    .csr_data_o       (comm_csr_data)
  );

  // ----------------------------
  // CONTROL AND STATUS REGISTERS
  // ----------------------------
  logic read_port, unused_stats;

  assign read_port    = csr_read && !comm_csr_valid && comm_csr_op != CSR_OP_SYSTEM;
  assign unused_stats = ^{bb_originals, replay};

  csrs #(
    .Len5Cfg(Len5Cfg)
  ) u_csrs (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .valid_i      (comm_csr_valid || read_port),
    .retired_i    (bb_retired),
    .classes_i    (bb_classes),
    .flags_i      (bb_flags),
    .trap_enter_i (comm_csr_trap_enter),
    .mret_commit_i(comm_csr_mret_commit),
    .comm_insn_i  (comm_csr_comm_insn),
    .comm_op_i    (read_port ? CSR_OP_CSRRS : comm_csr_op),
    .addr_i       (read_port ? read_addr : comm_csr_addr),
    .rs1_idx_i    (read_port ? '0 : comm_csr_rs1_idx),
    .data_i       (comm_csr_data),
    .rd_idx_i     (comm_rf_rd_idx),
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

`ifndef SYNTHESIS
  `include "bb_trace.svh"

  if (!Len5Cfg.BB_COMMIT_EN) begin : gen_unused_trace
    logic unused_trace;

    assign unused_trace = ^{bb_trace_count, bb_trace[0]};
  end
`endif

endmodule
