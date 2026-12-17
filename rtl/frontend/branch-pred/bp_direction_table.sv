// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// BIM and GShare share this counter array. A lookup reads the whole bundle
// and training writes only the column of the resolved branch.
module bp_direction_table #(
  parameter int unsigned Rows = 256,
  parameter int unsigned Columns = 8,
  parameter int unsigned CounterBits = 2,
  parameter logic [1:0] InitialState = 2'b10,
  localparam type idx_t = logic [(Rows > 1 ? $clog2(Rows) : 1)-1:0],
  localparam type slot_t = logic [(Columns > 1 ? $clog2(Columns) : 1)-1:0],
  localparam type ctr_t = logic [CounterBits-1:0],
  localparam type row_t = logic [Columns-1:0][CounterBits-1:0]
) (
  input  logic clk_i,
  input  logic rst_ni,

  // Synchronous lookup
  input  logic lookup_i,
  input  idx_t lookup_row_i,
  output logic prediction_valid_o,
  output row_t prediction_counters_o,

  // Training with the prediction-time counter
  input  logic  train_valid_i,
  output logic  train_ready_o,
  input  idx_t  train_row_i,
  input  slot_t train_slot_i,
  input  ctr_t  train_counter_i,
  input  logic  train_taken_i
);

  // The legacy two-bit setting describes direction and strength at any width.
  localparam ctr_t Midpoint = {1'b1, {(CounterBits - 1) {1'b0}}};
  localparam ctr_t InitialCounter = InitialState[0] != InitialState[1] ?
      Midpoint - ctr_t'(!InitialState[1]) : {CounterBits{InitialState[1]}};

  typedef struct packed {
    idx_t  row;
    slot_t slot;
    ctr_t  counter;
  } recent_t;

  recent_t recent_q[2];
  logic [1:0] recent_valid_q, hit;
  logic replace_q, select_write, recent_hit;

  logic scrub_q, read_row, train;
  idx_t scrub_row_q;
  ctr_t old_counter, new_counter;
  logic  [Columns-1:0] mask;
  slot_t               train_slot;

  // ---------------
  // DIRECTION TABLE
  // ---------------

  // Lookup and training enables
  // ---------------------------
  // Initialize one row per cycle. Lookups during initialization have no
  // direction prediction and the BTQ holds its training request.
  assign train_slot    = Columns == 1 ? '0 : train_slot_i;
  assign train_ready_o = !scrub_q;
  assign train         = train_valid_i && train_ready_o;
  assign read_row      = lookup_i && !scrub_q;

  // Counter forwarding and update
  // -----------------------------
  // A recent write to the same column supersedes the saved counter.
  // Update a matching bypass entry in place and alternate on misses.
  for (genvar i = 0; i < 2; i++) begin : gen_recent_match
    assign hit[i] = recent_valid_q[i] && recent_q[i].row == train_row_i &&
        recent_q[i].slot == train_slot;
  end

  assign recent_hit   = |hit;
  assign select_write = recent_hit ? hit[1] : replace_q;
  assign old_counter  = recent_hit ? recent_q[hit[1]].counter : train_counter_i;

  always_comb begin : saturating_counter
    new_counter = old_counter;

    if (train_taken_i && !(&old_counter)) new_counter = old_counter + 1'b1;
    else if (!train_taken_i && (|old_counter)) new_counter = old_counter - 1'b1;
  end

  // Counter SRAM
  // ------------
  for (genvar slot = 0; slot < Columns; slot++) begin : gen_mask
    assign mask[slot] = scrub_q || train_slot == slot_t'(slot);
  end

  sram_1r1w #(
    .Depth     (Rows),
    .Columns   (Columns),
    .ColumnBits(CounterBits)
  ) u_mem (
    .clk_i       (clk_i),
    .read_en_i   (read_row),
    .read_addr_i (lookup_row_i),
    .read_data_o (prediction_counters_o),
    .write_en_i  (scrub_q || train),
    .write_addr_i(scrub_q ? scrub_row_q : train_row_i),
    .write_data_i({Columns{scrub_q ? InitialCounter : new_counter}}),
    .write_mask_i(mask)
  );

  // ---------------
  // TABLE REGISTERS
  // ---------------

  // Initialization
  // --------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : scrub_active
    if (!rst_ni) scrub_q <= 1'b1;
    else if (scrub_q) scrub_q <= scrub_row_q != idx_t'(Rows - 1);
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : scrub_address
    if (!rst_ni) scrub_row_q <= '0;
    else if (scrub_q) scrub_row_q <= scrub_row_q + 1'b1;
  end

  // Training bypass control
  // -----------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : bypass_valid
    if (!rst_ni) recent_valid_q <= '0;
    else if (train) recent_valid_q[select_write] <= 1'b1;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : bypass_replacement
    if (!rst_ni) replace_q <= 1'b0;
    else if (train && !recent_hit) replace_q <= !replace_q;
  end

  // Prediction valid
  // ----------------
  // Hold the valid bit with the SRAM output between lookups.
  always_ff @(posedge clk_i or negedge rst_ni) begin : prediction_valid
    if (!rst_ni) prediction_valid_o <= 1'b0;
    else if (lookup_i) prediction_valid_o <= read_row;
  end

  // Forwarded counters
  // ------------------
  always_ff @(posedge clk_i) begin : bypass_write
    if (train) recent_q[select_write] <= '{train_row_i, train_slot, new_counter};
  end

  // ----------
  // STATISTICS
  // ----------
`ifndef SYNTHESIS
  bit bp_stats;
  longint unsigned reads, writes, read_write_collisions, bypass_hits, bypass_misses, scrub;

  initial bp_stats = $test$plusargs("bp_stats");

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      reads                 <= 0;
      writes                <= 0;
      read_write_collisions <= 0;
      bypass_hits           <= 0;
      bypass_misses         <= 0;
      scrub                 <= 0;
    end else if (bp_stats) begin
      reads                 <= reads + 64'(read_row);
      writes                <= writes + 64'(train);
      read_write_collisions <= read_write_collisions + 64'(read_row && train && lookup_row_i == train_row_i);
      bypass_hits           <= bypass_hits + 64'(train && recent_hit);
      bypass_misses         <= bypass_misses + 64'(train && !recent_hit);
      scrub                 <= scrub + 64'(scrub_q);
    end
  end

  final
    if (bp_stats) begin
      $display(
          "BP_BANK %m reads=%0d writes=%0d collisions=%0d bypass_hits=%0d bypass_misses=%0d scrub=%0d",
          reads, writes, read_write_collisions, bypass_hits, bypass_misses, scrub);
    end
`endif

endmodule
