// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// One SRAM row holds the predictions and usefulness counters for a bundle.
module bp_tage_table #(
  parameter int unsigned Columns = 8,
  parameter len5_config_pkg::tage_table_cfg_t Geometry = '{128, 8, 7, 3, 2},
  parameter int unsigned AgePeriod = 2048,
  localparam int unsigned Rows = Geometry.rows,
  localparam int unsigned CounterBits = Geometry.counter_bits,
  localparam int unsigned UsefulBits = Geometry.useful_bits,
  localparam int unsigned TagBits = Geometry.tag_bits,
  localparam int unsigned HistoryBits = Geometry.history_bits,
  localparam int unsigned RowBits = Rows > 1 ? $clog2(Rows) : 1,
  localparam int unsigned SlotBits = Columns > 1 ? $clog2(Columns) : 1,
  localparam type row_idx_t = logic [RowBits-1:0],
  localparam type slot_t = logic [SlotBits-1:0],
  localparam type tag_t = logic [TagBits-1:0],
  localparam type ctr_t = logic [CounterBits-1:0],
  localparam type useful_t = logic [UsefulBits-1:0],
  localparam type history_t = logic [HistoryBits-1:0],
  localparam type count_t = logic [$clog2(Columns+1)-1:0]
) (
  input  logic                                           clk_i,
  input  logic                                           rst_ni,

  // Prediction and speculative history
  input  logic                                           lookup_i,
  input  logic     [len5_pkg::ALEN-1:0]                  pc_i,
  input  logic     [       Columns-1:0]                  departing_i,
  input  logic                                           advance_i,
  input  count_t                                         count_i,
  input  logic                                           taken_i,
  input  logic                                           restore_i,
  input  history_t                                       restore_history_i,
  output logic     [       Columns-1:0]                  hit_o,
  output logic     [       Columns-1:0]                  allocatable_o,
  output logic     [       Columns-1:0][CounterBits-1:0] counter_o,
  output logic     [       Columns-1:0][ UsefulBits-1:0] useful_o,

  // Accepted training and bank selection
  input  logic                          train_i,
  output logic                          train_ready_o,
  input  logic                          update_i,
  input  logic                          allocate_i,
  input  logic                          clear_i,
  input  logic     [len5_pkg::ALEN-1:0] train_pc_i,
  input  history_t                      train_history_i,
  input  ctr_t                          train_counter_i,
  input  useful_t                       train_useful_i,
  input  logic                          train_taken_i,
  input  logic                          train_correct_i,
  input  logic                          train_alt_differs_i
);

  import len5_pkg::*;

  // -------------------------
  // PARAMETERS AND DATA TYPES
  // -------------------------
  localparam int unsigned BundleShift = ILEN_BIT_SUFF + $clog2(Columns);
  localparam int unsigned TagShift    = BundleShift + $clog2(Rows);
  localparam int unsigned AgeBits     = AgePeriod > 1 ? $clog2(AgePeriod) : 1;
  localparam int unsigned PlaneBits   = UsefulBits > 1 ? $clog2(UsefulBits) : 1;
  localparam ctr_t WeakTaken    = {1'b1, {(CounterBits - 1) {1'b0}}};
  localparam ctr_t WeakNotTaken = WeakTaken - 1'b1;

  typedef struct packed {
    logic valid;
    tag_t tag;
    ctr_t counter;
  } entry_t;

  typedef struct packed {
    entry_t  [Columns-1:0] entries;
    useful_t [Columns-1:0] useful;
  } row_t;

  typedef struct packed {
    row_idx_t row;
    slot_t    slot;
    entry_t   entry;
    useful_t  useful;
  } recent_t;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  // Lookup and training addresses
  // -----------------------------
  tag_t lookup_tag_fold, train_tag_fold, lookup_tag, train_tag, tag_q;
  row_idx_t lookup_row, train_row;
  slot_t train_slot;

  // SRAM access
  // -----------
  row_t read_data, write_data, write_mask;
  row_idx_t write_row;
  logic read_en, readable_q, write_en;

  // Initialization and periodic aging
  // ---------------------------------
  row_idx_t scrub_row_q, age_row_q;
  logic scrub_q, last_scrub_row;
  logic age_due, age_en, last_age_row;
  useful_t age_mask;
  logic [  AgeBits-1:0] age_ticks_q;
  logic [PlaneBits-1:0] age_plane_q;

  // Training bypass
  // ---------------
  recent_t recent_q[2], update;
  logic [1:0] recent_valid_q, recent_match;
  logic victim_q, recent_idx, recent_hit;

  // Counter update
  // --------------
  ctr_t old_counter, next_counter, initial_counter;
  useful_t old_useful, next_useful;
  logic provider_match, apply_update, apply_alloc, apply_clear;
  logic write_entry, train_write;

  // -----------
  // ROW AND TAG
  // -----------

  // Speculative history fold
  // ------------------------
  // Lookup uses the speculative history. Training rebuilds the same
  // hashes from the history saved for the branch.
  bp_history_fold #(
    .HistoryBits(HistoryBits),
    .FoldBits   (TagBits),
    .FetchWidth (Columns)
  ) u_tag_fold (
    .clk_i             (clk_i),
    .rst_ni            (rst_ni),
    .departing_i       (departing_i),
    .advance_i         (advance_i),
    .count_i           (count_i),
    .taken_i           (taken_i),
    .recover_i         (restore_i),
    .restored_history_i(restore_history_i),
    .fold_o            (lookup_tag_fold)
  );

  // Row index
  // ---------
  if (Rows > 1) begin : gen_index
    row_idx_t lookup_row_fold, train_row_fold;

    bp_history_fold #(
      .HistoryBits(HistoryBits),
      .FoldBits   (RowBits),
      .FetchWidth (Columns)
    ) u_idx_fold (
      .clk_i             (clk_i),
      .rst_ni            (rst_ni),
      .departing_i       (departing_i),
      .advance_i         (advance_i),
      .count_i           (count_i),
      .taken_i           (taken_i),
      .recover_i         (restore_i),
      .restored_history_i(restore_history_i),
      .fold_o            (lookup_row_fold)
    );

    // History bits one index width apart contribute to the same parity bit.
    if (HistoryBits <= RowBits) begin : gen_short_history
      assign train_row_fold = row_idx_t'(train_history_i);
    end else begin : gen_fold
      for (genvar i = 0; i < RowBits; i++) begin : gen_parity
        localparam int unsigned Taps = 1 + (HistoryBits - 1 - i) / RowBits;

        logic [Taps-1:0] taps;

        for (genvar j = 0; j < Taps; j++) begin : gen_tap
          assign taps[j] = train_history_i[i+j*RowBits];
        end

        assign train_row_fold[i] = ^taps;
      end
    end

    assign lookup_row = row_idx_t'(pc_i >> BundleShift) ^ lookup_row_fold;
    assign train_row  = row_idx_t'(train_pc_i >> BundleShift) ^ train_row_fold;
  end else begin : gen_one_row
    assign lookup_row = '0;
    assign train_row  = '0;
  end

  // Tag computation
  // ---------------
  // The tag uses the PC bits above the index and a separate history fold.
  if (HistoryBits <= TagBits) begin : gen_short_tag_history
    assign train_tag_fold = tag_t'(train_history_i);
  end else begin : gen_tag_fold
    for (genvar i = 0; i < TagBits; i++) begin : gen_parity
      localparam int unsigned Taps = 1 + (HistoryBits - 1 - i) / TagBits;

      logic [Taps-1:0] taps;

      for (genvar j = 0; j < Taps; j++) begin : gen_tap
        assign taps[j] = train_history_i[i+j*TagBits];
      end

      assign train_tag_fold[i] = ^taps;
    end
  end

  assign lookup_tag = tag_t'(pc_i >> TagShift) ^ lookup_tag_fold;
  assign train_tag  = tag_t'(train_pc_i >> TagShift) ^ train_tag_fold;
  assign train_slot = Columns == 1 ? '0 : slot_t'(train_pc_i >> ILEN_BIT_SUFF);

  // ------
  // LOOKUP
  // ------

  // SRAM read and tag register
  // --------------------------
  assign read_en = lookup_i && !scrub_q;

  // Hold the expected tag with its SRAM row. A lookup during scrub
  // invalidates the response even though the SRAM retains its old data.
  always_ff @(posedge clk_i) begin : lookup_tag_reg
    if (read_en) tag_q <= lookup_tag;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : lookup_valid_reg
    if (!rst_ni) readable_q <= 1'b0;
    else if (lookup_i) readable_q <= read_en;
  end

  // Prediction columns
  // ------------------
  for (genvar lane = 0; lane < Columns; lane++) begin : gen_prediction
    assign hit_o[lane]         = readable_q && read_data.entries[lane].valid && read_data.entries[lane].tag == tag_q;
    assign allocatable_o[lane] = readable_q && !hit_o[lane] && read_data.useful[lane] == '0;
    assign counter_o[lane]     = read_data.entries[lane].counter;
    assign useful_o[lane]      = read_data.useful[lane];
  end

  // --------
  // TRAINING
  // --------

  // Counter forwarding
  // ------------------
  // Match the physical column before checking the tag. A recent write
  // may have replaced the provider since the lookup.
  for (genvar i = 0; i < 2; i++) begin : gen_match
    assign recent_match[i] = recent_valid_q[i] &&
        recent_q[i].row == train_row && recent_q[i].slot == train_slot;
  end

  assign recent_hit = |recent_match;
  assign recent_idx = recent_hit ? recent_match[1] : victim_q;

  // On a bypass miss use the counters saved at prediction time.
  assign old_counter = recent_hit ? recent_q[recent_idx].entry.counter : train_counter_i;
  assign old_useful  = recent_hit ? recent_q[recent_idx].useful : train_useful_i;

  // Update enables
  // --------------
  // Reject a stale provider update or an allocation over a newly useful entry.
  assign provider_match = !recent_hit || (recent_q[recent_idx].entry.valid && recent_q[recent_idx].entry.tag == train_tag);
  assign train_ready_o  = !scrub_q;
  assign apply_update   = train_i && update_i && provider_match;
  assign apply_alloc    = train_i && allocate_i && (!recent_hit || old_useful == '0);
  assign apply_clear    = train_i && clear_i;
  assign write_entry    = apply_update || apply_alloc;
  assign train_write    = write_entry || apply_clear;

  // Direction counter
  // -----------------
  always_comb begin : direction_counter
    next_counter = old_counter;

    if (train_taken_i && !(&old_counter)) next_counter = old_counter + 1'b1;
    else if (!train_taken_i && (|old_counter)) next_counter = old_counter - 1'b1;
  end

  // Usefulness counter
  // ------------------
  // Only a disagreement with the alternate changes the provider's usefulness.
  always_comb begin : usefulness_counter
    next_useful = old_useful;

    if (train_alt_differs_i) begin
      if (train_correct_i && !(&old_useful)) next_useful = old_useful + 1'b1;
      else if (!train_correct_i && (|old_useful)) next_useful = old_useful - 1'b1;
    end
  end

  // New entry
  // ---------
  // SRAM and bypass receive the same entry. A new prediction starts weak.
  assign initial_counter      = train_taken_i ? WeakTaken : WeakNotTaken;
  assign update.row           = train_row;
  assign update.slot          = train_slot;
  assign update.entry.valid   = 1'b1;
  assign update.entry.tag     = train_tag;
  assign update.entry.counter = apply_alloc ? initial_counter : next_counter;
  assign update.useful        = apply_alloc ? '0 : next_useful;

  // ---------------
  // SRAM WRITE PORT
  // ---------------

  // Write arbitration
  // -----------------
  // Training takes priority over aging. A rejected update leaves the port free.
  assign age_due  = !scrub_q && age_ticks_q == AgeBits'(AgePeriod - 1);
  assign age_en   = age_due && !train_write;
  assign write_en = scrub_q || train_write || age_en;

  always_comb begin : write_address
    if (scrub_q) write_row = scrub_row_q;
    else if (age_en) write_row = age_row_q;
    else write_row = train_row;
  end

  // Column write mask
  // -----------------
  // Scrub clears the whole row. A failed allocation can clear a slot's
  // usefulness without overwriting its tag or direction counter.
  assign write_data.entries = scrub_q ? '0 : {Columns{update.entry}};
  assign write_data.useful  = scrub_q || age_en || apply_clear ? '0 : {Columns{update.useful}};

  // Aging clears the same usefulness bit in every column of the row.
  for (genvar i = 0; i < UsefulBits; i++) begin : gen_age_mask
    assign age_mask[i] = age_plane_q == PlaneBits'(i);
  end

  for (genvar lane = 0; lane < Columns; lane++) begin : gen_write_mask
    logic selected;

    assign selected                 = train_slot == slot_t'(lane);
    assign write_mask.entries[lane] = scrub_q || (write_entry && selected) ? '1 : '0;
    assign write_mask.useful[lane]  = age_en ? age_mask : {UsefulBits{scrub_q || selected}};
  end

  // Tagged table SRAM
  // -----------------
  sram_1r1w #(
    .Depth     (Rows),
    .Columns   ($bits(row_t)),
    .ColumnBits(1)
  ) u_table_mem (
    .clk_i       (clk_i),
    .read_en_i   (read_en),
    .read_addr_i (lookup_row),
    .read_data_o (read_data),
    .write_en_i  (write_en),
    .write_addr_i(write_row),
    .write_data_i(write_data),
    .write_mask_i(write_mask)
  );

  // ------------------------
  // INITIALIZATION AND AGING
  // ------------------------

  // Table initialization
  // --------------------
  assign last_scrub_row = scrub_row_q == row_idx_t'(Rows - 1);
  assign last_age_row   = age_row_q == row_idx_t'(Rows - 1);

  // Lookups and training resume after the last row has been cleared.
  always_ff @(posedge clk_i or negedge rst_ni) begin : scrub_active
    if (!rst_ni) scrub_q <= 1'b1;
    else if (last_scrub_row) scrub_q <= 1'b0;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : scrub_address
    if (!rst_ni) scrub_row_q <= '0;
    else if (scrub_q && !last_scrub_row) scrub_row_q <= scrub_row_q + 1'b1;
  end

  // Usefulness aging
  // ----------------
  // Hold the timer at the limit until the aging write goes through.
  always_ff @(posedge clk_i or negedge rst_ni) begin : age_timer
    if (!rst_ni) age_ticks_q <= '0;
    else if (age_en) age_ticks_q <= '0;
    else if (!scrub_q && !age_due) age_ticks_q <= age_ticks_q + 1'b1;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : age_address
    if (!rst_ni) age_row_q <= '0;
    else if (age_en && last_age_row) age_row_q <= '0;
    else if (age_en) age_row_q <= age_row_q + 1'b1;
  end

  // Visit every row before moving to the next usefulness bit.
  always_ff @(posedge clk_i or negedge rst_ni) begin : age_plane
    if (!rst_ni) age_plane_q <= '0;
    else if (age_en && last_age_row) begin
      if (age_plane_q == PlaneBits'(UsefulBits - 1)) age_plane_q <= '0;
      else age_plane_q <= age_plane_q + 1'b1;
    end
  end

  // ---------------
  // TRAINING BYPASS
  // ---------------

  // Validity and replacement
  // ------------------------
  // Refresh a bypass hit in place. Only a new column advances the victim.
  always_ff @(posedge clk_i or negedge rst_ni) begin : bypass_valid
    if (!rst_ni) recent_valid_q <= '0;
    else if (write_entry) recent_valid_q[recent_idx] <= 1'b1;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : bypass_replacement
    if (!rst_ni) victim_q <= 1'b0;
    else if (write_entry && !recent_hit) victim_q <= ~victim_q;
  end

  // Forwarded entries
  // -----------------
  // Keep forwarded usefulness consistent with clears and aging in SRAM.
  for (genvar i = 0; i < 2; i++) begin : gen_recent_write
    logic age_match;

    assign age_match = recent_valid_q[i] && recent_q[i].row == age_row_q;

    always_ff @(posedge clk_i) begin
      if (write_entry && recent_idx == 1'(i)) recent_q[i] <= update;
      else if (apply_clear && recent_match[i]) recent_q[i].useful <= '0;
      else if (age_en && age_match) recent_q[i].useful[age_plane_q] <= 1'b0;
    end
  end

  // ----------
  // STATISTICS
  // ----------
`ifndef SYNTHESIS
  bit bp_stats;
  logic bypass_access;

  // Count prediction writes separately from usefulness aging.
  longint unsigned reads, writes, read_write_collisions, bypass_hits, bypass_misses, age_write;
  longint unsigned stale_provider;
  longint unsigned age_deferred_cycles, age_delay, max_age_delay;

  initial bp_stats = $test$plusargs("bp_stats");

  assign bypass_access = train_i && (update_i || allocate_i || clear_i);

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) stale_provider <= 0;
    else if (bp_stats && train_i && update_i && recent_hit && recent_q[recent_idx].entry.tag != train_tag)
      stale_provider <= stale_provider + 1;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      reads                 <= 0;
      writes                <= 0;
      read_write_collisions <= 0;
      bypass_hits           <= 0;
      bypass_misses         <= 0;
      age_write             <= 0;
      age_deferred_cycles   <= 0;
      age_delay             <= 0;
      max_age_delay         <= 0;
    end else if (bp_stats) begin
      reads                 <= reads + 64'(read_en);
      writes                <= writes + 64'(write_entry);
      read_write_collisions <= read_write_collisions + 64'(read_en && write_entry && lookup_row == train_row);
      bypass_hits           <= bypass_hits + 64'(bypass_access && recent_hit);
      bypass_misses         <= bypass_misses + 64'(bypass_access && !recent_hit);
      age_write             <= age_write + 64'(age_en);

      if (age_due && !age_en) begin
        age_deferred_cycles <= age_deferred_cycles + 1;
        age_delay           <= age_delay + 1;

        if (age_delay >= max_age_delay) max_age_delay <= age_delay + 1;
      end else age_delay <= 0;
    end
  end

  final
    if (bp_stats) begin
      $display(
          "BP_BANK %m reads=%0d writes=%0d collisions=%0d bypass_hits=%0d bypass_misses=%0d age_write=%0d",
          reads, writes, read_write_collisions, bypass_hits, bypass_misses, age_write);
      $display("BP_BANK %m stale_provider=%0d", stale_provider);
      $display("BP_BANK %m age_deferred_cycles=%0d max_age_delay=%0d", age_deferred_cycles, max_age_delay);
    end
`endif

endmodule
