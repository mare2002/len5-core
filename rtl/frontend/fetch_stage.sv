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
// File: fetch_stage.sv
// Author: Marco Andorno
// Date: 07/10/2019

module fetch_stage #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type fetch_pred_t = `LEN5_FETCH_PRED_T(Len5Cfg),
  localparam type bp_meta_t = `LEN5_BP_META_T(Len5Cfg),
  localparam type ras_checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg),
  localparam type history_ptr_t = `LEN5_BP_PTR_T(Len5Cfg),
  localparam type history_resolve_t = `LEN5_BP_RESOLVE_T(Len5Cfg),
  localparam type cfi_id_t = `LEN5_CFI_ID_T(Len5Cfg)
) (
  input  logic                         clk_i,
  input  logic                         rst_ni,
  input  logic                         flush_i,
  input  logic                         cfi_restart_i,
  input  cfi_id_t                      cfi_cut_i,
  input  fetch_pkg::compact_training_t target_train_i,
  input  logic                         l1_train_valid_i,
  input  bp_meta_t                     bp_train_meta_i,
  input  logic                         bp_dir_train_valid_i,
  output logic                         bp_dir_train_ready_o,
  input  history_ptr_t                 restore_history_ptr_i,
  input  history_resolve_t             history_resolve_i,
  input  history_ptr_t                 bp_train_history_ptr_i,
  input  cfi_id_t                      safe_frontier_i,
  input  ras_checkpoint_t              restore_ras_checkpoint_i,

  // From/to memory
  input logic instr_valid_i,
  input logic instr_ready_i,
  output logic instr_ready_o,
  output logic instr_valid_o,
  output logic instr_we_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][len5_pkg::ILEN-1:0] instr_rdata_i,
  output logic [len5_pkg::ALEN-1:0] instr_addr_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_raised_i,
  input fetch_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_code_i,

  // From/to instruction decode
  input  logic                                                       issue_ready_i,
  output logic                                                       issue_valid_o,
  output logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_valid_instr_o,
  output len5_pkg::instr_t        [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_instr_o,
  output fetch_pred_t                                                issue_pred_o,
  output cfi_id_t                                                    issue_cfi_base_o,
  output ras_checkpoint_t                                            issue_ras_checkpoint_o,
  output bp_meta_t                [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_bp_meta_o,
  output history_ptr_t                                               issue_history_ptr_o,
  output logic                    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_except_raised_o,
  output fetch_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_except_code_o,

  // From branch unit
  output logic                   bu_pcgen_ready_o,
  input  logic                   bu_pcgen_valid_i,
  input  fetch_pkg::resolution_t bu_res_i,

  // From commit unit
  input logic                      comm_except_raised_i,
  input logic [len5_pkg::ALEN-1:0] comm_except_pc_i
);

  import len5_pkg::ALEN;
  import len5_pkg::instr_t;
  import fetch_pkg::*;
  import len5_config_pkg::*;

  localparam int unsigned FetchWidth = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  localparam bit HasDirection = Len5Cfg.BP.DIR_PRED != BP_OFF;
  localparam int unsigned SlotBits = FetchWidth > 1 ? $clog2(FetchWidth) : 1;
  localparam int unsigned BundleBytes = len5_pkg::ILEN_BYTE * FetchWidth;

  typedef logic [SlotBits-1:0] slot_t;
  typedef `LEN5_FETCH_TARGETS_T(Len5Cfg) targets_t;
  typedef `LEN5_FETCH_STEERING_T(Len5Cfg, targets_t) steering_t;
  typedef `LEN5_MEM_IF_ANS_REG_T(Len5Cfg, steering_t) answer_t;
  typedef logic [$clog2(FetchWidth+1)-1:0] history_count_t;

  localparam int unsigned WordBits = $bits(short_offset_t);
  localparam int unsigned PositionBits = (WordBits > SlotBits ? WordBits : SlotBits) + 1;

  typedef logic signed [PositionBits-1:0] position_t;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  // Current program counter
  // -----------------------
  logic         [                        ALEN-1:0] curr_pc;
  short_prediction_t [FetchWidth-1:0] l0_pred;
  logic [ALEN-1:0] bundle_pc;

  // Memory interface <--> PC generator
  // ----------------------------------
  logic                                            memif_pcgen_ready;
  logic                                            pcgen_memif_valid;

  // Memory interface <--> issue stage
  // ---------------------------------
  logic                                            issue_valid;

  // Late fetch prediction
  // ---------------------
  instr_t       [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetched_instr;
  logic                                            predecode_redirect_valid;
  logic                                            predecode_discard_younger;
  logic         [                        ALEN-1:0] predecode_redirect_pc;

  // Active fetch slots
  // ------------------
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] gen_valid_mem;

  // L0 prediction to PC generator
  // -----------------------------
  logic l0_next_taken;
  slot_t          l0_slot;
  logic [ALEN-1:0] l0_pc, l0_offset;

  assign l0_pc     = bundle_pc | (ALEN'(l0_slot) << len5_pkg::ILEN_BIT_SUFF);
  assign l0_offset = ALEN'($signed({l0_pred[l0_slot].offset, 2'b00}));

  // Returned bundle eligibility
  // ---------------------------
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] mem_valid_early;

  // Final delivery and prediction
  // -----------------------------
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] early_valid_mixer;
  logic [FetchWidth-1:0] early_taken_mixer;

  // Memory interface to instruction mixer
  // -------------------------------------
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_except_raised_mixer;
  except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_except_code_mixer;

  // Compacted lanes to output spill
  // -------------------------------
  logic [FetchWidth-1:0] mixer_taken_spill;
  slot_t first_slot;
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] mixer_except_raised_spill;
  except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] mixer_except_code_spill;
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] mixer_valid_instr_spill;
  instr_t       [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] mixer_instr_spill;

  // Delivery backpressure
  // ---------------------
  logic                                            spill_ready, bundle_accepted;

  // Output spill payload
  // --------------------
  typedef struct packed {
    cfi_id_t cfi_base;
    ras_checkpoint_t ras_checkpoint;
    bp_meta_t [FetchWidth-1:0] bp_meta;
    history_ptr_t history_ptr;
    fetch_pred_t pred;
    logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] valid_instr;
    instr_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr;
    logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_raised;
    except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_code;
  } fetch_stage_output_t;

  fetch_stage_output_t mixer_spill, spill_issue;
  cfi_id_t next_cfi_q, ras_action_id;

  assign bundle_pc       = curr_pc & ~ALEN'(BundleBytes - 1);
  // The output spill lowers ready during a frontend flush.
  assign bundle_accepted = issue_valid && spill_ready;

  // ----------------
  // EARLY PREDICTION
  // ----------------

  // L0 prediction
  // -------------
  if (Len5Cfg.BP.L0_EN) begin : gen_l0
    bp_l0 #(
      .Width  (Len5Cfg.LEN5_MULTIPLE_ISSUES),
      .Ways   (Len5Cfg.BP.L0_ENTRIES),
      .TagBits(Len5Cfg.BP.L0_TAG_BITS)
    ) u_l0 (
      .clk_i       (clk_i),
      .rst_ni      (rst_ni),
      .lookup_tag_i(curr_pc[$clog2(BundleBytes)+:Len5Cfg.BP.L0_TAG_BITS]),
      .active_i    (gen_valid_mem),
      .prediction_o(l0_pred),
      .next_taken_o(l0_next_taken),
      .next_slot_o (l0_slot),
      .train_i     (target_train_i)
    );
  end else begin : gen_no_l0
    logic unused_training;

    assign unused_training = ^target_train_i;
    assign l0_pred         = '0;
    assign l0_next_taken   = 1'b0;
    assign l0_slot         = '0;
  end

  // L1 lookup and response
  // ----------------------
  steering_t                                    steering;
  aligned_pc_t fetch_target;
  logic head_reply, predecode_reply, l1_redirect;

  assign predecode_reply = !HasDirection && Len5Cfg.FETCH_ANS_SPILL_SKIP && head_reply;

  logic                   [FetchWidth-1:0]      l1_snapshot_valid;
  logic                   [FetchWidth-1:0][1:0] l1_counter;
  `LEN5_L1_WAY_T(Len5Cfg)                       l1_way;
  logic l1_reply;
  logic [ALEN-1:0] l1_pc, l1_offset;

  if (Len5Cfg.BP.L1_EN) begin : gen_l1
    logic lookup;
    logic [ALEN-1:0] lookup_pc_q;
    position_t followed_position_q, l0_position, l1_position;
    fetch_pkg::compact_training_t training;
    short_prediction_t [FetchWidth-1:0] l1_pred, prior_q, delayed_pred;
    logic [FetchWidth-1:0] active_slots, eligible, extended;
    slot_t l0_slot_q, followed_slot;
    logic l0_taken_q, followed_taken;
    short_prediction_t followed_pred;
    aligned_pc_t extended_target, followed_target;
    logic [ALEN-1:0] reply_base, selected_pc;
    logic selected, use_extended, successor_changed;
    slot_t selected_slot;

    assign lookup = pcgen_memif_valid && memif_pcgen_ready;

    // Word positions are relative to the same aligned bundle, even on an interior start.
    assign l0_position = l0_next_taken ?
        position_t'(l0_slot) + position_t'($signed(l0_pred[l0_slot].offset)) : position_t'(FetchWidth);

    always_comb begin
      training       = target_train_i;
      training.valid = l1_train_valid_i;
    end

    bp_l1 #(
      .Width   (FetchWidth),
      .Sets    (Len5Cfg.BP.L1_SETS),
      .Ways    (Len5Cfg.BP.L1_WAYS),
      .TagBits (Len5Cfg.BP.L1_TAG_BITS),
      .Extended(Len5Cfg.BP.EBTB_ENTRIES)
    ) u_l1 (
      .clk_i                (clk_i),
      .rst_ni               (rst_ni),
      .lookup_i             (lookup),
      .lookup_pc_i          (curr_pc),
      .prediction_o         (l1_pred),
      .extended_o           (extended),
      .extended_target_o    (extended_target),
      .train_i              (training),
      .way_o                (l1_way),
      .counters_o           (l1_counter),
      .saved_way_i          (bp_train_meta_i.l1_way),
      .saved_counter_valid_i(bp_train_meta_i.l1_valid),
      .saved_counter_i      (bp_train_meta_i.l1_counter)
    );

    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) l1_reply <= 1'b0;
      else l1_reply <= lookup;
    end

    always_ff @(posedge clk_i) begin
      if (lookup) begin
        lookup_pc_q <= curr_pc;
        prior_q     <= l0_pred;
        l0_slot_q   <= l0_slot;
        l0_taken_q  <= l0_next_taken;
        followed_position_q <= l0_position;
      end
    end

    // L0 and L1 exit selection
    // ------------------------
    assign active_slots[FetchWidth-1] = 1'b1;

    if (FetchWidth > 1) begin : gen_reply_slots
      slot_t start_slot;

      assign start_slot = lookup_pc_q[len5_pkg::ILEN_BIT_SUFF+:SlotBits];

      for (genvar i = 0; i < FetchWidth - 1; i++) begin : gen_slot
        assign active_slots[i] = start_slot <= slot_t'(i);
      end
    end

    for (genvar i = 0; i < FetchWidth; i++) begin : gen_override
      assign delayed_pred[i]      = l1_pred[i].hit ? l1_pred[i] : prior_q[i];
      assign eligible[i]          = active_slots[i] && delayed_pred[i].taken;
      assign l1_snapshot_valid[i] = l1_pred[i].hit && l1_pred[i].kind == CF_BRANCH;
    end

    prio_enc #(
      .N  (FetchWidth),
      .INV(1'b1)
    ) u_l1_selection (
      .lines_i(eligible),
      .enc_o  (selected_slot),
      .valid_o(selected)
    );

    // Successor correction
    // --------------------
    assign reply_base = lookup_pc_q & ~ALEN'(BundleBytes - 1);
    assign selected_pc = reply_base | (ALEN'(selected_slot) << len5_pkg::ILEN_BIT_SUFF);
    assign use_extended = selected && extended[selected_slot];
    assign l1_position = selected ?
        position_t'(selected_slot) + position_t'($signed(delayed_pred[selected_slot].offset)) :
        position_t'(FetchWidth);

    // The PC already holds the successor of a live lookup on its reply cycle.
    // When this reply bypasses straight to predecode, fetch still follows L0.
    // Predecode has the newer L1 candidate and decides the redirect itself.
    assign successor_changed = use_extended ? {extended_target, 2'b00} != curr_pc :
                                              l1_position != followed_position_q;
    assign l1_redirect = l1_reply && !flush_i && !predecode_reply && successor_changed;

    // Followed target and alternate
    // -----------------------------
    assign followed_taken  = l1_redirect ? selected : l0_taken_q;
    assign followed_slot   = l1_redirect ? selected_slot : l0_slot_q;
    assign followed_pred   = l1_redirect ? delayed_pred[selected_slot] : prior_q[l0_slot_q];
    assign followed_target = l1_redirect ? fetch_target : curr_pc[ALEN-1:len5_pkg::ILEN_BIT_SUFF];

    fetch_target_encoder #(.Len5Cfg(Len5Cfg)) u_targets (
      .active_i         (active_slots),
      .primary_i        (delayed_pred),
      .l0_i             (prior_q),
      .extended_i       (extended),
      .extended_target_i(extended_target),
      .first_taken_i    (followed_taken),
      .first_slot_i     (followed_slot),
      .first_pred_i     (followed_pred),
      .first_extended_i (l1_redirect && use_extended),
      .followed_i       (followed_target),
      .steering_o       (steering)
    );

    always_comb begin : l1_target_operands
      if (use_extended) begin
        l1_pc     = {extended_target, 2'b00};
        l1_offset = '0;
      end else if (selected) begin
        l1_pc     = selected_pc;
        l1_offset = ALEN'($signed({delayed_pred[selected_slot].offset, 2'b00}));
      end else begin
        l1_pc     = reply_base;
        l1_offset = ALEN'(BundleBytes);
      end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk_i) disable iff (!rst_ni)
        l1_reply |-> $onehot0(extended));

    // Compare against independently reconstructed RV64 addresses, including wraparound.
    logic [ALEN-1:0] expected_target;

    assign expected_target = !selected ? reply_base + ALEN'(BundleBytes) :
        use_extended ? {extended_target, 2'b00} :
        selected_pc + ALEN'($signed({delayed_pred[selected_slot].offset, 2'b00}));

    assert property (@(posedge clk_i) disable iff (!rst_ni)
        l1_reply && !flush_i && !predecode_discard_younger && !predecode_reply |->
        l1_redirect == (expected_target != curr_pc));
