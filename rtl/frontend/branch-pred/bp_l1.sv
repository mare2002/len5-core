// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Set-associative BTB with a register tag directory and a direct-mapped extended-target bank.
module bp_l1 #(
  parameter int unsigned Width    = 8,
  parameter int unsigned Sets     = 128,
  parameter int unsigned Ways     = 2,
  parameter int unsigned TagBits  = 18,
  parameter int unsigned Extended = 64,
  localparam type way_t = logic [(Ways > 1 ? $clog2(Ways) : 1)-1:0],
  localparam type addr_t = logic [len5_pkg::ALEN-1:0]
) (
  input  logic                                     clk_i,
  input  logic                                     rst_ni,

  // Synchronous bundle lookup
  input  logic                                     lookup_i,
  input  addr_t                                    lookup_pc_i,
  output fetch_pkg::short_prediction_t [Width-1:0] prediction_o,
  output logic                         [Width-1:0] extended_o,
  output fetch_pkg::aligned_pc_t                   extended_target_o,

  // Training and prediction-time counter snapshot
  input  fetch_pkg::compact_training_t             train_i,
  output way_t                                     way_o,
  output logic [Width-1:0][1:0]                    counters_o,
  input  way_t                                     saved_way_i,
  input  logic                                     saved_counter_valid_i,
  input  logic [1:0]                               saved_counter_i
);

  import fetch_pkg::*;

  // -----------
  // DEFINITIONS
  // -----------

  // Parameters and data types
  // -------------------------
  localparam int unsigned ByteBits   = len5_pkg::ILEN_BIT_SUFF;
  localparam int unsigned SlotBits   = $clog2(Width);
  localparam int unsigned BundleBits = ByteBits + SlotBits;
  localparam int unsigned SetBits    = $clog2(Sets);
  localparam int unsigned Rows       = Sets * Ways;

  typedef logic [(SetBits > 0 ? SetBits : 1)-1:0] set_t;
  typedef logic [(SlotBits > 0 ? SlotBits : 1)-1:0] slot_t;
  typedef logic [(Rows > 1 ? $clog2(Rows) : 1)-1:0] row_idx_t;
  typedef logic [TagBits-1:0] tag_t;

  // A short branch uses 1xx, where xx is its direction counter.
  // Extended targets leave the offset free for the kind and counter.
  localparam logic [2:0] L1_EMPTY    = 3'b000;
  localparam logic [2:0] L1_JAL      = 3'b001;
  localparam logic [2:0] L1_JALR     = 3'b010;
  localparam logic [2:0] L1_EXTENDED = 3'b011;

  typedef struct packed {
    logic [2:0]    flow;
    short_offset_t offset;
  } column_t;
  typedef column_t [Width-1:0] row_t;

  typedef struct packed {
    cfi_kind_t  kind;
    logic [1:0] counter;
  } extended_meta_t;

  typedef struct packed {
    set_t       set_idx;
    way_t       way;
    slot_t      slot;
    logic [1:0] counter;
  } recent_t;

  // Tag directory
  // -------------
  tag_t tag_q[Ways][Sets];
  way_t next_way_q[Sets];
  logic full_q[Sets];

  logic [Ways-1:0] lookup_hits, train_hits;
  way_t lookup_way, train_way, write_way;
  logic lookup_hit, lookup_hit_q, train_hit;
  set_t lookup_set, train_set;
  tag_t lookup_tag, train_tag;
  slot_t train_slot;

  // SRAM interface
  // --------------
  logic target_valid, read_en, write_en, allocate;
  logic [Width-1:0] write_mask, extended_hit, extended_candidate;
  row_idx_t read_addr, write_addr;
  column_t write_column;
  row_t write_row, lookup_row;

  // Training bypass
  // ---------------
  recent_t recent_q[2];
  logic [1:0] recent_valid_q, recent_hit, invalidate;
  logic insert_q, recent_index, forward_hit;
  logic saved_counter_hit, save_counter;
  logic [1:0] previous_counter, updated_counter;

