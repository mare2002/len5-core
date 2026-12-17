// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Fully associative bundle tags with one prediction column per instruction.
module bp_l0 #(
  parameter int unsigned Width = 8,
  parameter int unsigned Ways = 8,
  parameter int unsigned TagBits = 12,
  localparam int unsigned SlotBits = $clog2(Width),
  localparam type slot_t = logic [(SlotBits > 0 ? SlotBits : 1)-1:0]
) (
  input  logic                                     clk_i,
  input  logic                                     rst_ni,

  // Combinational lookup
  input  logic [TagBits-1:0]                       lookup_tag_i,
  input  logic [Width-1:0]                         active_i,
  output fetch_pkg::short_prediction_t [Width-1:0] prediction_o,
  output logic                                     next_taken_o,
  output slot_t                                    next_slot_o,

  // Resolved branch or jump from the BTQ
  input fetch_pkg::compact_training_t train_i
);

  import fetch_pkg::*;

  localparam int unsigned ByteBits   = len5_pkg::ILEN_BIT_SUFF;
  localparam int unsigned BundleBits = SlotBits + ByteBits;

  typedef logic [(Ways > 1 ? $clog2(Ways) : 1)-1:0] way_t;
  typedef logic [TagBits-1:0] tag_t;

  typedef struct packed {
    cfi_kind_t     kind;
    logic [1:0]    counter;
    short_offset_t offset;
  } column_t;

  // Valid and tag are shared by all instruction slots in a bundle.
  logic [Ways-1:0]     valid_q;
  tag_t                tags_q[Ways];
  column_t [Width-1:0] columns_q[Ways];
  way_t                victim_q;

  tag_t train_tag;
  slot_t train_slot;

  logic [Ways-1:0] lookup_hits, train_hits;
  way_t lookup_way, train_way, free_way, write_way;
  logic lookup_hit, train_hit, has_free, short_target_valid, write_en, allocate;

  column_t [Width-1:0] lookup_columns;
  column_t new_column;
  cfi_kind_t old_kind;
  logic [1:0] old_counter;
  logic [Width-1:0] eligible_exit;

  logic unused_absolute_target;

  assign unused_absolute_target = ^train_i.absolute_target;

  // -------------
  // BUNDLE LOOKUP
  // -------------

  // Tag comparison and way selection
  // --------------------------------
  // Lookup and training may address different bundles in the same cycle.
  assign train_tag  = train_i.pc[BundleBits+:TagBits];
  assign train_slot = Width == 1 ? '0 : train_i.pc[ByteBits+:$bits(slot_t)];

  for (genvar i = 0; i < Ways; i++) begin : gen_compare
    assign lookup_hits[i] = valid_q[i] && tags_q[i] == lookup_tag_i;
    assign train_hits[i]  = valid_q[i] && tags_q[i] == train_tag;
  end

  prio_enc #(
    .N  (Ways),
    .INV(1'b1)
  ) u_lookup (
    .lines_i(lookup_hits),
    .enc_o  (lookup_way),
    .valid_o(lookup_hit)
  );

  prio_enc #(
    .N  (Ways),
    .INV(1'b1)
  ) u_train (
    .lines_i(train_hits),
    .enc_o  (train_way),
    .valid_o(train_hit)
  );

  prio_enc #(
    .N  (Ways),
    .INV(1'b1)
  ) u_free (
    .lines_i(~valid_q),
    .enc_o  (free_way),
    .valid_o(has_free)
  );

  // First taken exit
  // ----------------
  // Lookup starts at the addressed slot. Earlier slots still expose their metadata.
  assign lookup_columns = columns_q[lookup_way];

  // The lowest eligible slot is the first taken exit in program order.
  prio_enc #(
    .N  (Width),
    .INV(1'b1)
  ) u_next_exit (
    .lines_i(eligible_exit),
    .enc_o  (next_slot_o),
    .valid_o(next_taken_o)
  );

  for (genvar slot = 0; slot < Width; slot++) begin : gen_prediction
    column_t column;
    logic    lane_hit;

    assign column   = lookup_columns[slot];
    assign lane_hit = lookup_hit && column.kind != CF_NONE;

    assign eligible_exit[slot] = active_i[slot] && prediction_o[slot].taken;

    assign prediction_o[slot].kind   = lookup_hit ? column.kind : CF_NONE;
    assign prediction_o[slot].hit    = lane_hit;
    assign prediction_o[slot].taken  = lane_hit && (column.kind != CF_BRANCH || column.counter[1]);
    assign prediction_o[slot].offset = column.offset;
  end

  // --------
  // TRAINING
  // --------

  // Column update
  // -------------
  // An unusable target can clear an existing column, but cannot allocate a row.
  assign short_target_valid = train_i.short_fit && train_i.aligned;
  assign write_en           = train_i.valid && (short_target_valid || train_hit);
  assign allocate           = write_en && !train_hit;

  assign old_kind    = columns_q[train_way][train_slot].kind;
  assign old_counter = columns_q[train_way][train_slot].counter;

  // Fill an invalid way before evicting a resident bundle.
  always_comb begin : select_write_way
    if (train_hit) write_way = train_way;
    else if (has_free) write_way = free_way;
    else write_way = victim_q;
  end

  // A new branch starts weak in the observed direction. A resident branch
  // updates its own saturating counter, even when another slot steered fetch.
  always_comb begin : update_column
    new_column.kind   = short_target_valid ? train_i.kind : CF_NONE;
    new_column.offset = train_i.offset;

    if (train_i.kind != CF_BRANCH) new_column.counter = '0;
    else if (!train_hit || old_kind != CF_BRANCH) new_column.counter = train_i.taken ? WT : WNT;
    else begin
      case (old_counter)
        SNT: new_column.counter = train_i.taken ? WNT : SNT;
        WNT: new_column.counter = train_i.taken ? WT  : SNT;
        WT:  new_column.counter = train_i.taken ? ST  : WNT;
        ST:  new_column.counter = train_i.taken ? ST  : WT;
        default: new_column.counter = old_counter;
      endcase
    end
  end

  // Directory and entry registers
  // -----------------------------
  // Advance the round-robin victim only when allocation evicts a valid row.
  always_ff @(posedge clk_i or negedge rst_ni) begin : directory_update
    if (!rst_ni) begin
      valid_q  <= '0;
      victim_q <= '0;
    end else if (allocate) begin
      valid_q[write_way] <= 1'b1;

      if (!has_free && Ways > 1) victim_q <= victim_q + 1'b1;
    end
  end

  for (genvar way = 0; way < Ways; way++) begin : gen_way_write
    logic row_write;

    assign row_write = write_en && write_way == way_t'(way);

    always_ff @(posedge clk_i) begin
      if (allocate && write_way == way_t'(way)) tags_q[way] <= train_tag;
    end

    // A new tag takes ownership of the whole row. Clear its other columns.
    for (genvar slot = 0; slot < Width; slot++) begin : gen_column_write
      always_ff @(posedge clk_i) begin
        if (row_write) begin
          if (train_slot == slot_t'(slot)) columns_q[way][slot] <= new_column;
          else if (!train_hit) columns_q[way][slot] <= '0;
        end
      end
    end
  end

endmodule
