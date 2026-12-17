// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

// Pack the successor already followed by fetch and one alternate JALR
// target for predecode. Either target can occupy the full address field.
module fetch_target_encoder #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.LEN5_MULTIPLE_ISSUES,
  localparam type slot_t = logic [(Width > 1 ? $clog2(Width) : 1)-1:0],
  localparam type targets_t = `LEN5_FETCH_TARGETS_T(Len5Cfg),
  localparam type steering_t = `LEN5_FETCH_STEERING_T(Len5Cfg, targets_t)
) (
  input  logic [Width-1:0]                         active_i,
  input  fetch_pkg::short_prediction_t [Width-1:0] primary_i,
  input  fetch_pkg::short_prediction_t [Width-1:0] l0_i,
  input  logic [Width-1:0]                         extended_i,
  input  fetch_pkg::aligned_pc_t                   extended_target_i,

  // Path followed after L0/L1 arbitration
  input  logic                                     first_taken_i,
  input  slot_t                                    first_slot_i,
  input  fetch_pkg::short_prediction_t             first_pred_i,
  input  logic                                     first_extended_i,
  input  fetch_pkg::aligned_pc_t                   followed_i,
  output steering_t                                steering_o
);

  import fetch_pkg::*;

  logic [Width-1:0] eligible, primary_jalr_hit;
  logic alternate_valid, alternate_full;
  slot_t alternate_slot;
  short_offset_t first_offset, alternate_offset;

  // -------------
  // FETCH TARGETS
  // -------------

  // Alternate target selection
  // --------------------------
  // Search the entry suffix before a conditional prediction cuts delivery.
  for (genvar i = 0; i < Width; i++) begin : gen_candidate
    logic primary_branch_hit, l0_branch_taken, l0_jalr_taken;

    assign primary_jalr_hit[i] = primary_i[i].hit && primary_i[i].kind == CF_JALR;
    assign primary_branch_hit  = primary_i[i].hit && primary_i[i].kind == CF_BRANCH;
    assign l0_jalr_taken       = l0_i[i].hit && l0_i[i].taken && l0_i[i].kind == CF_JALR;
    assign l0_branch_taken     = l0_i[i].hit && l0_i[i].taken && l0_i[i].kind == CF_BRANCH;

    // Fall back to L0 independently for each kind of prediction.
    assign eligible[i]                = active_i[i] && (primary_jalr_hit[i] ? primary_i[i].taken : l0_jalr_taken);
    assign steering_o.branch_taken[i] = primary_branch_hit ? primary_i[i].taken : l0_branch_taken;
  end

  prio_enc #(
    .N  (Width),
    .INV(1'b1)
  ) u_alternate (
    .lines_i(eligible),
    .enc_o  (alternate_slot),
    .valid_o(alternate_valid)
  );

  // A later prediction can correct the target of the same JALR.
  // Keep the alternate even when the two slots coincide.
  assign alternate_full   = primary_jalr_hit[alternate_slot] && extended_i[alternate_slot];
  assign alternate_offset = primary_jalr_hit[alternate_slot] ?
      primary_i[alternate_slot].offset : l0_i[alternate_slot].offset;

  // Target encoding
  // ---------------
  // For fall-through, slot zero makes the bundle base the offset origin.
  assign first_offset              = first_taken_i ? first_pred_i.offset : short_offset_t'(Width);
  assign steering_o.first_taken    = first_taken_i;
  assign steering_o.first_slot     = first_taken_i ? first_slot_i : '0;
  assign steering_o.first_indirect = first_taken_i && first_pred_i.hit &&
                                     first_pred_i.taken && first_pred_i.kind == CF_JALR;

  always_comb begin : pack_targets
    steering_o.targets = '{format: FIRST_FULL_NO_ALT, wide_data: followed_i, default: '0};

    // The packet has one full address field. Give the followed target priority.
    if (alternate_valid && !(first_extended_i && alternate_full)) begin
      steering_o.targets.alternate_slot = alternate_slot;

      if (alternate_full) begin
        steering_o.targets.format     = FIRST_SHORT_ALT_FULL;
        steering_o.targets.short_data = first_offset;
        steering_o.targets.wide_data  = extended_target_i;
      end else if (first_extended_i) begin
        steering_o.targets.format     = FIRST_FULL_ALT_SHORT;
        steering_o.targets.short_data = alternate_offset;
      end else begin
        // Two short targets share the packet. The alternate occupies
        // the low bits of the wide field.
        steering_o.targets.format     = FIRST_SHORT_ALT_SHORT;
        steering_o.targets.short_data = first_offset;
        steering_o.targets.wide_data  = aligned_pc_t'(alternate_offset);
      end
    end
  end
endmodule