`ifndef SYNTHESIS
  bit bp_stats;

  initial bp_stats = $test$plusargs("bp_stats");
`endif

  // ---------
  // L1 ACCESS
  // ---------

  // Bundle addresses
  // ----------------
  assign lookup_set = Sets == 1 ? '0 : set_t'(lookup_pc_i >> BundleBits);
  assign train_set  = Sets == 1 ? '0 : train_i.pc[BundleBits+:$bits(set_t)];
  assign lookup_tag = lookup_pc_i[BundleBits+SetBits+:TagBits];
  assign train_tag  = train_i.pc[BundleBits+SetBits+:TagBits];
  assign train_slot = Width == 1 ? '0 : train_i.pc[ByteBits+:$bits(slot_t)];

  // An unusable target can clear a resident column but cannot allocate a row.
  assign target_valid = train_i.aligned && (train_i.short_fit || Extended != 0);
  assign write_en     = train_i.valid && (target_valid || train_hit);
  assign allocate     = write_en && !train_hit;
  assign write_way    = train_hit ? train_way : next_way_q[train_set];

  // Way selection
  // -------------
  // With two ways the hit on way one directly supplies the low address bit.
  if (Ways == 2) begin : gen_two_ways
    assign lookup_way = lookup_hits[1];
    assign lookup_hit = |lookup_hits;
  end else begin : gen_lookup_way
    prio_enc #(
      .N  (Ways),
      .INV(1'b1)
    ) u_lookup (
      .lines_i(lookup_hits),
      .enc_o  (lookup_way),
      .valid_o(lookup_hit)
    );
  end

  // The live directory selects the write way even when the saved way is stale.
  prio_enc #(
    .N  (Ways),
    .INV(1'b1)
  ) u_existing (
    .lines_i(train_hits),
    .enc_o  (train_way),
    .valid_o(train_hit)
  );

  // --------
  // TRAINING
  // --------

  // Counter forwarding and update
  // -----------------------------
  // Forward counters by physical column. Reusing a row invalidates its saved counters.
  for (genvar i = 0; i < 2; i++) begin : gen_recent_match
    logic row_match;

    assign row_match     = recent_valid_q[i] && recent_q[i].set_idx == train_set && recent_q[i].way == write_way;
    assign invalidate[i] = row_match && allocate;
    assign recent_hit[i] = row_match && train_hit && recent_q[i].slot == train_slot;
  end

  // A forwarded counter includes intervening training. Otherwise the snapshot
  // is usable only if its way still holds the training tag.
  assign forward_hit       = |recent_hit;
  assign recent_index      = forward_hit ? recent_hit[1] : insert_q;
  assign previous_counter  = forward_hit ? recent_q[recent_hit[1]].counter : saved_counter_i;
  assign saved_counter_hit = train_hit && saved_counter_valid_i && saved_way_i == train_way;

  always_comb begin : update_counter
    if (train_i.kind != CF_BRANCH) updated_counter = WT;
    else if (!(forward_hit || saved_counter_hit)) updated_counter = train_i.taken ? WT : WNT;
    else begin
      case (previous_counter)
        SNT: updated_counter = train_i.taken ? WNT : SNT;
        WNT: updated_counter = train_i.taken ? WT  : SNT;
        WT:  updated_counter = train_i.taken ? ST  : WNT;
        ST:  updated_counter = train_i.taken ? ST  : WT;
        default: updated_counter = previous_counter;
      endcase
    end
  end

  // Training bypass
  // ---------------
  // A hit updates its own entry. Only insertion advances the replacement toggle.
  assign save_counter = target_valid && train_i.kind == CF_BRANCH;

  always_ff @(posedge clk_i or negedge rst_ni) begin : bypass_control
    if (!rst_ni) begin
      recent_valid_q <= '0;
      insert_q       <= 1'b0;
    end else begin
      recent_valid_q <= recent_valid_q & ~invalidate;

      if (write_en) begin
        recent_valid_q[recent_index] <= save_counter;

        if (!forward_hit) insert_q <= !insert_q;
      end
    end
  end

  always_ff @(posedge clk_i) begin : bypass_write
    if (write_en && save_counter) begin
      recent_q[recent_index] <= '{set_idx: train_set, way: write_way, slot: train_slot, counter: updated_counter};
    end
  end

  // Column encoding and write mask
  // ------------------------------
  // A far target uses the EBTB. Its L1 offset field holds the kind
  // and counter needed to decode the column on a matching owner.
  always_comb begin : encode_column
    write_column.offset = train_i.offset;

    if (!target_valid || train_i.kind == CF_NONE) begin
      write_column.flow = L1_EMPTY;
    end else if (!train_i.short_fit) begin
      write_column.flow   = L1_EXTENDED;
      write_column.offset = short_offset_t'({train_i.kind, updated_counter});
    end else begin
      case (train_i.kind)
        CF_JAL:  write_column.flow = L1_JAL;
        CF_JALR: write_column.flow = L1_JALR;
        default: write_column.flow = {1'b1, updated_counter};
      endcase
    end
  end

  // On a tag hit only the trained column changes. Allocation clears all its siblings.
  for (genvar slot = 0; slot < Width; slot++) begin : gen_write_column
    logic selected;

    assign selected         = train_slot == slot_t'(slot);
    assign write_row[slot]  = selected ? write_column : '0;
    assign write_mask[slot] = !train_hit || selected;
  end

  // -------------
  // TABLE STORAGE
  // -------------

  // Tag directory and replacement
  // -----------------------------
  // Clearing a column never frees its way. The pointer selects the first
  // free way until the set fills, then the round-robin victim.
  for (genvar s = 0; s < Sets; s++) begin : gen_directory
    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) begin
        full_q[s]     <= 1'b0;
        next_way_q[s] <= '0;
      end else if (allocate && train_set == set_t'(s)) begin
        if (next_way_q[s] == way_t'(Ways - 1)) full_q[s] <= 1'b1;
        if (Ways > 1) next_way_q[s] <= next_way_q[s] + 1'b1;
      end
    end
  end

  for (genvar way = 0; way < Ways; way++) begin : gen_way
    logic lookup_valid, train_valid;

    if (way == Ways - 1) begin : gen_last_way
      assign lookup_valid = full_q[lookup_set];
      assign train_valid  = full_q[train_set];
    end else begin : gen_lower_way
      assign lookup_valid = full_q[lookup_set] || next_way_q[lookup_set] > way_t'(way);
      assign train_valid  = full_q[train_set] || next_way_q[train_set] > way_t'(way);
    end

    assign lookup_hits[way] = lookup_valid && tag_q[way][lookup_set] == lookup_tag;
    assign train_hits[way]  = train_valid && tag_q[way][train_set] == train_tag;

    always_ff @(posedge clk_i) begin
      if (allocate && write_way == way_t'(way)) tag_q[way][train_set] <= train_tag;
    end
  end

  // Keep the pre-write directory result with the synchronous SRAM response.
  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      lookup_hit_q <= 1'b0;
      way_o        <= '0;
    end else if (lookup_i) begin
      lookup_hit_q <= lookup_hit;
      way_o        <= lookup_way;
    end
  end

  // Payload SRAM
  // ------------
  // Each way occupies one row. A single set or way needs no address bits.
  if (Ways == 1) begin : gen_one_way
    assign read_addr  = lookup_set;
    assign write_addr = train_set;
  end else if (Sets == 1) begin : gen_one_set
    assign read_addr  = lookup_way;
    assign write_addr = write_way;
  end else begin : gen_set_way
    assign read_addr  = {lookup_set, lookup_way};
    assign write_addr = {train_set, write_way};
  end

  assign read_en = lookup_i && lookup_hit;

  sram_1r1w #(
    .Depth     (Rows),
    .Columns   (Width),
    .ColumnBits($bits(column_t))
  ) u_payload (
    .clk_i       (clk_i),
    .read_en_i   (read_en),
    .read_addr_i (read_addr),
    .read_data_o (lookup_row),
    .write_en_i  (write_en),
    .write_addr_i(write_addr),
    .write_data_i(write_row),
    .write_mask_i(write_mask)
  );

  // -----------------------------
  // EXTENDED BRANCH TARGET BUFFER
  // -----------------------------
  if (Extended != 0) begin : gen_extended
    localparam int unsigned IndexBits = $clog2(Extended);

    typedef logic [(IndexBits > 0 ? IndexBits : 1)-1:0] ext_idx_t;

    localparam int unsigned WayBits = $clog2(Ways);
    localparam int unsigned ResidualBits = SetBits - IndexBits;
    localparam int unsigned OwnerBits = ResidualBits + WayBits + SlotBits;
    localparam int unsigned TargetBits = $bits(aligned_pc_t);

    typedef logic [TargetBits+OwnerBits-1:0] extended_t;

    extended_t read_entry, write_entry;
    ext_idx_t lookup_idx, write_idx;
    logic set_match, way_match, extended_write_en;

    // Lookup and publication
    // ----------------------
    // The low set bits index the EBTB in parallel with the L1 lookup.
    assign lookup_idx = Extended == 1 ? '0 : ext_idx_t'(lookup_set);
    assign write_idx  = Extended == 1 ? '0 : ext_idx_t'(train_set);

    // A far-target write publishes the absolute address on the same edge as the L1 column.
    assign extended_write_en           = train_i.valid && train_i.aligned && !train_i.short_fit;
    assign write_entry[TargetBits-1:0] = train_i.absolute_target;

    // Target ownership
    // ----------------
    // Store only the remaining set bits, way and slot above the target.
    // A single choice in any dimension needs no owner bits.
    if (ResidualBits != 0) begin : gen_owner_set
      localparam int unsigned SetOffset = TargetBits + SlotBits + WayBits;

      logic [ResidualBits-1:0] lookup_set_high_q;

      always_ff @(posedge clk_i) begin
        if (lookup_i) lookup_set_high_q <= lookup_set[IndexBits+:ResidualBits];
      end

      assign write_entry[SetOffset+:ResidualBits] = train_set[IndexBits+:ResidualBits];
      assign set_match = read_entry[SetOffset+:ResidualBits] == lookup_set_high_q;
    end else begin : gen_no_owner_set
      assign set_match = 1'b1;
    end

    if (WayBits != 0) begin : gen_owner_way
      assign write_entry[TargetBits+SlotBits+:WayBits] = write_way;
      assign way_match = read_entry[TargetBits+SlotBits+:WayBits] == way_o;
    end else begin : gen_no_owner_way
      assign way_match = 1'b1;
    end

    if (SlotBits != 0) begin : gen_owner_slot
      assign write_entry[TargetBits+:SlotBits] = train_slot;

      for (genvar slot = 0; slot < Width; slot++) begin : gen_extended_match
        assign extended_hit[slot] = set_match && way_match &&
            read_entry[TargetBits+:SlotBits] == slot_t'(slot);
      end
    end else begin : gen_no_owner_slot
      assign extended_hit[0] = set_match && way_match;
    end

    // Extended target SRAM
    // --------------------
    sram_1r1w #(
      .Depth     (Extended),
      .ColumnBits($bits(extended_t))
    ) u_extended (
      .clk_i       (clk_i),
      .read_en_i   (lookup_i),
      .read_addr_i (lookup_idx),
      .read_data_o (read_entry),
      .write_en_i  (extended_write_en),
      .write_addr_i(write_idx),
      .write_data_i(write_entry),
      .write_mask_i(1'b1)
    );

    assign extended_target_o = read_entry[TargetBits-1:0];

`ifndef SYNTHESIS
    // A lookup sees the publication state from before a colliding write.
    logic                initialized_q;
    logic [Extended-1:0] initialized;
    logic [   Width-1:0] active_slots;

    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) begin
        initialized   <= '0;
        initialized_q <= 1'b0;
      end else begin
        if (lookup_i) initialized_q <= initialized[lookup_idx];
        if (extended_write_en) initialized[write_idx] <= 1'b1;
      end
    end

    assign active_slots[Width-1] = 1'b1;

    if (Width > 1) begin : gen_first_slot
      slot_t first_slot_q;

      always_ff @(posedge clk_i) begin
        if (lookup_i) first_slot_q <= lookup_pc_i[ByteBits+:$bits(slot_t)];
      end

      for (genvar slot = 0; slot < Width - 1; slot++) begin : gen_active
        assign active_slots[slot] = slot_t'(slot) >= first_slot_q;
      end
    end

    for (genvar slot = 0; slot < Width; slot++) begin : gen_check_publication
      assert property (@(posedge clk_i) disable iff (!rst_ni)
          extended_candidate[slot] |-> initialized_q);
    end

    logic lookup_live_q;
    logic [Width-1:0] active_candidates;
    longint unsigned extended_reads, extended_collisions, owner_hits, owner_misses;

    assign active_candidates = active_slots & extended_candidate;

    always_ff @(posedge clk_i or negedge rst_ni) begin
      if (!rst_ni) begin
        lookup_live_q       <= 1'b0;
        extended_reads      <= '0;
        extended_collisions <= '0;
        owner_hits          <= '0;
        owner_misses        <= '0;
      end else if (bp_stats) begin
        lookup_live_q       <= lookup_i;
        extended_reads      <= extended_reads + 64'(lookup_i);
        extended_collisions <= extended_collisions + 64'(lookup_i && extended_write_en && lookup_idx == write_idx);

        if (lookup_live_q) begin
          owner_hits   <= owner_hits + 64'($countones(active_candidates & extended_hit));
          owner_misses <= owner_misses + 64'($countones(active_candidates & ~extended_hit));
        end
      end
    end

    final
      if (bp_stats)
        $display(
            "BP_EBTB %m reads=%0d collisions=%0d owner_hits=%0d owner_misses=%0d",
            extended_reads,
            extended_collisions,
            owner_hits,
            owner_misses
        );
`endif
  end else begin : gen_no_extended
    logic unused_absolute_target;

    assign unused_absolute_target = ^train_i.absolute_target;
    assign extended_target_o      = '0;
    assign extended_hit           = '0;
  end

  // ----------
  // PREDICTION
  // ----------

  // Target ownership
  // ----------------
  // Two extended columns can still point at the same EBTB index after a collision.
  // Only the current owner may report a hit and use the shared target.
  for (genvar slot = 0; slot < Width; slot++) begin : gen_predict
    column_t column;
    extended_meta_t extended_meta;
    cfi_kind_t kind;
    logic column_hit, lane_hit, extended;

    assign column        = lookup_row[slot];
    assign extended_meta = extended_meta_t'(column.offset);
    assign extended      = Extended != 0 && column.flow == L1_EXTENDED;
    assign column_hit    = lookup_hit_q && column.flow != L1_EMPTY;
    assign lane_hit      = column_hit && (!extended || extended_hit[slot]);

    // Column decoding
    // ---------------
    // Short branches encode direction in the flow field. A jump has
    // no direction counter, so its snapshot defaults to weakly taken.
    always_comb begin : decode_column
      if (extended) begin
        kind             = extended_meta.kind;
        counters_o[slot] = extended_meta.counter;
      end else if (column.flow[2]) begin
        kind             = CF_BRANCH;
        counters_o[slot] = column.flow[1:0];
      end else begin
        counters_o[slot] = WT;

        case (column.flow)
          L1_JAL:  kind = CF_JAL;
          L1_JALR: kind = CF_JALR;
          default: kind = CF_NONE;
        endcase
      end
    end

    assign extended_candidate[slot]  = column_hit && extended;
    assign extended_o[slot]          = extended_candidate[slot] && extended_hit[slot];
    assign prediction_o[slot].kind   = lane_hit ? kind : CF_NONE;
    assign prediction_o[slot].hit    = lane_hit;
    assign prediction_o[slot].taken  = lane_hit && (kind != CF_BRANCH || counters_o[slot][1]);
    assign prediction_o[slot].offset = column.offset;
  end

  // -------------------------
  // ASSERTIONS AND STATISTICS
  // -------------------------
`ifndef SYNTHESIS
  longint unsigned reads, writes, read_write_collisions, bypass_hits, bypass_misses, extended_write;

  assert property (@(posedge clk_i) disable iff (!rst_ni) lookup_i |-> $onehot0(lookup_hits));
  assert property (@(posedge clk_i) disable iff (!rst_ni) allocate |-> &write_mask);

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      reads                 <= 0;
      writes                <= 0;
      read_write_collisions <= 0;
      bypass_hits           <= 0;
      bypass_misses         <= 0;
      extended_write        <= 0;
    end else if (bp_stats) begin
      reads                 <= reads + 64'(read_en);
      writes                <= writes + 64'(write_en);
      read_write_collisions <= read_write_collisions + 64'(read_en && write_en && read_addr == write_addr);
      bypass_hits           <= bypass_hits + 64'(write_en && forward_hit);
      bypass_misses         <= bypass_misses + 64'(write_en && !forward_hit);
      extended_write        <= extended_write + 64'(write_en && target_valid && !train_i.short_fit);
    end
  end

  final
    if (bp_stats) begin
      $display(
          "BP_BANK %m reads=%0d writes=%0d collisions=%0d bypass_hits=%0d bypass_misses=%0d extended_write=%0d",
          reads, writes, read_write_collisions, bypass_hits, bypass_misses, extended_write);
    end
`endif

endmodule