`endif
  end else begin : gen_no_l1
    logic unused_l1_train_valid, unused_l1_training;

    assign unused_l1_train_valid = l1_train_valid_i;
    assign l1_redirect = 1'b0;

    fetch_target_encoder #(.Len5Cfg(Len5Cfg)) u_targets (
      .active_i         (gen_valid_mem),
      .primary_i        (l0_pred),
      .l0_i             ('0),
      .extended_i       ('0),
      .extended_target_i('0),
      .first_taken_i    (l0_next_taken),
      .first_slot_i     (l0_slot),
      .first_pred_i     (l0_pred[l0_slot]),
      .first_extended_i (1'b0),
      .followed_i       (fetch_target),
      .steering_o       (steering)
    );

    assign l1_snapshot_valid = '0;
    assign l1_counter = '0;
    assign l1_way = '0;
    assign unused_l1_training = ^{bp_train_meta_i.l1_way, bp_train_meta_i.l1_valid,
        bp_train_meta_i.l1_counter};
    assign l1_reply = 1'b0;
    assign l1_pc = '0;
    assign l1_offset = '0;
  end

  // ------------
  // PC GENERATOR
  // ------------
  pc_gen #(
    .Len5Cfg(Len5Cfg)
  ) u_pc_gen (
    .clk_i               (clk_i),
    .rst_ni              (rst_ni),
    .comm_except_raised_i(comm_except_raised_i),
    .comm_except_pc_i    (comm_except_pc_i),
    .bu_res_valid_i      (bu_pcgen_valid_i),
    .bu_res_i            (bu_res_i),
    .l0_taken_i          (l0_next_taken),
    .l0_pc_i             (l0_pc),
    .l0_offset_i         (l0_offset),
    .l1_redirect_i       (l1_redirect),
    .l1_pc_i             (l1_pc),
    .l1_offset_i         (l1_offset),
    .predecode_redirect_i(predecode_redirect_valid),
    .predecode_pc_i      (predecode_redirect_pc),
    .mem_ready_i         (memif_pcgen_ready),
    .fetch_target_o      (fetch_target),
    .valid_o             (pcgen_memif_valid),
    .bu_ready_o          (bu_pcgen_ready_o),
    .pc_o                (curr_pc)
  );

  // --------------------------------
  // DIRECTION PREDICTION AND HISTORY
  // --------------------------------
  answer_t raw, late;
  logic raw_valid, raw_ready;
  logic [FetchWidth-1:0] dir_valid, dir_taken;
  bp_meta_t       [FetchWidth-1:0] direction_meta;
  history_count_t                  history_count;
  logic                            history_taken;
  history_ptr_t                    late_history_ptr;

  if (HasDirection) begin : gen_late_direction
    target_training_t direction_training;

    localparam int unsigned Windows = Len5Cfg.BP.DIR_PRED == BP_TAGE ? Len5Cfg.BP.TAGE_N : 1;

    typedef `LEN5_BP_HISTORY_T(Len5Cfg) history_t;

    history_t restored_history, train_history;
    history_ptr_t                               lookup_ptr;
    logic         [Windows-1:0][FetchWidth-1:0] departing;
    logic lookup;

    // Direction training
    // ------------------
    assign direction_training = '{
            valid: bp_dir_train_valid_i,
            kind: target_train_i.kind,
            pc: target_train_i.pc,
            taken: target_train_i.taken,
            target: '0
        };

    // Prediction registers
    // --------------------
    // SRAM outputs and the returned instructions share this elastic boundary.
    assign raw_ready = (!issue_valid || spill_ready) && !predecode_discard_younger;
    assign lookup = raw_valid && raw_ready;

    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) issue_valid <= 1'b0;
      else if (flush_i || predecode_discard_younger) issue_valid <= 1'b0;
      else if (raw_ready) issue_valid <= raw_valid;
    end

    always_ff @(posedge clk_i) begin
      if (lookup) begin
        late             <= raw;
        late_history_ptr <= lookup_ptr;
      end
    end

    // Branch history
    // --------------
    bp_history_ring #(
      .Len5Cfg(Len5Cfg)
    ) u_history (
      .clk_i             (clk_i),
      .rst_ni            (rst_ni),
      .advance_i         (bundle_accepted),
      .count_i           (history_count),
      .taken_i           (history_taken),
      .restore_i         (cfi_restart_i),
      .restore_ptr_i     (restore_history_ptr_i),
      .resolve_i         (history_resolve_i.valid),
      .resolve_ptr_i     (history_resolve_i.ptr),
      .resolve_taken_i   (history_resolve_i.taken),
      .train_ptr_i       (bp_train_history_ptr_i),
      .lookup_ptr_o      (lookup_ptr),
      .restored_history_o(restored_history),
      .train_history_o   (train_history),
      .departing_o       (departing)
    );

    // Direction predictor
    // -------------------
    if (Len5Cfg.BP.DIR_PRED == BP_GSHARE) begin : gen_gshare
      bp_gshare #(
        .Len5Cfg(Len5Cfg)
      ) u_direction (
        .clk_i            (clk_i),
        .rst_ni           (rst_ni),
        .lookup_i         (lookup),
        .lookup_pc_i      (raw.bundle_pc),
        .departing_i      (departing),
        .train_history_i  (train_history),
        .advance_i        (bundle_accepted),
        .count_i          (history_count),
        .taken_i          (history_taken),
        .restore_i        (cfi_restart_i),
        .restore_history_i(restored_history),
        .meta_o           (direction_meta),
        .taken_o          (dir_taken),
        .train_valid_i    (bp_dir_train_valid_i),
        .train_ready_o    (bp_dir_train_ready_o),
        .train_meta_i     (bp_train_meta_i),
        .train_i          (direction_training)
      );
    end else begin : gen_tage
      bp_tage #(
        .Len5Cfg(Len5Cfg)
      ) u_direction (
        .clk_i            (clk_i),
        .rst_ni           (rst_ni),
        .lookup_i         (lookup),
        .lookup_pc_i      (raw.bundle_pc),
        .departing_i      (departing),
        .train_history_i  (train_history),
        .advance_i        (bundle_accepted),
        .count_i          (history_count),
        .taken_i          (history_taken),
        .restore_i        (cfi_restart_i),
        .restore_history_i(restored_history),
        .meta_o           (direction_meta),
        .taken_o          (dir_taken),
        .train_valid_i    (bp_dir_train_valid_i),
        .train_ready_o    (bp_dir_train_ready_o),
        .train_meta_i     (bp_train_meta_i),
        .train_i          (direction_training)
      );
    end
  end else begin : gen_no_late_direction
    logic unused_direction;

    assign unused_direction = ^{bp_dir_train_valid_i, bp_train_meta_i, restore_history_ptr_i,
        history_resolve_i, bp_train_history_ptr_i,
        history_count, history_taken};
    assign bp_dir_train_ready_o = 1'b0;
    assign direction_meta = '0;
    assign dir_taken = '0;
    assign late = raw;
    assign late_history_ptr = '0;
    assign raw_ready = spill_ready;
    assign issue_valid = raw_valid;
  end

  // --------------
  // FETCH RESPONSE
  // --------------

  // Returned bundle and prediction metadata
  // ---------------------------------------
  assign fetched_instr             = late.instr;
  assign mem_valid_early           = late.valid_instr;
  assign fetch_except_raised_mixer = late.except_raised;
  assign fetch_except_code_mixer   = late.except_code;

  bp_meta_t [FetchWidth-1:0] lane_meta;

  for (genvar lane = 0; lane < FetchWidth; lane++) begin : gen_prediction_metadata
    assign dir_valid[lane] = direction_meta[lane].dir_valid;

    always_comb begin
      lane_meta[lane] = direction_meta[lane];
      lane_meta[lane].l1_valid = late.l1_saved_valid[lane];
      lane_meta[lane].l1_counter = late.l1_saved_counter[lane];
      lane_meta[lane].l1_way = late.l1_saved_way;
    end

    if (FetchWidth > 1 && (HasDirection || Len5Cfg.BP.L1_EN)) begin : gen_bundle
      logic [$clog2(FetchWidth)-1:0] column;

      assign column                    = first_slot + slot_t'(lane);
      assign mixer_spill.bp_meta[lane] = lane_meta[column];
    end else begin : gen_scalar
      assign mixer_spill.bp_meta[lane] = lane_meta[lane];
    end
  end

  // Memory interface
  // ----------------
  fetch_mem_if #(
    .Len5Cfg     (Len5Cfg),
    .L1Enabled   (Len5Cfg.BP.L1_EN),
    .BypassAnswer(HasDirection || Len5Cfg.FETCH_ANS_SPILL_SKIP)
  ) u_mem_if (
    .clk_i                (clk_i),
    .rst_ni               (rst_ni),
    .flush_i              (flush_i),
    .discard_younger_i    (predecode_discard_younger),
    .delayed_valid_i      (l1_reply),
    .steering_i           (steering),
    .head_reply_o         (head_reply),
    .hold_prediction_i    (predecode_redirect_valid && !predecode_reply),
    .delayed_snapshot_valid_i(l1_snapshot_valid),
    .delayed_counter_i     (l1_counter),
    .delayed_way_i         (l1_way),
    .fetch_valid_i        (pcgen_memif_valid),
    .fetch_ready_o        (memif_pcgen_ready),
    .fetch_request_i      (curr_pc[ALEN-1:len5_pkg::ILEN_BIT_SUFF]),
    .issue_valid_o       (raw_valid),
    .issue_ready_i       (raw_ready),
    .issue_bundle_o      (raw),
    .instr_valid_i        (instr_valid_i),
    .instr_ready_i        (instr_ready_i),
    .instr_ready_o        (instr_ready_o),
    .instr_valid_o        (instr_valid_o),
    .instr_we_o           (instr_we_o),
    .instr_rdata_i        (instr_rdata_i),
    .instr_addr_o         (instr_addr_o),
    .instr_except_raised_i(instr_except_raised_i),
    .instr_except_code_i  (instr_except_code_i)
  );

  // Predecode and fetch correction
  // ------------------------------
  fetch_prediction_unit #(
    .Len5Cfg(Len5Cfg)
  ) u_fetch_prediction_unit (
    .clk_i                   (clk_i),
    .rst_ni                  (rst_ni),
    .flush_i                 (flush_i),
    .instr_valid_i           (issue_valid),
    .instr_i                 (fetched_instr),
    .issue_ready_i           (spill_ready),
    .valid_instr_i           (mem_valid_early),
    .valid_instr_o           (early_valid_mixer),
    .except_raised_i         (fetch_except_raised_mixer),
    .action_id_i             (ras_action_id),
    .safe_frontier_i         (safe_frontier_i),
    .restore_ras_i           (cfi_restart_i),
    .restore_cut_i           (cfi_cut_i),
    .restore_ras_checkpoint_i(restore_ras_checkpoint_i),
    .ras_checkpoint_o        (mixer_spill.ras_checkpoint),
    .bundle_pc_i             (late.bundle_pc),
    .steering_i              (late.steering),
    .dir_valid_i             (dir_valid),
    .dir_taken_i             (dir_taken),
    .history_count_o         (history_count),
    .history_taken_o         (history_taken),
    .taken_o                 (early_taken_mixer),
    .indirect_target_o       (mixer_spill.pred.indirect_target),
    .redirect_valid_o        (predecode_redirect_valid),
    .discard_younger_o       (predecode_discard_younger),
    .redirect_pc_o           (predecode_redirect_pc)
  );

  // --------------------
  // INSTRUCTION DELIVERY
  // --------------------

  // Active fetch slots
  // ------------------
  if (Len5Cfg.LEN5_MULTIPLE_ISSUES == 1) begin : gen_single_slot
    assign gen_valid_mem = '1;
  end else begin : gen_active_slots
    localparam int unsigned SlotWidth = Len5Cfg.LEN5_MULTIPLE_ISSUES_BITS;

    logic [SlotWidth-1:0] start_slot;

    assign start_slot = curr_pc[len5_pkg::ILEN_BIT_SUFF+:SlotWidth];
    assign gen_valid_mem[0] = start_slot == '0;
    assign gen_valid_mem[Len5Cfg.LEN5_MULTIPLE_ISSUES-1] = 1'b1;

    for (genvar i = 1; i < Len5Cfg.LEN5_MULTIPLE_ISSUES - 1; i++) begin : gen_slot
      assign gen_valid_mem[i] = start_slot <= SlotWidth'(i);
    end
  end

  // Instruction compaction
  // ----------------------
  instr_mixer #(
    .Len5Cfg(Len5Cfg)
  ) u_instr_mixer (
    .valid_i        (early_valid_mixer),
    .instructions_i (fetched_instr),
    .taken_i        (early_taken_mixer),
    .except_raised_i(fetch_except_raised_mixer),
    .except_code_i  (fetch_except_code_mixer),
    .valid_o        (mixer_valid_instr_spill),
    .instructions_o (mixer_instr_spill),
    .taken_o        (mixer_taken_spill),
    .except_raised_o(mixer_except_raised_spill),
    .except_code_o  (mixer_except_code_spill)
  );

  logic unused_first_valid;

  prio_enc #(
    .N  (FetchWidth),
    .INV(1'b1)
  ) u_first_delivered (
    .lines_i(early_valid_mixer),
    .enc_o  (first_slot),
    .valid_o(unused_first_valid)
  );

  // Control flow IDs
  // ----------------
  // Count before lane compaction, using the same physical instruction columns as predecode.
  logic           [FetchWidth-1:0] physical_cfi;
  history_count_t                  cfi_count;

  for (genvar i = 0; i < FetchWidth; i++) begin : gen_cfi
    always_comb begin : decode_cfi
      casez (fetched_instr[i].raw)
        instr_pkg::BEQ, instr_pkg::BNE, instr_pkg::BLT, instr_pkg::BGE,
        instr_pkg::BLTU, instr_pkg::BGEU, instr_pkg::JAL, instr_pkg::JALR:
          physical_cfi[i] = early_valid_mixer[i] && !fetch_except_raised_mixer[i];
        default: physical_cfi[i] = 1'b0;
      endcase
    end
  end

  assign cfi_count = history_count_t'($countones(physical_cfi));

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) next_cfi_q <= '0;
    else if (cfi_restart_i) next_cfi_q <= cfi_cut_i + 1'b1;
    else if (bundle_accepted)
      next_cfi_q <= next_cfi_q + cfi_id_t'(cfi_count);
  end

  // A RAS action ends delivery, so its rank is the last delivered CFI.
  assign ras_action_id = next_cfi_q + cfi_id_t'(cfi_count) - 1'b1;
  assign mixer_spill.cfi_base = next_cfi_q;
  assign issue_cfi_base_o = spill_issue.cfi_base;
  assign issue_ras_checkpoint_o = spill_issue.ras_checkpoint;
  assign issue_bp_meta_o = spill_issue.bp_meta;
  assign mixer_spill.history_ptr = late_history_ptr;
  assign issue_history_ptr_o = spill_issue.history_ptr;

  // Output spill register
  // ---------------------
  assign mixer_spill.valid_instr   = mixer_valid_instr_spill;
  assign mixer_spill.instr         = mixer_instr_spill;
  assign mixer_spill.pred.first_pc = late.bundle_pc | (ALEN'(first_slot) << len5_pkg::ILEN_BIT_SUFF);
  assign mixer_spill.pred.taken    = mixer_taken_spill;
  assign mixer_spill.except_raised = mixer_except_raised_spill;
  assign mixer_spill.except_code   = mixer_except_code_spill;

  // Isolate fetch acceptance from issue queue availability.
  spill_cell_flush #(
    .DATA_T(fetch_stage_output_t)
  ) u_out_reg (
    .clk_i  (clk_i),
    .rst_ni (rst_ni),
    .flush_i(flush_i),
    .valid_i(issue_valid),
    .ready_i(issue_ready_i),
    .valid_o(issue_valid_o),
    .ready_o(spill_ready),
    .data_i (mixer_spill),
    .data_o (spill_issue)
  );

  // Issue interface
  // ---------------
  assign issue_instr_o         = spill_issue.instr;
  assign issue_valid_instr_o   = spill_issue.valid_instr;
  assign issue_pred_o          = spill_issue.pred;
  assign issue_except_code_o   = spill_issue.except_code;
  assign issue_except_raised_o = spill_issue.except_raised;

  // -------------------------
  // ASSERTIONS AND STATISTICS
  // -------------------------
