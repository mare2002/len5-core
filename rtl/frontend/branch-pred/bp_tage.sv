// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

// A bundle reads the BIM and all tagged tables in parallel. Each slot
// selects its own provider, alternate and possible allocation bank.
module bp_tage #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.LEN5_MULTIPLE_ISSUES,
  localparam type history_t = `LEN5_BP_HISTORY_T(Len5Cfg),
  localparam type count_t = logic [$clog2(Width+1)-1:0],
  localparam type meta_t = `LEN5_BP_META_T(Len5Cfg)
) (
  input  logic                                                           clk_i,
  input  logic                                                           rst_ni,

  // Prediction and speculative history
  input  logic                                                           lookup_i,
  input  logic                        [   len5_pkg::ALEN-1:0]            lookup_pc_i,
  input  logic                        [Len5Cfg.BP.TAGE_N-1:0][Width-1:0] departing_i,
  input  history_t                                                       train_history_i,
  input  logic                                                           advance_i,
  input  count_t                                                         count_i,
  input  logic                                                           taken_i,
  input  logic                                                           restore_i,
  input  history_t                                                       restore_history_i,
  output meta_t                       [            Width-1:0]            meta_o,
  output logic                        [            Width-1:0]            taken_o,

  // BTQ training
  input  logic                                                           train_valid_i,
  output logic                                                           train_ready_o,
  input  meta_t                                                          train_meta_i,
  input  fetch_pkg::target_training_t                                    train_i
);

  import len5_pkg::*;
  import len5_config_pkg::*;

  localparam int unsigned Banks       = Len5Cfg.BP.TAGE_N;
  localparam int unsigned BaseRows    = Len5Cfg.BP.DIR_ROWS;
  localparam int unsigned BaseBits    = Len5Cfg.BP.DIR_CTR_BITS;
  localparam int unsigned BundleShift = ILEN_BIT_SUFF + $clog2(Width);
  localparam tage_training_cfg_t Maximum = tage_training_geometry(
      Len5Cfg.BP.DIR_PRED, Banks, Len5Cfg.BP.TAGE_TABLES
  );

  typedef `LEN5_BP_TAGE_N_T(Len5Cfg) bank_idx_t;
  typedef logic [(Width > 1 ? $clog2(Width) : 1)-1:0] slot_t;
  typedef logic [(BaseRows > 1 ? $clog2(BaseRows) : 1)-1:0] base_row_t;
  typedef logic [Maximum.counter_bits-1:0] tagged_ctr_t;
  typedef logic [Maximum.useful_bits-1:0] tagged_useful_t;

  logic [Banks-1:0] random_mask, ready;
  logic [Banks-1:0] provider_update, allocate, clear_useful;
  logic base_valid, base_ready, train_fire, mispredicted;
  logic unused_metadata;

  logic [Width-1:0][Banks-1:0] hit, candidate, tagged_direction, weak_counter;
  tagged_ctr_t    [Width-1:0][   Banks-1:0] counter;
  tagged_useful_t [Width-1:0][   Banks-1:0] useful;
  logic           [Width-1:0][BaseBits-1:0] base_counter;

  assign unused_metadata = ^{train_meta_i.l1_valid, train_meta_i.l1_way, train_meta_i.l1_counter, train_meta_i.dir_valid,
      train_i.valid, train_i.kind, train_i.target};

  // ----------------
  // PREDICTOR TABLES
  // ----------------

  // Allocation mask
  // ---------------
  // Advance the allocation mask with the lookup so it is held with the
  // corresponding SRAM outputs during a stall.
  lfsr #(
    .LfsrWidth(8),
    .OutWidth (Banks),
    .CipherReg(1'b0)
  ) u_allocation_mask (
    .clk_i (clk_i),
    .rst_ni(rst_ni),
    .en_i  (lookup_i),
    .out_o (random_mask)
  );

  // Bimodal predictor
  // -----------------
  // All accepted training updates the BIM, including tagged hits.
  bp_direction_table #(
    .Rows        (BaseRows),
    .Columns     (Width),
    .CounterBits (BaseBits),
    .InitialState(Len5Cfg.BPU_INIT_C2B)
  ) u_base (
    .clk_i                (clk_i),
    .rst_ni               (rst_ni),
    .lookup_i             (lookup_i),
    .lookup_row_i         (BaseRows == 1 ? '0 : base_row_t'(lookup_pc_i >> BundleShift)),
    .prediction_valid_o   (base_valid),
    .prediction_counters_o(base_counter),
    .train_valid_i        (train_fire),
    .train_ready_o        (base_ready),
    .train_row_i          (BaseRows == 1 ? '0 : base_row_t'(train_i.pc >> BundleShift)),
    .train_slot_i         (Width == 1 ? '0 : slot_t'(train_i.pc >> ILEN_BIT_SUFF)),
    .train_counter_i      (train_meta_i.dir_counter),
    .train_taken_i        (train_i.taken)
  );

  // Tagged tables and training
  // --------------------------
  // Only banks touched by this update can hold the BTQ head.
  assign mispredicted  = train_meta_i.tage_direction != train_i.taken;
  assign train_ready_o = base_ready && &(ready | ~(provider_update | allocate | clear_useful));
  assign train_fire    = train_valid_i && train_ready_o;

  for (genvar table_idx = 0; table_idx < Banks; table_idx++) begin : gen_table
    localparam tage_table_cfg_t Geometry = Len5Cfg.BP.TAGE_TABLES[table_idx];
    localparam int unsigned H = Geometry.history_bits;
    localparam int unsigned C = Geometry.counter_bits;
    localparam int unsigned U = Geometry.useful_bits;
    localparam logic [C-1:0] WeakTaken = {1'b1, {(C - 1) {1'b0}}};

    logic [Width-1:0] table_hit, table_allocatable;
    logic [Width-1:0][C-1:0] table_counter;
    logic [Width-1:0][U-1:0] table_useful;

    // Arrange the bank outputs by slot for provider selection.
    for (genvar lane = 0; lane < Width; lane++) begin : gen_column
      assign hit[lane][table_idx]              = table_hit[lane];
      assign candidate[lane][table_idx]        = table_allocatable[lane];
      assign tagged_direction[lane][table_idx] = table_counter[lane][C-1];
      assign weak_counter[lane][table_idx]     = table_counter[lane] inside {WeakTaken, WeakTaken-1'b1};
      assign counter[lane][table_idx]          = tagged_ctr_t'(table_counter[lane]);
      assign useful[lane][table_idx]           = tagged_useful_t'(table_useful[lane]);
    end

    assign provider_update[table_idx] = train_meta_i.tage_provider_valid &&
        train_meta_i.tage_provider == bank_idx_t'(table_idx);
    assign allocate[table_idx] = mispredicted && train_meta_i.tage_alloc_valid &&
        train_meta_i.tage_alloc == bank_idx_t'(table_idx);

    // A misprediction with no victim clears usefulness above the saved provider.
    if (table_idx == 0) begin : gen_shortest
      assign clear_useful[table_idx] = 1'b0;
    end else begin : gen_longer
      assign clear_useful[table_idx] = mispredicted && !train_meta_i.tage_alloc_valid &&
          train_meta_i.tage_provider_valid && train_meta_i.tage_provider < bank_idx_t'(table_idx);
    end

    bp_tage_table #(
      .Columns (Width),
      .Geometry(Geometry)
    ) u_table (
      .clk_i              (clk_i),
      .rst_ni             (rst_ni),
      .lookup_i           (lookup_i),
      .pc_i               (lookup_pc_i),
      .departing_i        (departing_i[table_idx]),
      .advance_i          (advance_i),
      .count_i            (count_i),
      .taken_i            (taken_i),
      .restore_i          (restore_i),
      .restore_history_i  (restore_history_i[H-1:0]),
      .hit_o              (table_hit),
      .allocatable_o      (table_allocatable),
      .counter_o          (table_counter),
      .useful_o           (table_useful),
      .train_i            (train_fire),
      .train_ready_o      (ready[table_idx]),
      .update_i           (provider_update[table_idx]),
      .allocate_i         (allocate[table_idx]),
      .clear_i            (clear_useful[table_idx]),
      .train_pc_i         (train_i.pc),
      .train_history_i    (train_history_i[H-1:0]),
      .train_counter_i    (train_meta_i.tage_counter[C-1:0]),
      .train_useful_i     (train_meta_i.tage_useful[U-1:0]),
      .train_taken_i      (train_i.taken),
      .train_correct_i    (!mispredicted),
      .train_alt_differs_i(train_meta_i.tage_alternate_differs)
    );
  end

  // --------------------
  // DIRECTION PREDICTION
  // --------------------

  // Provider and alternate selection
  // --------------------------------
  for (genvar lane = 0; lane < Width; lane++) begin : gen_prediction
    logic provider_valid, alternate_valid, alloc_valid;
    logic alternate_taken, keep_weak, use_provider;
    logic [Banks-1:0] alternate_hit, eligible, randomized;
    bank_idx_t provider, alternate, victim;

    // Higher bank indices correspond to longer histories.
    prio_enc #(
      .N(Banks)
    ) u_provider (
      .lines_i(hit[lane]),
      .enc_o  (provider),
      .valid_o(provider_valid)
    );

    // A hit with a longer hit above it can be the alternate. Allocation
    // considers only longer histories, or all banks on a tagged miss.
    for (genvar table_idx = 0; table_idx < Banks; table_idx++) begin : gen_mask
      if (table_idx == Banks - 1) begin : gen_longest
        assign alternate_hit[table_idx] = 1'b0;
      end else begin : gen_alternate
        assign alternate_hit[table_idx] = hit[lane][table_idx] && (|hit[lane][Banks-1:table_idx+1]);
      end

      if (table_idx == 0) begin : gen_shortest
        assign eligible[table_idx] = candidate[lane][table_idx] && !provider_valid;
      end else begin : gen_longer
        assign eligible[table_idx] = candidate[lane][table_idx] &&
            (!provider_valid || bank_idx_t'(table_idx) > provider);
      end
    end

    prio_enc #(
      .N(Banks)
    ) u_alternate (
      .lines_i(alternate_hit),
      .enc_o  (alternate),
      .valid_o(alternate_valid)
    );

    // Provider and alternate votes
    // ----------------------------
    // The BIM supplies the alternate when no shorter table hits.
    assign alternate_taken = alternate_valid ? tagged_direction[lane][alternate] :
        base_counter[lane][BaseBits-1];

    // Strong providers always supply the vote. A weak provider may defer
    // to the alternate without changing the bank selected for training.
    case (Len5Cfg.BP.TAGE_WEAK_POLICY)
      TAGE_ALWAYS_PROVIDER: begin : gen_provider
        assign keep_weak = 1'b1;
      end
      TAGE_WEAK_BIM: begin : gen_weak_bim
        assign keep_weak = alternate_valid;
      end
      TAGE_WEAK_ALTERNATE: begin : gen_weak_alternate
        assign keep_weak = 1'b0;
      end
      TAGE_WEAK_USELESS: begin : gen_weak_useless
        assign keep_weak = |useful[lane][provider];
      end
    endcase

    assign use_provider  = provider_valid && (!weak_counter[lane][provider] || keep_weak);
    assign taken_o[lane] = use_provider ? tagged_direction[lane][provider] : alternate_taken;

    // Allocation and training metadata
    // --------------------------------
    // Prefer the shortest randomly selected bank. Fall back to the
    // shortest eligible bank if the mask excludes every candidate.
    assign randomized = random_mask & eligible;

    prio_enc #(
      .N  (Banks),
      .INV(1'b1)
    ) u_allocate (
      .lines_i(|randomized ? randomized : eligible),
      .enc_o  (victim),
      .valid_o(alloc_valid)
    );

    // Retain the provider counters even when the alternate supplied the vote.
    assign meta_o[lane] = '{
      dir_valid:              base_valid,
      dir_counter:            base_counter[lane],
      tage_provider_valid:    provider_valid,
      tage_alloc_valid:       alloc_valid,
      tage_direction:         taken_o[lane],
      tage_alternate_differs: taken_o[lane] != alternate_taken,
      tage_provider:          provider,
      tage_alloc:             victim,
      tage_counter:           counter[lane][provider],
      tage_useful:            useful[lane][provider],
      default:                '0
    };
  end
endmodule
