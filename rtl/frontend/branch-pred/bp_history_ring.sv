// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

// Keep one history bit per conditional branch. Fetch appends predictions
// in program order and execution corrects them at their original positions.
module bp_history_ring #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.LEN5_MULTIPLE_ISSUES,
  localparam int unsigned Windows = Len5Cfg.BP.DIR_PRED == len5_config_pkg::BP_TAGE ?
      Len5Cfg.BP.TAGE_N : 1,
  localparam type ptr_t = `LEN5_BP_PTR_T(Len5Cfg),
  localparam type history_t = `LEN5_BP_HISTORY_T(Len5Cfg),
  localparam type count_t = logic [$clog2(Width+1)-1:0]
) (
  input  logic                              clk_i,
  input  logic                              rst_ni,

  // Conditional branches in the accepted bundle
  input  logic                              advance_i,
  input  count_t                            count_i,
  input  logic                              taken_i,

  // Recovery and branch resolution
  input  logic                              restore_i,
  input  ptr_t                              restore_ptr_i,
  input  logic                              resolve_i,
  input  ptr_t                              resolve_ptr_i,
  input  logic                              resolve_taken_i,

  // Predictor history
  input  ptr_t                              train_ptr_i,
  output ptr_t                              lookup_ptr_o,
  output history_t                          restored_history_o,
  output history_t                          train_history_o,
  output logic     [Windows-1:0][Width-1:0] departing_o
);

  localparam int unsigned Capacity    = Len5Cfg.BP.HISTORY_CAPACITY;
  localparam int unsigned HistoryBits = $bits(history_t);

  ptr_t next_q, advance_ptr;
  logic [Capacity-1:0] bits_q;

  logic [Width-1:0] append_en, append_taken;
  ptr_t append_ptr [Width];

  logic [2*Capacity-1:0] wrapped_bits;
  ptr_t restore_start, train_start, repair_distance;
  history_t restore_span, train_span;

  // --------------
  // HISTORY UPDATE
  // --------------

  // History pointer
  // ---------------
  // The next lookup sees the pointer after the current bundle. A restart
  // discards the speculative suffix, including any concurrent advance.
  assign advance_ptr = next_q + ptr_t'(count_i);

  always_comb begin : lookup_pointer
    if (restore_i) lookup_ptr_o = restore_ptr_i;
    else if (advance_i) lookup_ptr_o = advance_ptr;
    else lookup_ptr_o = next_q;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : history_pointer
    if (!rst_ni) next_q <= '0;
    else if (restore_i) next_q <= restore_ptr_i;
    else if (advance_i) next_q <= advance_ptr;
  end

  // Speculative and resolved outcomes
  // ---------------------------------
  // Branches occupy consecutive positions across the end of the ring.
  // Only the last delivered conditional branch can be predicted taken.
  for (genvar i = 0; i < Width; i++) begin : gen_append
    assign append_ptr[i]   = next_q + ptr_t'(i);
    assign append_en[i]    = advance_i && !restore_i && count_i > count_t'(i);
    assign append_taken[i] = taken_i && count_i == count_t'(i + 1);
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : history_bits
    if (!rst_ni) begin
      bits_q <= '0;
    end else begin
      for (int i = 0; i < Width; i++) begin
        if (append_en[i]) bits_q[append_ptr[i]] <= append_taken[i];
      end

      // Resolution also applies on a restart and takes priority on a collision.
      if (resolve_i) bits_q[resolve_ptr_i] <= resolve_taken_i;
    end
  end

  // ---------------
  // HISTORY READOUT
  // ---------------

  // Recovery and training windows
  // -----------------------------
  // Duplicate the ring so a history window can wrap in a single part-select.
  assign wrapped_bits    = {bits_q, bits_q};
  assign restore_start   = restore_ptr_i - ptr_t'(HistoryBits);
  assign train_start     = train_ptr_i - ptr_t'(HistoryBits);
  assign restore_span    = wrapped_bits[{1'b0, restore_start}+:HistoryBits];
  assign train_span      = wrapped_bits[{1'b0, train_start}+:HistoryBits];
  assign repair_distance = restore_ptr_i - resolve_ptr_i;

  // Bit 0 is the newest outcome. Forward a concurrent resolution only
  // to the restored history. Training reads the registered history.
  for (genvar age = 0; age < HistoryBits; age++) begin : gen_window
    logic forward_taken;

    assign forward_taken           = resolve_i && repair_distance == ptr_t'(age + 1);
    assign restored_history_o[age] = forward_taken ? resolve_taken_i : restore_span[HistoryBits-1-age];
    assign train_history_o[age]    = train_span[HistoryBits-1-age];
  end

  // Departing history bits
  // ----------------------
  // Each folded history drops the oldest bits of its own window on advance.
  for (genvar table_idx = 0; table_idx < Windows; table_idx++) begin : gen_departing
    localparam int unsigned WindowBits = Len5Cfg.BP.DIR_PRED == len5_config_pkg::BP_TAGE ?
        Len5Cfg.BP.TAGE_TABLES[table_idx].history_bits : Len5Cfg.BP.HISTORY_BITS;
    localparam int unsigned LiveBits = WindowBits < Width ? WindowBits : Width;

    ptr_t first_bit;

    assign first_bit              = next_q - ptr_t'(WindowBits);
    assign departing_o[table_idx] = Width'(wrapped_bits[{1'b0, first_bit}+:LiveBits]);
  end

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  localparam ptr_t RecoverySpan = ptr_t'(Len5Cfg.BP.HISTORY_CAPACITY - $bits(history_t));

  assert property (@(posedge clk_i) disable iff (!rst_ni) advance_i && taken_i |-> count_i != '0);
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      restore_i |-> ptr_t'(next_q - restore_ptr_i) <= RecoverySpan);
`endif
endmodule
