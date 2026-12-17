// Copyright 2024 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
`include "len5_typedef.svh"

// Predecode the returned bundle and select its first reachable exit.
// Redirect only when the successor differs from the path taken by fetch.
module fetch_prediction_unit #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.LEN5_MULTIPLE_ISSUES,
  localparam type targets_t = `LEN5_FETCH_TARGETS_T(Len5Cfg),
  localparam type steering_t = `LEN5_FETCH_STEERING_T(Len5Cfg, targets_t),
  localparam type cfi_id_t = `LEN5_CFI_ID_T(Len5Cfg),
  localparam type checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg)
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // Returned instructions and direction predictions
  input logic                                              instr_valid_i,
  input logic                                              issue_ready_i,
  input len5_pkg::instr_t             [         Width-1:0] instr_i,
  input logic                         [         Width-1:0] valid_instr_i,
  input logic                         [         Width-1:0] except_raised_i,
  input logic                         [len5_pkg::XLEN-1:0] bundle_pc_i,
  input steering_t                                         steering_i,
  input logic                         [         Width-1:0] dir_valid_i,
  input logic                         [         Width-1:0] dir_taken_i,

  // RAS recovery
  input  cfi_id_t     action_id_i,
  input  cfi_id_t     safe_frontier_i,
  input  logic        restore_ras_i,
  input  cfi_id_t     restore_cut_i,
  input  checkpoint_t restore_ras_checkpoint_i,
  output checkpoint_t ras_checkpoint_o,

  // Delivered prefix and PC correction
  output logic                   [          Width-1:0] valid_instr_o,
  output logic                   [          Width-1:0] taken_o,
  output fetch_pkg::aligned_pc_t                       indirect_target_o,
  output logic                   [$clog2(Width+1)-1:0] history_count_o,
  output logic                                         history_taken_o,
  output logic                                         redirect_valid_o,
  output logic                                         discard_younger_o,
  output logic                   [ len5_pkg::XLEN-1:0] redirect_pc_o
);

  import len5_pkg::*;
  import fetch_pkg::*;

  // Include the carry from the slot and the full decoded J displacement.
  localparam int unsigned SlotWidth   = Width > 1 ? $clog2(Width) : 1;
  localparam int unsigned ShortBits   = $bits(short_offset_t);
  localparam int unsigned FirstBits   = (ShortBits > SlotWidth ? ShortBits : SlotWidth) + 1;
  localparam int unsigned JumpBits    = J_IMM + 1 - ILEN_BIT_SUFF;
  localparam int unsigned CompareBits = FirstBits > JumpBits + 1 ? FirstBits : JumpBits + 1;

  typedef logic [SlotWidth-1:0] slot_t;
  typedef logic [XLEN-1:0] addr_t;
  typedef logic [$clog2(Width+1)-1:0] history_count_t;
  typedef logic signed [FirstBits-1:0] first_position_t;
  typedef logic signed [CompareBits-1:0] position_t;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  // Exit selection
  // --------------
  cfi_kind_t [Width-1:0] kind;
  logic      [Width-1:0] branch_mask, exit_candidate;
  slot_t                 selected_slot;
  instr_t                selected_instr;
  cfi_kind_t             selected_kind;
  addr_t                 selected_pc, displacement;
  logic                  selected, direct, indirect, bad_target, final_taken;

  // Cached targets
  // --------------
  targets_t      targets;
  addr_t         first_pc, wide_target;
  short_offset_t cached_offset;
  logic          first_short, first_hit, alternate_hit;
  logic          cached_hit, cached_full, use_wide_offset;

  // Return address stack
  // --------------------
  addr_t ras_top, ras_target;
  logic  return_hint, ras_hit, use_ras;

  // Target generation and comparison
  // --------------------------------
  addr_t           add_base, add_offset, target_sum;
  addr_t           full_target, candidate_target;
  first_position_t first_position;
  position_t       candidate_position;
  logic            use_full_target, changed;

  // -----------------
  // BUNDLE PREDICTION
  // -----------------

  // Instruction predecode
  // ---------------------
  // Keep the early direction until the direction predictor is ready.
  for (genvar i = 0; i < Width; i++) begin : gen_predecode
    cfi_kind_t decoded_kind;
    logic      jump, branch_taken;

    always_comb begin : decode_cfi
      casez (instr_i[i].raw)
        instr_pkg::BEQ, instr_pkg::BNE, instr_pkg::BLT, instr_pkg::BGE,
        instr_pkg::BLTU, instr_pkg::BGEU: decoded_kind = CF_BRANCH;
        instr_pkg::JAL:  decoded_kind = CF_JAL;
        instr_pkg::JALR: decoded_kind = CF_JALR;
        default:         decoded_kind = CF_NONE;
      endcase
    end

    assign kind[i]           = except_raised_i[i] ? CF_NONE : decoded_kind;
    assign branch_mask[i]    = kind[i] == CF_BRANCH;
    assign jump              = kind[i] inside {CF_JAL, CF_JALR};
    assign branch_taken      = branch_mask[i] && (dir_valid_i[i] ? dir_taken_i[i] : steering_i.branch_taken[i]);
    assign exit_candidate[i] = valid_instr_i[i] && (except_raised_i[i] || jump || branch_taken);
  end

  // First exit in program order
  // ---------------------------
  // A fault or a jump ends the bundle even when it supplies no target.
  prio_enc #(
    .N  (Width),
    .INV(1'b1)
  ) u_final_exit (
    .lines_i(exit_candidate),
    .enc_o  (selected_slot),
    .valid_o(selected)
  );

  assign selected_instr = instr_i[selected_slot];
  assign selected_kind  = kind[selected_slot];
  assign selected_pc    = bundle_pc_i | (addr_t'(selected_slot) << ILEN_BIT_SUFF);
  assign direct         = selected && selected_kind inside {CF_BRANCH, CF_JAL};
  assign indirect       = selected && selected_kind == CF_JALR;

  // Target displacement
  // -------------------
  // Both direct targets have an implicit low zero in the immediate.
  always_comb begin : immediate_mux
    case (selected_kind)
      CF_BRANCH: displacement = XLEN'(signed'({
        selected_instr.b.imm12, selected_instr.b.imm11, selected_instr.b.imm10, selected_instr.b.imm4, 1'b0
      }));
      CF_JAL: displacement = XLEN'(signed'({
        selected_instr.j.imm20, selected_instr.j.imm19, selected_instr.j.imm11, selected_instr.j.imm10, 1'b0
      }));
      default: displacement = '0;
    endcase
  end

  // The instruction PC is aligned, so only the displacement matters.
  assign bad_target = |displacement[ILEN_BIT_SUFF-1:0];

  // Delivered instructions
  // ----------------------
  // Keep the selected instruction and discard only the younger lanes.
  assign valid_instr_o[0] = valid_instr_i[0];

  for (genvar i = 1; i < Width; i++) begin : gen_valid
    assign valid_instr_o[i] = valid_instr_i[i] && (!selected || slot_t'(i) <= selected_slot);
  end

  for (genvar i = 0; i < Width; i++) begin : gen_taken
    assign taken_o[i] = final_taken && selected_slot == slot_t'(i);
  end

  // ----------------
  // INDIRECT TARGETS
  // ----------------

  // Cached JALR target
  // ------------------
  // The alternate can correct the target of the same JALR.
  // Otherwise reuse the followed target only for its original slot.
  assign targets       = steering_i.targets;
  assign first_short   = targets.format inside {FIRST_SHORT_ALT_FULL, FIRST_SHORT_ALT_SHORT};
  assign first_hit     = steering_i.first_taken && steering_i.first_indirect && selected_slot == steering_i.first_slot;
  assign alternate_hit = targets.format != FIRST_FULL_NO_ALT && selected_slot == targets.alternate_slot;
  assign cached_hit    = indirect && (alternate_hit || first_hit);
  assign cached_full   = alternate_hit ? targets.format == FIRST_SHORT_ALT_FULL : !first_short;

  // When both targets are short, the alternate occupies the low bits
  // of the wide field. All other short offsets use the short field.
  assign use_wide_offset = alternate_hit && targets.format == FIRST_SHORT_ALT_SHORT;
  assign cached_offset   = use_wide_offset ? targets.wide_data[ShortBits-1:0] : targets.short_data;
  assign wide_target     = {targets.wide_data, {ILEN_BIT_SUFF{1'b0}}};

  // Return address stack
  // --------------------
  if (Len5Cfg.BP.RAS_EN) begin : gen_ras
    localparam logic [REG_IDX_LEN-1:0] LINK_REG          = 5'd1;
    localparam logic [REG_IDX_LEN-1:0] ALT_LINK_REG      = 5'd5;
    localparam logic [REG_IDX_LEN-1:0] RAS_LINK_REGS [2] = '{LINK_REG, ALT_LINK_REG};

    ras_action_t selected_action, action;
    logic        rd_link, rs1_link;
    logic        push, pop, accept;

    assign rd_link  = selected_instr.i.rd inside {RAS_LINK_REGS};
    assign rs1_link = selected_instr.i.rs1 inside {RAS_LINK_REGS};

    // A JALR with two different link registers pops before pushing.
    // Using the same link register for both operands only pushes.
    always_comb begin : decode_ras_action
      push = selected_kind inside {CF_JAL, CF_JALR} && rd_link;
      pop  = selected_kind == CF_JALR && rs1_link && (!push || selected_instr.i.rd != selected_instr.i.rs1);

      selected_action = ras_action_t'({pop, push});
    end

    assign return_hint = indirect && selected_action inside {RAS_POP, RAS_POP_PUSH};

    // A JALR can update the stack even on a target miss. A misaligned
    // direct jump must leave the stack untouched.
    assign action = selected && !(direct && bad_target) ? selected_action : RAS_NONE;
    assign accept = rst_ni && !flush_i && instr_valid_i && issue_ready_i && action != RAS_NONE;

    bp_ras #(
      .Len5Cfg(Len5Cfg)
    ) u_ras (
      .clk_i               (clk_i),
      .rst_ni              (rst_ni),
      .accept_i            (accept),
      .action_i            (action),
      .action_id_i         (action_id_i),
      .link_i              (selected_pc + addr_t'(ILEN_BYTE)),
      .valid_o             (ras_hit),
      .top_o               (ras_top),
      .checkpoint_o        (ras_checkpoint_o),
      .safe_frontier_i     (safe_frontier_i),
      .restore_i           (restore_ras_i),
      .restore_cut_i       (restore_cut_i),
      .restore_checkpoint_i(restore_ras_checkpoint_i)
    );
  end else begin : gen_no_ras
    logic unused_ras;

    assign unused_ras = ^{clk_i, action_id_i, safe_frontier_i, restore_ras_i,
        restore_cut_i, restore_ras_checkpoint_i};

    assign return_hint      = 1'b0;
    assign ras_hit          = 1'b0;
    assign ras_top          = '0;
    assign ras_checkpoint_o = '0;
  end

  // Return target
  // -------------
  // Only a zero-offset JALR can use the saved link directly.
  // Other returns still pop the stack and use the cached target on a hit.
  assign ras_target = ras_top & ~addr_t'(1);
  assign use_ras    = return_hint && ras_hit && selected_instr.i.imm11 == '0 &&
                      !(|ras_target[ILEN_BIT_SUFF-1:0]);

  // -----------------
  // TARGET GENERATION
  // -----------------

  // Target selection
  // ----------------
  assign final_taken     = (direct && !bad_target) || use_ras || cached_hit;
  assign use_full_target = use_ras || (cached_hit && cached_full);
  assign full_target     = use_ras ? ras_target : wide_target;

  // Target adder
  // ------------
  // A full target bypasses the adder. In that case the adder can
  // reconstruct the short target already followed by fetch.
  assign first_pc = bundle_pc_i | (addr_t'(steering_i.first_slot) << ILEN_BIT_SUFF);

  always_comb begin : target_operands
    add_base = selected ? selected_pc : bundle_pc_i;

    if (use_full_target) begin
      add_base   = first_pc;
      add_offset = addr_t'($signed({targets.short_data, {ILEN_BIT_SUFF{1'b0}}}));
    end else if (final_taken && direct) begin
      add_offset = displacement;
    end else if (final_taken) begin
      add_offset = addr_t'($signed({cached_offset, {ILEN_BIT_SUFF{1'b0}}}));
    end else begin
      // Resume after the selected instruction or after the whole bundle.
      add_offset = selected ? addr_t'(ILEN_BYTE) : addr_t'(Width * ILEN_BYTE);
    end
  end

  assign target_sum        = add_base + add_offset;
  assign candidate_target  = use_full_target ? full_target : target_sum;
  assign indirect_target_o = final_taken && indirect ? candidate_target[XLEN-1:ILEN_BIT_SUFF] : '0;

  // Successor comparison
  // --------------------
  // Different exits can reach the same address. Compare signed word
  // positions from the bundle base when both targets are relative.
  assign first_position     = first_position_t'(steering_i.first_slot) +
                              first_position_t'($signed(targets.short_data));
  assign candidate_position = (selected ? position_t'(selected_slot) : '0) +
                              position_t'($signed(add_offset[XLEN-1:ILEN_BIT_SUFF]));

  always_comb begin : compare_successors
    if (!first_short) changed = candidate_target != wide_target;
    else if (use_full_target) changed = candidate_target != target_sum;
    else changed = candidate_position != position_t'(first_position);
  end

  // ----------------
  // FETCH CORRECTION
  // ----------------

  // History update and redirect
  // ---------------------------
  // Only conditional branches in the delivered prefix advance history.
  assign history_count_o = history_count_t'($countones(branch_mask & valid_instr_o));
  assign history_taken_o = final_taken && selected_kind == CF_BRANCH;

  // Hold the correction while issue stalls. Discard younger requests
  // and update the RAS only when the bundle is accepted.
  assign redirect_valid_o  = rst_ni && !flush_i && instr_valid_i && changed;
  assign discard_younger_o = redirect_valid_o && issue_ready_i;
  assign redirect_pc_o     = candidate_target;

  // ---------------------
  // PREDICTION STATISTICS
  // ---------------------
