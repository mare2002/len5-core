// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

// Speculative return address stack. Each checkpoint saves the top
// after the selected call or return, including the ID of its writer.
module bp_ras #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Depth = Len5Cfg.RAS_DEPTH,
  localparam type id_t = `LEN5_CFI_ID_T(Len5Cfg),
  localparam type checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg)
) (
  input  logic                                        clk_i,
  input  logic                                        rst_ni,

  // Prediction and speculative update
  output logic                                        valid_o,
  output logic                   [len5_pkg::ALEN-1:0] top_o,
  input  logic                                        accept_i,
  input  fetch_pkg::ras_action_t                      action_i,
  input  id_t                                         action_id_i,
  input  logic                   [len5_pkg::ALEN-1:0] link_i,
  output checkpoint_t                                 checkpoint_o,

  // Confirmation and recovery
  input  id_t                                         safe_frontier_i,
  input  logic                                        restore_i,
  input  id_t                                         restore_cut_i,
  input  checkpoint_t                                 restore_checkpoint_i
);

  typedef `LEN5_RAS_SP_T(Len5Cfg) sp_t;
  typedef `LEN5_RAS_COUNT_T(Len5Cfg) count_t;

  typedef struct packed {
    logic [len5_pkg::ALEN-1:0] address;
    logic                      valid;
    logic                      committed;
    id_t                       writer;
  } cell_t;

  cell_t cells_q[Depth];
  cell_t next_top, restored_top;
  sp_t sp_q, popped_sp, next_sp;
  count_t count_q, popped_count, next_count;
  logic push, pop;
  logic unused_restore_action;

  assign unused_restore_action = restore_checkpoint_i.action;

  // ----------------
  // STACK PREDICTION
  // ----------------

  // Stack pointer and depth
  // -----------------------
  // Pop before pushing so a coroutine switch replaces the top. A push
  // on a full stack reuses the oldest entry without increasing the count.
  assign push         = action_i[0];
  assign pop          = action_i[1] && count_q != '0;
  assign popped_sp    = Depth == 1 ? '0 : sp_q - sp_t'(pop);
  assign popped_count = count_q - count_t'(pop);
  assign next_sp      = Depth == 1 ? '0 : popped_sp + sp_t'(push);
  assign next_count   = popped_count + count_t'(push && popped_count != count_t'(Depth));

  // Top prediction and checkpoint
  // -----------------------------
  // Predict from the current top and checkpoint the top after the action.
  assign valid_o  = count_q != '0 && cells_q[sp_q].valid;
  assign top_o    = cells_q[sp_q].address;
  assign next_top = push ? '{link_i, 1'b1, 1'b0, action_id_i} : cells_q[next_sp];

  assign checkpoint_o = '{
    action:    action_i != fetch_pkg::RAS_NONE,
    sp:        next_sp,
    count:     next_count,
    top:       next_top.address,
    top_valid: next_count != '0 && next_top.valid,
    committed: next_top.committed,
    writer:    next_top.writer
  };

  // ------------
  // STACK UPDATE
  // ------------

  // Recovery and speculative update
  // -------------------------------
  // The saved writer may have become safe since the checkpoint was taken.
  assign restored_top = '{
    address:   restore_checkpoint_i.top,
    valid:     restore_checkpoint_i.top_valid,
    committed: restore_checkpoint_i.committed ||
               $signed(restore_checkpoint_i.writer - safe_frontier_i) <= 0,
    writer:    restore_checkpoint_i.writer
  };

  always_ff @(posedge clk_i or negedge rst_ni) begin : stack_pointer
    if (!rst_ni) begin
      sp_q    <= '0;
      count_q <= '0;
    end else if (restore_i) begin
      sp_q    <= restore_checkpoint_i.sp;
      count_q <= restore_checkpoint_i.count;
    end else if (accept_i) begin
      sp_q    <= next_sp;
      count_q <= next_count;
    end
  end

  // Stack entries
  // -------------
  for (genvar i = 0; i < Depth; i++) begin : gen_cell
    logic becomes_safe, lost_writer, repair_top, invalidate, confirm, write_top;

    // Compare writer IDs across wraparound. A confirmed entry survives
    // recovery even if its writer ID has since been reused.
    assign becomes_safe = $signed(cells_q[i].writer - safe_frontier_i) <= 0;
    assign lost_writer  = $signed(cells_q[i].writer - restore_cut_i) > 0;
    assign repair_top   = restore_checkpoint_i.count != '0 && restore_checkpoint_i.sp == sp_t'(i);
    assign invalidate   = !cells_q[i].committed && lost_writer && !becomes_safe;
    assign confirm      = cells_q[i].valid && becomes_safe;
    assign write_top    = accept_i && push && next_sp == sp_t'(i);

    // Only the checkpointed top can be repaired after an overwrite.
    // Discard younger speculative writers in the remaining cells.
    always_ff @(posedge clk_i or negedge rst_ni) begin : cell_update
      if (!rst_ni) begin
        cells_q[i].valid <= 1'b0;
      end else if (restore_i && repair_top) begin
        cells_q[i] <= restored_top;
      end else if (restore_i && invalidate) begin
        cells_q[i].valid <= 1'b0;
      end else if (!restore_i && write_top) begin
        cells_q[i] <= next_top;
      end else if (confirm) begin
        cells_q[i].committed <= 1'b1;
      end
    end
  end
endmodule
