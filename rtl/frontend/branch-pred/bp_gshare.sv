// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

// Index one row per bundle with the folded global history. Each physical
// instruction slot selects its own direction counter within the row.
module bp_gshare #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.LEN5_MULTIPLE_ISSUES,
  localparam type history_t = `LEN5_BP_HISTORY_T(Len5Cfg),
  localparam type count_t = logic [$clog2(Width+1)-1:0],
  localparam type meta_t = `LEN5_BP_META_T(Len5Cfg)
) (
  input  logic                                             clk_i,
  input  logic                                             rst_ni,

  // Prediction and speculative history
  input  logic                                             lookup_i,
  input  logic                        [len5_pkg::ALEN-1:0] lookup_pc_i,
  input  logic                        [         Width-1:0] departing_i,
  input  history_t                                         train_history_i,
  input  logic                                             advance_i,
  input  count_t                                           count_i,
  input  logic                                             taken_i,
  input  logic                                             restore_i,
  input  history_t                                         restore_history_i,
  output meta_t                       [         Width-1:0] meta_o,
  output logic                        [         Width-1:0] taken_o,

  // BTQ training
  input  logic                                             train_valid_i,
  output logic                                             train_ready_o,
  input  meta_t                                            train_meta_i,
  input  fetch_pkg::target_training_t                      train_i
);

  import len5_pkg::*;

  localparam int unsigned BundleShift = ILEN_BIT_SUFF + $clog2(Width);
  localparam int unsigned Rows        = Len5Cfg.BP.DIR_ROWS;
  localparam int unsigned RowBits     = Rows > 1 ? $clog2(Rows) : 1;
  localparam int unsigned CounterBits = Len5Cfg.BP.DIR_CTR_BITS;

  typedef logic [RowBits-1:0] row_idx_t;
  typedef logic [(Width > 1 ? $clog2(Width) : 1)-1:0] slot_t;

  row_idx_t                           row, train_row;
  slot_t                              train_slot;
  logic                               row_valid;
  logic [Width-1:0][CounterBits-1:0]  counters;
  logic                               unused_training;

  // ---------------
  // GSHARE INDEXING
  // ---------------

  // Lookup and training indices
  // ---------------------------
  if (Rows > 1) begin : gen_fold
    row_idx_t folded, train_fold;

    bp_history_fold #(
      .HistoryBits($bits(history_t)),
      .FoldBits   (RowBits),
      .FetchWidth (Width)
    ) u_fold (
      .clk_i             (clk_i),
      .rst_ni            (rst_ni),
      .departing_i       (departing_i),
      .advance_i         (advance_i),
      .count_i           (count_i),
      .taken_i           (taken_i),
      .recover_i         (restore_i),
      .restored_history_i(restore_history_i),
      .fold_o            (folded)
    );

    // Recreate the row from the saved history. Bits one index width
    // apart contribute to the same parity bit.
    always_comb begin : fold_training_history
      train_fold = '0;

      for (int i = 0; i < $bits(history_t); i++) begin
        train_fold[i%RowBits] = train_fold[i%RowBits] ^ train_history_i[i];
      end
    end

    assign row       = row_idx_t'(lookup_pc_i >> BundleShift) ^ folded;
    assign train_row = row_idx_t'(train_i.pc >> BundleShift) ^ train_fold;
  end else begin : gen_single_row
    logic unused_lookup;

    assign unused_lookup = ^{lookup_pc_i, departing_i, train_history_i, advance_i, count_i, taken_i,
        restore_i, restore_history_i};
    assign row       = '0;
    assign train_row = '0;
  end

  // Training column
  // ---------------
  // The branch PC still includes the slot bits removed from the row index.
  assign train_slot = Width == 1 ? '0 : slot_t'(train_i.pc >> ILEN_BIT_SUFF);

  assign unused_training = ^{train_meta_i.l1_valid, train_meta_i.l1_way, train_meta_i.l1_counter,
      train_i.valid, train_i.kind, train_i.target, train_meta_i.dir_valid,
      train_meta_i.tage_provider_valid, train_meta_i.tage_alloc_valid,
      train_meta_i.tage_direction, train_meta_i.tage_alternate_differs,
      train_meta_i.tage_provider, train_meta_i.tage_alloc, train_meta_i.tage_counter,
      train_meta_i.tage_useful};

  // ---------------
  // DIRECTION TABLE
  // ---------------
  bp_direction_table #(
    .Rows        (Rows),
    .Columns     (Width),
    .CounterBits (CounterBits),
    .InitialState(Len5Cfg.BPU_INIT_C2B)
  ) u_counters (
    .clk_i                (clk_i),
    .rst_ni               (rst_ni),
    .lookup_i             (lookup_i),
    .lookup_row_i         (row),
    .prediction_valid_o   (row_valid),
    .prediction_counters_o(counters),
    .train_valid_i        (train_valid_i),
    .train_ready_o        (train_ready_o),
    .train_row_i          (train_row),
    .train_slot_i         (train_slot),
    .train_counter_i      (train_meta_i.dir_counter),
    .train_taken_i        (train_i.taken)
  );

  for (genvar i = 0; i < Width; i++) begin : gen_column
    assign meta_o[i]  = '{dir_valid: row_valid, dir_counter: counters[i], default: '0};
    assign taken_o[i] = counters[i][CounterBits-1];
  end
endmodule