`ifndef SYNTHESIS
  // Check the CFI count against the compacted lanes consumed by decode.
  logic [FetchWidth-1:0] delivered_cfi;

  for (genvar lane = 0; lane < FetchWidth; lane++) begin : gen_check_cfi
    always_comb begin : decode_delivered_cfi
      casez (mixer_instr_spill[lane].raw)
        instr_pkg::BEQ, instr_pkg::BNE, instr_pkg::BLT, instr_pkg::BGE,
        instr_pkg::BLTU, instr_pkg::BGEU, instr_pkg::JAL, instr_pkg::JALR:
          delivered_cfi[lane] = mixer_valid_instr_spill[lane] && !mixer_except_raised_spill[lane];
        default: delivered_cfi[lane] = 1'b0;
      endcase
    end
  end

  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      issue_valid && spill_ready |-> $countones(delivered_cfi) == int'(cfi_count));

  bit bp_stats;
  longint unsigned lookups, l0_hits, l1_lookups, l1_hits, l1_overrides;
  longint unsigned late_bundles, late_corrections, lookup_wait_cycles;

  initial bp_stats = $test$plusargs("bp_stats");

  logic [FetchWidth-1:0] l0_active_hits;

  for (genvar lane = 0; lane < FetchWidth; lane++) begin : gen_stats_l0
    assign l0_active_hits[lane] = l0_pred[lane].hit && gen_valid_mem[lane];
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      lookups            <= 0;
      l0_hits            <= 0;
      l1_overrides       <= 0;
      late_bundles       <= 0;
      late_corrections   <= 0;
      lookup_wait_cycles <= 0;
    end else if (bp_stats) begin
      if (pcgen_memif_valid && memif_pcgen_ready) begin
        lookups <= lookups + 1;
        l0_hits <= l0_hits + 64'(|l0_active_hits);
      end

      l1_overrides <= l1_overrides + 64'(l1_redirect && !predecode_redirect_valid);
      late_bundles <= late_bundles + 64'(bundle_accepted);
      late_corrections <= late_corrections + 64'(predecode_discard_younger);
      lookup_wait_cycles <= lookup_wait_cycles + 64'(HasDirection &&
          !issue_valid && raw_valid && spill_ready);
    end
  end

  if (Len5Cfg.BP.L1_EN) begin : gen_stats_l1
    logic [FetchWidth-1:0] active_hits;

    for (genvar lane = 0; lane < FetchWidth; lane++) begin : gen_lane
      assign active_hits[lane] = gen_l1.active_slots[lane] && gen_l1.l1_pred[lane].hit;
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) begin
        l1_lookups <= 0;
        l1_hits    <= 0;
      end else if (bp_stats) begin
        l1_lookups <= l1_lookups + 64'(l1_reply);
        l1_hits    <= l1_hits + 64'(l1_reply && |active_hits);
      end
    end
  end else begin : gen_stats_no_l1
    assign l1_lookups = 0;
    assign l1_hits    = 0;
  end

  final
    if (bp_stats) begin
      $display(
          "BP_FRONTEND l0_lookups=%0d l0_hits=%0d l0_misses=%0d l1_lookups=%0d l1_hits=%0d l1_misses=%0d",
          Len5Cfg.BP.L0_EN ? lookups : 0, l0_hits, Len5Cfg.BP.L0_EN ? lookups - l0_hits : 0,
          l1_lookups, l1_hits, l1_lookups - l1_hits);
      $display(
          "BP_FRONTEND l1_overrides=%0d bundles=%0d final_redirects=%0d late_lookup_fill_cycles=%0d",
          l1_overrides, late_bundles, late_corrections, lookup_wait_cycles);
    end
`endif

endmodule