`ifndef SYNTHESIS
  bit bp_stats;
  longint unsigned advanced_overrides, early_direct_corrections;
  longint unsigned hinted_returns, ras_uses, ras_fallback;
  logic [Width-1:0] direction_changed;

  initial bp_stats = $test$plusargs("bp_stats");

  for (genvar lane = 0; lane < Width; lane++) begin : gen_stats_direction
    assign direction_changed[lane] = valid_instr_o[lane] && branch_mask[lane] &&
        dir_valid_i[lane] && dir_taken_i[lane] != steering_i.branch_taken[lane];
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      advanced_overrides       <= 0;
      early_direct_corrections <= 0;
      hinted_returns           <= 0;
      ras_uses                 <= 0;
      ras_fallback             <= 0;
    end else if (bp_stats && instr_valid_i && issue_ready_i && !flush_i) begin
      advanced_overrides       <= advanced_overrides + 64'($countones(direction_changed));
      early_direct_corrections <= early_direct_corrections + 64'(selected_kind == CF_JAL && discard_younger_o);
      hinted_returns           <= hinted_returns + 64'(return_hint);
      ras_uses                 <= ras_uses + 64'(use_ras);
      ras_fallback             <= ras_fallback + 64'(return_hint && !use_ras);
    end
  end

  final
    if (bp_stats)
      $display(
          "BP_PREDECODE advanced_overrides=%0d direct_corrections=%0d returns=%0d ras_uses=%0d ras_fallback=%0d",
          advanced_overrides,
          early_direct_corrections,
          hinted_returns,
          ras_uses,
          ras_fallback
      );
`endif

endmodule
