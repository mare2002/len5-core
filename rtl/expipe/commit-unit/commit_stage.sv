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
  localparam int unsigned BranchChannel = len5_config_pkg::cdb_channel(Len5Cfg, expipe_pkg::CDB_BRANCH_UNIT, 0),
  localparam int unsigned Channels = Len5Cfg.NUM_CDB,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam type bb_event_t = `LEN5_BB_EVENT_T(Len5Cfg),
  localparam type slot_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type count_t = `LEN5_BB_COUNT_T(Len5Cfg),
  localparam type phys_idx_t = logic [$clog2(Len5Cfg.PHYS_REGS)-1:0],
  localparam type branch_exec_t = `LEN5_BRANCH_EXEC_T(Len5Cfg),
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type branch_writeback_t = `LEN5_BRANCH_WRITEBACK_T(rob_idx_t),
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

  // Block formation, recovery and publication
  input  cfi_id_t [Width-1:0] issue_cfi_i,
  input  logic                serial_i,
  input  logic                stores_busy_i,
  input  branch_writeback_t branch_i,
  output branch_writeback_t branch_o,
  output bb_event_t           bb_o,
  output slot_t   [Width-1:0] issue_block_o,
  output logic    [Width-1:0] first_o,
  output logic                replay_o,
  output count_t              retired_o,
  output count_t              originals_o,
  output count_t  [3:0]       classes_o,
  output expipe_pkg::flags_t  flags_o,
  output expipe_pkg::retirement_pending_t pending_o,
  output cfi_id_t             redirect_id_o,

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

  // Issue stage
  input  logic                   [Width-1:0] issue_accept_i,
  output logic                   [Width-1:0] issue_ready_o,
  input  expipe_pkg::rob_entry_t [Width-1:0] issue_data_i,
  input  len5_pkg::instr_t       [Width-1:0] issue_instr_i,
  output rob_idx_t               [Width-1:0] issue_tail_idx_o,
  input  phys_idx_t              [Width-1:0] issue_phys_i,
  input  logic [len5_pkg::XLEN-1:0]          issue_operand_i,
  output logic                               issue_resume_o,

  /* Common data bus (CDB) */
  input  logic                [Channels-1:0] cdb_valid_i,
  input  cdb_data_t           [Channels-1:0] cdb_data_i,
  output logic                [Channels-1:0] cdb_ready_o,

  // Commit logic <--> store buffer
  input  rob_idx_t sb_mem_idx_i,   // executing store ROB index
  output logic     sb_mem_clear_o, // store is clear to execute

  // Registered writeback
  output logic                [Channels-1:0] wb_valid_o,
  output phys_idx_t           [Channels-1:0] wb_phys_o,
  output rob_idx_t            [Channels-1:0] wb_rob_idx_o,
  output logic                [Channels-1:0][len5_pkg::XLEN-1:0] wb_value_o,

  // Architectural retirement
  output logic                             rd_valid_o,
  output logic                             rd_fp_o,
  output logic [len5_pkg::REG_IDX_LEN-1:0] rd_idx_o,
  output rob_idx_t                         rd_rob_idx_o,
  output phys_idx_t                        rd_phys_o,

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
  output logic [len5_pkg::XLEN-1:0] csr_data_o
);

  import len5_config_pkg::*;
  import expipe_pkg::*;
  import len5_pkg::*;
  import csr_pkg::*;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------
  // Input register data
  // -------------------
  typedef struct packed {
    phys_idx_t     phys;
    commit_entry_t data;
  } inreg_data_t;

  inreg_data_t inreg_data_in, inreg_data_out;

  // Commit decoder
  // --------------
  comm_type_t cd_comm_type;
  commit_effect_t cu_effect;
  csr_op_t    cd_csr_op;

  // Branch retirement
  // -----------------
  ras_checkpoint_t branch_ras_checkpoint, retire_checkpoint;
  logic            branch_resolved, retire_cfi;
  cfi_id_t         safe_cfi_q, closed_cfi, published_cfi;

  // Independent CDB input registers
  // -------------------------------
  logic         [Channels-1:0] lookup_valid, lookup_write, accept_cdb;
  phys_idx_t    [Channels-1:0] lookup_phys, cdb_phys_q;
  logic         [Channels-1:0] cdb_valid_q, cdb_write_q, complete;
  cdb_data_t    [Channels-1:0] cdb_q;
  rob_idx_t     [Channels-1:0] lookup_tag, complete_tag;
  logic         [Channels-1:0] raised;
  except_code_t [Channels-1:0] cause;
  flags_t       [Channels-1:0] flags;
  slot_t        [Channels-1:0] lookup_block, cdb_block_q;
  logic                       csr_write;

  logic [Width-1:0] rob_ready, checkpoint_ready, group_ready;
  retirement_pending_t rob_pending, group_pending;
  logic block_mode, blocks_empty, restart, global_flush, cu_redirect;
  logic [XLEN-1:0] restart_pc;
  count_t group_size, remaining;
  history_ptr_t confirmed_history_ptr, branch_ptr, published_ptr;
  ras_checkpoint_t committed_ras, branch_ras, published_ras;
  logic conditional;
  typedef struct packed {
    logic            valid;
    logic [ALEN-1:0] pc;
    logic [ALEN-1:0] target;
    logic            taken;
  } branch_record_t;

  branch_record_t   branch_q;
  rob_idx_t         head_idx;
  instr_t           special_instr_q;
  logic [XLEN-1:0]  csr_operand_q, fault_addr_q;
  rob_idx_t         fault_idx_q;
  logic             fault_valid_q;

  // ROB <--> input register
  // -----------------------
  logic          rob_reg_valid;
  logic          reg_rob_ready;
  commit_entry_t rob_reg_head_entry;
  rob_idx_t      transfer_idx;

  // Mutually exclusive ordered and block checkpoint accesses
  // --------------------------------------------------------
  localparam int unsigned Blocks = Len5Cfg.BB_DEPTH;
  localparam int unsigned Depth = Len5Cfg.ROB_DEPTH;
  localparam int unsigned PcRows = Len5Cfg.BB_COMMIT_EN && Blocks > Depth ? Blocks : Depth;
  typedef logic [$clog2(PcRows)-1:0] pc_row_t;

  logic [XLEN-1:0]            pc_q[PcRows];
  logic [Depth-1:0]           ordered_pc_we;
  logic [Depth-1:0][XLEN-1:0] ordered_pc_write;
  logic [Blocks-1:0]          block_pc_we, block_ras_we;
  logic [XLEN-1:0]            block_pc_write[Blocks], block_pc_read[Blocks];
  ras_checkpoint_t            block_ras_write[Blocks], block_ras_read[Blocks];

  // Store write authorization
  // -------------------------
  logic rob_sb_mem_clear;
  logic inreg_blocks_store, spill_blocks_store;

  // Input register <--> commit CU
  // -----------------------------
  logic                                            inreg_cu_mispredicted;
  logic                                            cu_inreg_ready;
  logic                                            inreg_cu_valid;

  // Input registers <--> outputs
  // ----------------------------
  logic inreg_buff_full, inreg_buff_recovery;

  // Committing instruction register
  // -------------------------------
  logic         comm_reg_en, comm_reg_clr;
  inreg_data_t  comm_reg_data;
  csr_op_t      comm_reg_csr_op;
  except_code_t comm_except_code;

  // CSR data MUX
  // ------------
  comm_csr_sel_t                    cu_csr_sel;
  logic          [CSR_ADDR_LEN-1:0] cu_csr_addr;
  logic          [        XLEN-1:0] csr_data;
  logic          [CSR_ADDR_LEN-1:0] csr_addr;
  logic          [             1:0] unused_mtvec_mode;

  // Commit CU <--> others
  // ---------------------
  logic                             cu_csr_override;
  logic                             cu_mis_flush;
  logic                             cu_except_flush;
  logic                             cu_pc_sel_mepc;

  // ---------------
  // COMMIT PIPELINE
  // ---------------
  // Each channel drains every cycle. Cancellation suppresses all effects
  // of a registered result, including writeback and completion accounting.
  assign cdb_ready_o  = '1;
  assign global_flush = cu_mis_flush || restart;

  for (genvar k = 0; k < Channels; k++) begin : gen_input
    logic [Channels-1:0] in_flight;
    logic killed;

    for (genvar j = 0; j < Channels; j++) begin : gen_busy
      assign in_flight[j] = cdb_valid_q[j] && complete_tag[j] == lookup_tag[k];
    end

    assign lookup_tag[k]   = cdb_data_i[k].rob_idx;
    assign accept_cdb[k]   = cdb_valid_i[k] && cdb_ready_o[k] && lookup_valid[k] && !(|in_flight);
    assign complete_tag[k] = cdb_q[k].rob_idx;
    assign raised[k]       = cdb_q[k].except_raised;
    assign cause[k]        = cdb_q[k].except_code;
    assign flags[k]        = cdb_q[k].flags;
    assign killed          = bb_o.active && bb_o.kill[cdb_block_q[k]];
    assign complete[k]     = cdb_valid_q[k] && !global_flush && !killed;

    always_ff @(posedge clk_i or negedge rst_ni) begin : cdb_valid
      if (!rst_ni) cdb_valid_q[k] <= 1'b0;
      else if (global_flush) cdb_valid_q[k] <= 1'b0;
      else cdb_valid_q[k] <= accept_cdb[k];
    end

    always_ff @(posedge clk_i) begin : cdb_payload
      if (accept_cdb[k]) begin
        cdb_q[k]       <= cdb_data_i[k];
        cdb_phys_q[k]  <= lookup_phys[k];
        cdb_write_q[k] <= lookup_write[k] && !cdb_data_i[k].except_raised;
      end
    end

    if (Len5Cfg.BB_COMMIT_EN) begin : gen_association
      // The ROB translates any concurrent merge before capture.
      always_ff @(posedge clk_i) begin : owner
        if (accept_cdb[k]) cdb_block_q[k] <= lookup_block[k];
      end
    end else begin : gen_ordered
      assign cdb_block_q[k] = '0;
    end

    // A serialized CSR uses port zero while the execution pipe is empty.
    if (k == 0) begin : gen_csr
      assign wb_valid_o[k]   = (complete[k] && cdb_write_q[k]) || (csr_write && rd_valid_o);
      assign wb_phys_o[k]    = csr_write ? rd_phys_o : cdb_phys_q[k];
      assign wb_rob_idx_o[k] = csr_write ? rd_rob_idx_o : complete_tag[k];
      assign wb_value_o[k]   = csr_write ? csr_data_i : cdb_q[k].res_value;
    end else begin : gen_cdb
      assign wb_valid_o[k]   = complete[k] && cdb_write_q[k];
      assign wb_phys_o[k]    = cdb_phys_q[k];
      assign wb_rob_idx_o[k] = complete_tag[k];
      assign wb_value_o[k]   = cdb_q[k].res_value;
    end
  end

  // -------------------
  // BLOCK PARTICIPATION
  // -------------------

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_blocks
    comm_type_t [Width-1:0] issue_class;
    logic [Width-1:0][XLEN-1:0] issue_pc;
    logic resolved, redirect;

    for (genvar i = 0; i < Width; i++) begin : gen_class
      assign issue_class[i] = issue_data_i[i].comm_type;
      assign issue_pc[i]    = issue_data_i[i].instr_pc;
    end

    // Only the statically connected branch channel needs a sideband.
    // Resolve before masking younger channels with this branch's kill set.
    always_ff @(posedge clk_i) begin : association
      if (accept_cdb[BranchChannel]) begin
        branch_q    <= '{valid: branch_i.valid, pc: branch_i.pc, target: branch_i.target, taken: branch_i.taken};
      end
    end

    assign resolved = cdb_valid_q[BranchChannel] && !global_flush && branch_q.valid && !raised[BranchChannel];
    assign redirect = resolved && cause[BranchChannel] == E_MISPREDICTION;

    always_comb begin : observation
      branch_o = branch_i;

      if (block_mode) begin
        branch_o = '{valid: resolved, rob_idx: complete_tag[BranchChannel], pc: branch_q.pc, target: branch_q.target, taken: branch_q.taken};
      end
    end

    block_table #(
      .Len5Cfg(Len5Cfg)
    ) u_blocks (
      .clk_i           (clk_i),
      .rst_ni          (rst_ni),
      .flush_i         (global_flush),
      .active_i        (block_mode),
      .drain_i         (serial_i),
      .accept_i        (issue_accept_i),
      .class_i         (issue_class),
      .pc_i            (issue_pc),
      .ras_i           (issue_ras_checkpoint_i),
      .cfi_i           (issue_cfi_i),
      .ready_o         (group_ready),
      .slot_o          (issue_block_o),
      .first_o         (first_o),
      .complete_i      (complete),
      .complete_slot_i (cdb_block_q),
      .fault_i         (raised),
      .resolved_i      (resolved),
      .redirect_i      (redirect),
      .flags_i         (flags),
      .pc_read_i       (block_pc_read),
      .pc_write_o      (block_pc_write),
      .pc_we_o         (block_pc_we),
      .ras_read_i      (block_ras_read),
      .ras_write_o     (block_ras_write),
      .ras_we_o        (block_ras_we),
      .confirmed_cfi_i (safe_cfi_q),
      .publish_cfi_o   (published_cfi),
      .publish_ptr_o   (published_ptr),
      .confirmed_ptr_i (confirmed_history_ptr),
      .confirmed_ras_i (committed_ras),
      .branch_ptr_o    (branch_ptr),
      .branch_id_o     (redirect_id_o),
      .branch_ras_o    (branch_ras),
      .publish_ras_o   (published_ras),
      .conditional_o   (conditional),
      .event_o         (bb_o),
      .empty_o         (blocks_empty),
      .replay_o        (restart),
      .replay_pc_o     (restart_pc),
      .total_o         (group_size),
      .originals_o     (originals_o),
      .pending_o       (group_pending),
      .classes_o       (classes_o),
      .flags_o         (flags_o)
    );
  end else begin : gen_conventional
    logic unused_inputs;

    assign unused_inputs  = ^{issue_cfi_i, lookup_block, branch_ptr, branch_ras, published_ras,
                               confirmed_history_ptr, committed_ras, branch_q, cdb_block_q};
    assign block_pc_we     = '0;
    assign block_pc_write  = '{default: '0};
    assign block_ras_we    = '0;
    assign block_ras_write = '{default: '0};
    assign published_ptr   = '0;
    assign published_cfi   = '0;
    assign branch_q       = '0;
    assign branch_o       = branch_i;
    assign bb_o           = '0;
    assign group_ready    = '0;
    assign issue_block_o  = '0;
    assign first_o        = '0;
    assign branch_ptr     = '0;
    assign redirect_id_o  = '0;
    assign branch_ras     = '0;
    assign published_ras  = '0;
    assign conditional    = 1'b0;
    assign blocks_empty   = 1'b1;
    assign restart        = 1'b0;
    assign restart_pc     = '0;
    assign group_size     = '0;
    assign originals_o    = '0;
    assign group_pending  = '0;
    assign classes_o      = '0;
    assign flags_o        = '0;
  end

  assign retired_o = bb_o.publish ? group_size : '0;
  // The table holds accrued flags after completion. Earlier FP producers
  // still in the ROB can contribute new flags until registered writeback.
  always_comb begin : csr_dependencies
    pending_o = rob_pending;

    if (block_mode) begin
      pending_o    = group_pending;
      pending_o.effects.fp = group_pending.effects.fp || rob_pending.effects.fp;
    end
  end

  for (genvar i = 0; i < Width; i++) begin : gen_admit
    logic replay_credit;

    assign replay_credit = !replay_o || (int'(rob_pending.total) + i < int'(remaining) && !stores_busy_i);
    assign issue_ready_o[i] = rob_ready[i] && (block_mode ? group_ready[i] :
        checkpoint_ready[i] && replay_credit && !(stores_busy_i && serial_i));
  end

  // Only a serialized lane-zero grant arrives complete. Issue then waits
  // for retirement or recovery. Keep the word through the ROB flush so
  // EXCEPT_SAVE_INSTR can write mtval two cycles after the fault reaches head.
  always_ff @(posedge clk_i) begin : serialized_instruction
    if (issue_accept_i[0] && issue_data_i[0].res_ready) begin
      special_instr_q <= issue_instr_i[0];
      csr_operand_q   <= issue_operand_i;
    end
  end

  // Compare circular distances only in the ordered ROB. Block faults
  // replay in program order, regardless of channel rank or physical tag.
  logic new_fault;
  rob_idx_t oldest_tag;
  logic [XLEN-1:0] oldest_address;

  always_comb begin : oldest_fault
    new_fault      = 1'b0;
    oldest_tag     = fault_idx_q;
    oldest_address = '0;

    for (int k = 0; k < Channels; k++) begin
      if (!block_mode && complete[k] && raised[k] &&
          (!(fault_valid_q || new_fault) || (complete_tag[k] - head_idx) < (oldest_tag - head_idx))) begin
        new_fault      = 1'b1;
        oldest_tag     = complete_tag[k];
        oldest_address = cdb_q[k].res_value;
      end
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : fault_address
    if (!rst_ni) begin
      fault_valid_q <= 1'b0;
      fault_idx_q   <= '0;
      fault_addr_q  <= '0;
    end else if (global_flush) begin
      fault_valid_q <= 1'b0;

      // A fetch fault arrives complete, without a broadcast. Use its PC
      // unless this instruction supplied a target or data address on the CDB.
      if (cu_effect == COMMIT_EFFECT_DISCARD && (!fault_valid_q || fault_idx_q != rd_rob_idx_o)) begin
        fault_addr_q <= comm_reg_data.data.instr_pc;
      end
    end else if (new_fault) begin
      fault_valid_q <= 1'b1;
      fault_idx_q   <= oldest_tag;
      fault_addr_q  <= oldest_address;
    end
  end

  // Instruction and replay PCs
  // --------------------------
  // A block keeps its first PC through ROB recycling. On a forward merge
  // the younger slot receives the older PC alongside any new allocations.
  for (genvar r = 0; r < PcRows; r++) begin : gen_pc
    if (Len5Cfg.BB_COMMIT_EN && r < Blocks && r < Depth) begin : gen_shared
      always_ff @(posedge clk_i) begin : save
        if (block_pc_we[r]) pc_q[r] <= block_pc_write[r];
        else if (ordered_pc_we[r]) pc_q[r] <= ordered_pc_write[r];
      end
    end else if (r < Depth) begin : gen_ordered_only
      always_ff @(posedge clk_i) begin : save
        if (ordered_pc_we[r]) pc_q[r] <= ordered_pc_write[r];
      end
    end else begin : gen_block_only
      always_ff @(posedge clk_i) begin : save
        if (block_pc_we[r]) pc_q[r] <= block_pc_write[r];
      end
    end
  end

  for (genvar b = 0; b < Blocks; b++) begin : gen_read_pc
    if (Len5Cfg.BB_COMMIT_EN) begin : gen_active
      assign block_pc_read[b] = pc_q[b];
    end else begin : gen_unused
      logic unused_block;

      assign block_pc_read[b] = '0;
      assign unused_block = ^{block_pc_read[b], block_pc_we[b], block_pc_write[b], block_ras_read[b]};
    end
  end

  // Reorder buffer
  // --------------
  rob #(
    .Len5Cfg(Len5Cfg)
  ) u_rob (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .flush_i         (global_flush),
    .bb_i            (bb_o),
    .issue_block_i   (issue_block_o),
    .lookup_block_o  (lookup_block),
    .pending_o       (rob_pending),

    .issue_accept_i  (issue_accept_i),
    .issue_ready_o   (rob_ready),
    .issue_data_i    (issue_data_i),
    .issue_phys_i    (issue_phys_i),
    .issue_tail_idx_o(issue_tail_idx_o),

    .lookup_idx_i    (lookup_tag),
    .lookup_valid_o  (lookup_valid),
    .lookup_write_o  (lookup_write),
    .lookup_phys_o   (lookup_phys),

    .complete_i      (complete),
    .complete_idx_i  (complete_tag),
    .except_raised_i (raised),
    .except_code_i   (cause),
    .flags_i         (flags),

    .sb_mem_idx_i    (sb_mem_idx_i),
    .sb_mem_clear_o  (rob_sb_mem_clear),

    .comm_valid_o    (rob_reg_valid),
    .comm_ready_i    (reg_rob_ready),
    .comm_data_o     (rob_reg_head_entry),
    .comm_idx_o      (transfer_idx),
    .comm_pc_i       (pc_q[pc_row_t'(transfer_idx)]),
    .pc_we_o         (ordered_pc_we),
    .pc_write_o      (ordered_pc_write),
    .comm_phys_o     (inreg_data_in.phys),

    .retire_i        (retire_valid_o),
    .head_idx_o      (head_idx)
  );

  if (Len5Cfg.BP.RAS_EN) begin : gen_checkpoints
    branch_checkpoints #(
      .Len5Cfg(Len5Cfg)
    ) u_checkpoints (
      .clk_i        (clk_i),
      .rst_ni       (rst_ni),
      .flush_i      (global_flush),
      .issue_valid_i(block_mode ? '0 : issue_accept_i),
      .issue_ready_o(checkpoint_ready),
      .issue_idx_i  (issue_tail_idx_o),
      .checkpoint_i (issue_ras_checkpoint_i),
      .resolve_idx_i(branch_exec_i.rob_idx),
      .resolved_o   (branch_ras_checkpoint),
      .retire_i     (retire_valid_o),
      .retire_idx_i (rd_rob_idx_o),
      .retired_o    (retire_checkpoint),
      .block_mode_i (block_mode),
      .block_we_i   (block_ras_we),
      .block_write_i(block_ras_write),
      .block_read_o (block_ras_read)
    );
  end else begin : gen_no_checkpoints
    logic unused_checkpoints;

    assign unused_checkpoints    = ^{issue_ras_checkpoint_i, branch_exec_i.rob_idx};
    assign checkpoint_ready      = '1;
    assign branch_ras_checkpoint = '0;
    assign retire_checkpoint     = '0;
  end

  // ROB head buffer
  // ---------------
  assign inreg_data_in.data = rob_reg_head_entry;

  // Input spill cell
  spill_cell_ext #(
    .DATA_T  (inreg_data_t),
    .SKIP    (Len5Cfg.COMMIT_SPILL_SKIP),
    .BUFFER_T(logic)
  ) u_input_reg (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .flush_i    (global_flush),
    .valid_i    (rob_reg_valid),
    .ready_i    (cu_inreg_ready),
    .valid_o    (inreg_cu_valid),
    .ready_o    (reg_rob_ready),
    .data_i     (inreg_data_in),
    .data_o     (inreg_data_out),
    .buff_full_o(inreg_buff_full),
    .buff_data_o(inreg_buff_recovery)
  );

  // Committing instruction register
  // -------------------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : comm_reg
    if (!rst_ni) begin
      comm_reg_data   <= 'h0;
      comm_reg_csr_op <= CSR_OP_CSRRW;
    end else if (comm_reg_clr) begin
      comm_reg_data   <= 'h0;
      comm_reg_csr_op <= CSR_OP_CSRRW;
    end else if (comm_reg_en) begin
      comm_reg_data   <= inreg_data_out;
      comm_reg_csr_op <= cd_csr_op;
    end
  end

  // Commit decoder
  // --------------
  commit_decoder u_comm_decoder (
    .comm_type_i (inreg_data_out.data.comm_type),
    .result_i    (inreg_data_out.data.result),
    .csr_funct3_i(special_instr_q.r.funct3),
    .comm_type_o (cd_comm_type),
    .mispredict_o(inreg_cu_mispredicted),
    .csr_op_o    (cd_csr_op)
  );

  // Commit control unit
  // -------------------
  // NOTE: the commit CU is a Moore FSM that receives inputs from the commit
  //       logic input register (spill cell). Since its output will only be
  //       available the next cycle, the instruction is buffered inside the
  //       'comm_reg' register above.

  assign comm_except_code = comm_reg_data.data.result.payload.except_code;

  // Control unit
  commit_cu #(
    .Len5Cfg(Len5Cfg)
  ) u_commit_cu (
    .serial_i          (serial_i),
    .blocks_empty_i    (blocks_empty && !bb_o.reclaim),
    .restart_i         (restart),
    .restart_length_i  (group_size),
    .block_mode_o      (block_mode),
    .replay_o          (replay_o),
    .remaining_o       (remaining),
    .effect_o          (cu_effect),
    .clk_i             (clk_i),
    .rst_ni            (rst_ni),
    .comm_type_i       (cd_comm_type),
    .mispredict_i      (inreg_cu_mispredicted),
    .comm_reg_en_o     (comm_reg_en),
    .comm_reg_clr_o    (comm_reg_clr),
    .csr_writeback_o   (csr_write),
    .comm_csr_sel_o    (cu_csr_sel),
    .valid_i           (inreg_cu_valid),
    .ready_o           (cu_inreg_ready),
    // Exception recovery continues after the input spill cell has been flushed.
    .except_code_i     (comm_except_code),
    .csr_valid_o       (csr_valid_o),
    .csr_override_o    (cu_csr_override),
    .csr_trap_enter_o  (csr_trap_enter_o),
    .csr_mret_commit_o (csr_mret_commit_o),
    .csr_comm_insn_o   (csr_comm_insn_o),
    .csr_addr_o        (cu_csr_addr),
    .fe_ready_i        (fe_ready_i),
    .fe_except_raised_o(cu_redirect),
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
  assign retire_valid_o = cu_effect inside {COMMIT_EFFECT_RETIRE, COMMIT_EFFECT_BRANCH_RESTART};
  assign retire_cfi = retire_valid_o &&
      csr_comm_insn_o inside {COMM_CSR_INSTR_TYPE_BRANCH, COMM_CSR_INSTR_TYPE_JUMP};
  assign branch_resolved = branch_exec_i.valid && !branch_exec_i.fault;

  // Include the retiring jump when protecting its RAS writer on a restart.
  assign closed_cfi       = bb_o.publish ? published_cfi : safe_cfi_q + cfi_id_t'(retire_cfi);
  assign safe_frontier_o  = closed_cfi;
  assign except_cfi_cut_o = safe_cfi_q;

  always_ff @(posedge clk_i or negedge rst_ni) begin : cfi_frontier
    if (!rst_ni) safe_cfi_q <= '1;
    else if (retire_cfi || bb_o.publish) safe_cfi_q <= closed_cfi;
  end

  // Conditional branch history
  // --------------------------
  if (Len5Cfg.BP.DIR_PRED != BP_OFF) begin : gen_history
    history_ptr_t resolved_q, confirmed_q;
    logic resolve_conditional, retire_conditional;

    // Execution writes the actual direction at the next resolved history slot.
    assign resolve_conditional     = branch_resolved && branch_exec_i.conditional;
    assign confirmed_history_ptr   = confirmed_q;
    assign history_resolve_o.valid = block_mode ? branch_o.valid && conditional : resolve_conditional;
    assign history_resolve_o.ptr   = block_mode ? branch_ptr - 1'b1 : resolved_q;
    assign history_resolve_o.taken = block_mode ? branch_o.taken : branch_exec_i.taken;

    assign retire_conditional = retire_valid_o && csr_comm_insn_o == COMM_CSR_INSTR_TYPE_BRANCH;

    always_ff @(posedge clk_i or negedge rst_ni) begin : confirmed_history
      if (!rst_ni) confirmed_q <= '0;
      else if (bb_o.publish) confirmed_q <= published_ptr;
      else if (retire_conditional) confirmed_q <= confirmed_q + 1'b1;
    end

    // Exception repair and CFI retirement are mutually exclusive.
    // Branch redirects retain the resolved outcomes.
    always_comb begin : history_repair
      restore_history_ptr_o = resolved_q;

      if (except_flush_o) restore_history_ptr_o = confirmed_q;
      else if (bb_o.redirect) restore_history_ptr_o = branch_ptr;
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : resolved_history
      if (!rst_ni) resolved_q <= '0;
      else if (except_flush_o) resolved_q <= confirmed_q;
      else if (block_mode) resolved_q <= bb_o.publish ? published_ptr : confirmed_q;
      else if (resolve_conditional) resolved_q <= resolved_q + 1'b1;
    end
  end else begin : gen_no_history
    logic unused_history;

    assign unused_history        = ^{branch_exec_i.conditional, branch_exec_i.taken, branch_ptr, published_ptr, conditional};
    assign confirmed_history_ptr = '0;
    assign history_resolve_o     = '0;
    assign restore_history_ptr_o = '0;
  end

  // Return address stack
  // --------------------
  if (Len5Cfg.BP.RAS_EN) begin : gen_ras
    typedef struct packed {
      `LEN5_RAS_SP_T(Len5Cfg)    sp;
      `LEN5_RAS_COUNT_T(Len5Cfg) count;
      logic [ALEN-1:0]           top;
      logic                      top_valid;
    } ras_top_t;

    ras_top_t        confirmed_q, retiring_top;
    ras_checkpoint_t resolved_q, next_resolved, safe_checkpoint;
    logic            retire_action, unused_writer;

    assign unused_writer = ^{retire_checkpoint.writer, retire_checkpoint.committed,
                             published_ras.action, published_ras.writer, published_ras.committed};

    assign retire_action = retire_cfi && retire_checkpoint.action;
    assign retiring_top  = {retire_checkpoint.sp, retire_checkpoint.count,
                            retire_checkpoint.top, retire_checkpoint.top_valid};

    always_ff @(posedge clk_i or negedge rst_ni) begin : confirmed_ras
      if (!rst_ni) confirmed_q <= '0;
      else if (bb_o.publish) confirmed_q <= {published_ras.sp, published_ras.count,
                                              published_ras.top, published_ras.top_valid};
      else if (retire_action) confirmed_q <= retiring_top;
    end

    // Exception repair uses the confirmed top. Its writer is already safe.
    assign safe_checkpoint = '{
      sp:        confirmed_q.sp,
      count:     confirmed_q.count,
      top:       confirmed_q.top,
      top_valid: confirmed_q.top_valid,
      committed: 1'b1,
      default:   '0
    };
    assign committed_ras = safe_checkpoint;

    always_comb begin : ras_repair
      restore_ras_checkpoint_o = resolved_q;

      if (except_flush_o) restore_ras_checkpoint_o = safe_checkpoint;
      else if (bb_o.redirect) begin
        restore_ras_checkpoint_o = branch_ras;
        restore_ras_checkpoint_o.committed |= $signed(branch_ras.writer - safe_frontier_o) <= 0;
      end
    end

    // Branch redirects use the last resolved post-action checkpoint. Its writer
    // can become safe on a later retirement edge while the top stays the same.
    always_comb begin : resolved_checkpoint
      next_resolved = resolved_q;

      if (branch_resolved && branch_ras_checkpoint.action) next_resolved = branch_ras_checkpoint;

      next_resolved.committed |= $signed(next_resolved.writer - safe_frontier_o) <= 0;
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : resolved_ras
      if (!rst_ni) resolved_q <= '0;
      else if (except_flush_o || block_mode) resolved_q <= safe_checkpoint;
      else resolved_q <= next_resolved;
    end
  end else begin : gen_no_ras
    logic unused_checkpoints;

    assign committed_ras  = '0;
    assign block_ras_read = '{default: '0};

    for (genvar b = 0; b < Blocks; b++) begin : gen_unused
      logic unused_write;

      assign unused_write = ^{block_ras_we[b], block_ras_write[b]};
    end

    assign unused_checkpoints = ^{branch_resolved, branch_ras, published_ras, branch_ras_checkpoint,
                                  retire_checkpoint};
    assign restore_ras_checkpoint_o = '0;
  end

  // ---------------
  // COMMIT DATAPATH
  // ---------------

  // CSR data
  // --------
  always_comb begin : csr_mux
    unique case (cu_csr_sel)
      COMM_CSR_SEL_INSN: begin
        csr_data = {{XLEN - ILEN{1'b0}}, special_instr_q};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_PC: begin
        csr_data = comm_reg_data.data.instr_pc;
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_EXCEPT: begin
        csr_data = {{XLEN - EXCEPT_TYPE_LEN{1'b0}}, comm_except_code};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_INT: begin
        csr_data = {1'b1, {XLEN - EXCEPT_TYPE_LEN - 1{1'b0}}, comm_except_code};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_ZERO: begin
        csr_data = 'h0;
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_FP: begin
        csr_data = {{XLEN - FCSR_FFLAGS_LEN{1'b0}}, comm_reg_data.data.result.payload.flags.fflags};
        csr_addr = cu_csr_addr;
      end
      COMM_CSR_SEL_FAULT_ADDR: begin
        csr_data = comm_except_code == E_BREAKPOINT ? '0 : fault_addr_q;
        csr_addr = cu_csr_addr;
      end
      default: begin  // serialized CSR operand
        csr_data = csr_operand_q;
        csr_addr = special_instr_q.i.imm11;
      end
    endcase
  end

  assign csr_op_o       = (cu_csr_override) ? CSR_OP_SYSTEM : comm_reg_csr_op;

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // All supported traps are synchronous and use mtvec.BASE in either mode.
  // The flushed ROB payload can already contain unrelated FP flags here.
  assign unused_mtvec_mode = csr_mtvec_i.mode;
  assign fe_except_raised_o = cu_redirect || restart;

  always_comb begin : restart_address
    fe_except_pc_o = {csr_mtvec_i.base, 2'b00};

    if (restart) fe_except_pc_o = restart_pc;
    else if (cu_pc_sel_mepc) fe_except_pc_o = csr_mepc_i;
  end

  // The head retains ownership until retirement, even with the spill enabled.
  assign rd_valid_o   = retire_valid_o && comm_reg_data.data.rd_upd;
  assign rd_fp_o      = comm_reg_data.data.rd_fp;
  assign rd_idx_o     = comm_reg_data.data.rd_idx;
  assign rd_rob_idx_o = head_idx;
  assign rd_phys_o    = comm_reg_data.phys;

  // Data to CSRs
  // ------------
  assign csr_addr_o    = csr_addr;
  assign csr_rs1_idx_o = special_instr_q.r.rs1;
  assign csr_data_o    = csr_data;

  // Store authorization and pipeline flush
  // --------------------------------------
  // Both exceptions and redirects block a younger store. The five payload
  // bits alone can also be a valid FP flag combination.
  assign inreg_blocks_store = inreg_cu_valid && inreg_data_out.data.result.exception_or_redirect;
  assign spill_blocks_store = inreg_buff_full && inreg_buff_recovery;

  // CU ready stays high for ordinary commits and low throughout recovery/serialization.
  assign sb_mem_clear_o = rob_sb_mem_clear && cu_inreg_ready && !inreg_blocks_store && !spill_blocks_store;
  assign ex_mis_flush_o = global_flush;
  assign except_flush_o = cu_except_flush || restart;

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  // The retirement log and Spike need the original encoding for every tag.
  // This simulation-only copy is independent of the serialized trap word.
  instr_t trace_instr_q[Len5Cfg.ROB_DEPTH];
  instr_t retire_instr;
  logic   retire_except, comm_reg_valid;

  always_ff @(posedge clk_i) begin : trace_instructions
    for (int i = 0; i < Width; i++) begin
      if (issue_accept_i[i]) trace_instr_q[issue_tail_idx_o[i]] <= issue_instr_i[i];
    end
  end

  assign retire_instr  = trace_instr_q[head_idx];
  assign retire_except = comm_reg_data.data.result.exception_or_redirect && comm_except_code != E_MISPREDICTION;

  // Independently check that every effect has a live instruction at the head.
  always_ff @(posedge clk_i or negedge rst_ni) begin : check_validity
    if (!rst_ni) comm_reg_valid <= 1'b0;
    else if (comm_reg_clr) comm_reg_valid <= 1'b0;
    else if (comm_reg_en) comm_reg_valid <= inreg_cu_valid;
  end

  always @(posedge clk_i) begin
    if (rst_ni) begin
      assert (!(|(issue_accept_i & ~issue_ready_o)));
      assert (!(cu_except_flush && retire_cfi));
      assert (!csr_write || !rd_fp_o);

      if (cu_effect != COMMIT_EFFECT_NONE) begin
        assert (comm_reg_valid && u_rob.data_valid[head_idx]);
        assert (comm_reg_data.data.instr_pc == u_rob.data[head_idx].instr_pc);
        assert ({rd_fp_o, rd_idx_o} == arch_idx_t'(u_rob.data[head_idx].destination));
        assert (comm_reg_data.data.comm_type == u_rob.data[head_idx].comm_type);
        assert (comm_reg_data.data.result == u_rob.data[head_idx].result);
        if (csr_write || (retire_except && comm_except_code == E_ILLEGAL_INSTRUCTION))
          assert (special_instr_q == retire_instr);
        assert (rd_phys_o == u_rob.phys[head_idx]);
      end

      // Illegal opcodes and runtime legality failures serialize at issue.
      for (int k = 0; k < Channels; k++) begin
        assert (!(complete[k] && raised[k] && cause[k] == E_ILLEGAL_INSTRUCTION));
        assert (!cdb_valid_i[k] || global_flush || accept_cdb[k]);

        for (int j = 0; j < k; j++) begin
          if (accept_cdb[k] && accept_cdb[j]) assert (lookup_tag[k] != lookup_tag[j]);
        end
      end

      assert (!csr_write || !(|complete));
      assert (!cu_mis_flush || !(|wb_valid_o));
      assert (!block_mode || !retire_valid_o);
      assert (!(|ordered_pc_we && |block_pc_we));
      assert (block_mode || !(|block_pc_we || |block_ras_we));
      if (branch_i.valid && block_mode && !global_flush) begin
        assert (accept_cdb[BranchChannel] && branch_i.rob_idx == lookup_tag[BranchChannel]);
      end
      assert (!replay_o || (!bb_o.combine && !bb_o.active));
      if (restart) assert (!(|wb_valid_o) && !bb_o.publish && !(|issue_accept_i));
    end
  end

`ifndef VERILATOR
  property p_no_except;
    @(posedge clk_i) disable iff (!rst_ni) ex_mis_flush_o |=> !fe_except_raised_o
  endproperty
  a_no_except :
  assert property (p_no_except)
  else $display("WARNING: Committing exception: %s", comm_except_code.name());

  // ISR address
  property p_except;
    @(posedge clk_i) disable iff (!rst_ni) fe_except_raised_o && !cu_pc_sel_mepc && !restart |->
      fe_except_pc_o == {csr_mtvec_i.base, 2'b00}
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
    @(posedge clk_i) disable iff (!rst_ni) !block_mode && u_commit_cu.curr_state == u_commit_cu.IDLE |->
      ##[1:100] u_commit_cu.curr_state != u_commit_cu.IDLE
  endproperty
  a_jb_instr :
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      cu_effect == COMMIT_EFFECT_BRANCH_RESTART |-> retire_cfi && cu_mis_flush);
  a_watchdog :
  assert property (p_watchdog)
  else
    $display(
        "IDLE timeout | pc: %h | instr: %h",
        comm_reg_data.data.instr_pc,
        retire_instr.raw
    );
`endif  /* VERILATOR */
`endif  /* SYNTHESIS */
endmodule
