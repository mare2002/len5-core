// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module bp_history_ring_case #(
  parameter bit TestTage = 1'b1,
  parameter bit DefaultTage = 1'b0,
  parameter int unsigned Width = 8
) (
  input logic clk_i,
  output bit done_o
);
  import len5_config_pkg::*;
  localparam int unsigned HistoryBits = DefaultTage ? 64 : 11;

  function automatic len5_cfg test_config();
    len5_user_cfg_t user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.LEN5_MULTIPLE_ISSUES = Width;
    user_cfg.BP.DIR_PRED = TestTage ? BP_TAGE : BP_GSHARE;
    user_cfg.BP.HISTORY_BITS = HistoryBits;
    user_cfg.BP.DIR_ROWS = 8;
    if (!DefaultTage) begin
      user_cfg.BP.TAGE_N = 4;
      user_cfg.BP.TAGE_TABLES[0] = '{2, 1, 3, 3, 2};
      user_cfg.BP.TAGE_TABLES[1] = '{4, 3, 4, 3, 2};
      user_cfg.BP.TAGE_TABLES[2] = '{8, 7, 5, 3, 2};
      user_cfg.BP.TAGE_TABLES[3] = '{16, 11, 6, 3, 2};
    end
    if (!TestTage && Width > 1) user_cfg.BP.HISTORY_CAPACITY = 512;
    return build_config(user_cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  localparam int unsigned Windows = TestTage ? Cfg.BP.TAGE_N : 1;
  localparam int unsigned BundleBits = len5_pkg::ILEN_BIT_SUFF + $clog2(Width);
  typedef `LEN5_BP_PTR_T(Cfg) ptr_t;
  typedef `LEN5_BP_HISTORY_T(Cfg) history_t;
  typedef logic [$clog2(Width+1)-1:0] count_t;

  bit rst_n, advance, taken, restore, resolve, resolve_taken, check_hash;
  count_t count;
  ptr_t restore_ptr, resolve_ptr, train_ptr, lookup_ptr;
  logic [Windows-1:0][Width-1:0] departing;
  history_t repaired, training_window, expected_lookup, expected_train;
  logic [63:0] lookup_pc, train_pc;
  fetch_pkg::target_training_t training;
  logic train_ready;

  assign training = '{valid: restore, pc: train_pc, kind: fetch_pkg::CF_BRANCH,
                      taken: resolve_taken, default: '0};
  bp_history_ring #(.Len5Cfg(Cfg)) u_ring (
    .clk_i, .rst_ni(rst_n), .advance_i(advance), .count_i(count), .taken_i(taken),
    .restore_i(restore), .restore_ptr_i(restore_ptr), .resolve_i(resolve),
    .resolve_ptr_i(resolve_ptr), .resolve_taken_i(resolve_taken), .train_ptr_i(train_ptr),
    .lookup_ptr_o(lookup_ptr), .restored_history_o(repaired),
    .train_history_o(training_window), .departing_o(departing)
  );

  function automatic int unsigned direct_hash(history_t history, int n, int width);
    int unsigned hash_value = 0;
    for (int i = 0; i < n; i++)
      if (history[i]) hash_value ^= 32'd1 << (i % width);
    return hash_value;
  endfunction

  if (TestTage) begin : gen_tage
    bp_tage #(.Len5Cfg(Cfg)) u_predictor (
      .clk_i, .rst_ni(rst_n), .lookup_i(1'b1), .lookup_pc_i(lookup_pc), .departing_i(departing),
      .train_history_i(training_window), .advance_i(advance), .count_i(count), .taken_i(taken),
      .restore_i(restore), .restore_history_i(repaired), .meta_o(), .taken_o(),
      .train_valid_i(restore), .train_ready_o(train_ready), .train_meta_i('0), .train_i(training)
    );
    for (genvar i = 0; i < Windows; i++) begin : gen_check
      localparam tage_table_cfg_t Geo = Cfg.BP.TAGE_TABLES[i];
      localparam int unsigned IndexBits = $clog2(Geo.rows);
      localparam int unsigned TagShift = BundleBits + IndexBits;
      always @(posedge clk_i) if (check_hash) begin
        assert (int'(u_predictor.gen_table[i].u_table.lookup_row) ==
            ((int'(lookup_pc >> BundleBits) ^ direct_hash(expected_lookup, Geo.history_bits, IndexBits)) &
             (Geo.rows-1))) else $fatal(1, "TAGE bank %0d prediction row", i);
        assert (int'(u_predictor.gen_table[i].u_table.train_row) ==
            ((int'(train_pc >> BundleBits) ^ direct_hash(expected_train, Geo.history_bits, IndexBits)) &
             (Geo.rows-1))) else $fatal(1, "TAGE bank %0d training row", i);
        assert (int'(u_predictor.gen_table[i].u_table.train_tag) ==
            ((int'(train_pc >> TagShift) ^ direct_hash(expected_train, Geo.history_bits, Geo.tag_bits)) &
             ((1 << Geo.tag_bits)-1))) else $fatal(1, "TAGE bank %0d training tag", i);
        #1;
        assert (int'(u_predictor.gen_table[i].u_table.tag_q) ==
            ((int'(lookup_pc >> TagShift) ^ direct_hash(expected_lookup, Geo.history_bits, Geo.tag_bits)) &
             ((1 << Geo.tag_bits)-1))) else $fatal(1, "TAGE bank %0d prediction tag", i);
      end
    end
  end else begin : gen_gshare
    bp_gshare #(.Len5Cfg(Cfg)) u_predictor (
      .clk_i, .rst_ni(rst_n), .lookup_i(1'b1), .lookup_pc_i(lookup_pc), .departing_i(departing[0]),
      .train_history_i(training_window), .advance_i(advance), .count_i(count), .taken_i(taken),
      .restore_i(restore), .restore_history_i(repaired), .meta_o(), .taken_o(),
      .train_valid_i(restore), .train_ready_o(train_ready), .train_meta_i('0), .train_i(training)
    );
    always @(posedge clk_i) if (check_hash) begin
      assert (int'(u_predictor.row) ==
          ((int'(lookup_pc >> BundleBits) ^ direct_hash(expected_lookup, HistoryBits, 3)) & 7))
          else $fatal(1, "GShare prediction row, pos=%0d count=%0d taken=%b history=%h pc=%h row=%h fold=%h departing=%b",
              position, count, taken, expected_lookup, lookup_pc, u_predictor.row,
              u_predictor.gen_fold.folded, departing);
      assert (int'(u_predictor.train_row) ==
          ((int'(train_pc >> BundleBits) ^ direct_hash(expected_train, HistoryBits, 3)) & 7))
          else $fatal(1, "GShare training row");
    end
  end

  // An ordinal and a full-history log model each reference independently of ring addresses.
  history_t reference[8192];
  int position;
  int unsigned rng = 32'h3572_8801 + Width;
  int wraps, repairs, multi_append, held;

  initial begin
    reference[0] = '0;
    repeat (2) @(negedge clk_i);
    rst_n = 1;
    repeat (DefaultTage ? 260 : 20) @(negedge clk_i);
    for (int trial = 0; trial < 1800; trial++) begin
      int train_at, restore_at, next_position;
      rng ^= rng << 13;
      rng ^= rng >> 17;
      rng ^= rng << 5;
      restore = position > 16 && trial % 17 == 16;
      advance = trial % 7 != 0;
      count = count_t'(rng % (Width+1));
      taken = count != 0 && rng[2];
      train_at = (position > 12) ? position - 1 - int'(rng[15:13]) : 0;
      restore_at = restore ? position - 1 - int'(rng[18:17]) : position;
      restore_ptr = ptr_t'(restore_at);
      train_ptr = ptr_t'(train_at);
      expected_train = reference[train_at];
      resolve = restore && trial % 3 != 0;
      resolve_ptr = ptr_t'(restore_at-1);
      resolve_taken = !reference[restore_at][0];
      lookup_pc = 64'(rng) << 2;
      train_pc = 64'(rng ^ 32'h5e47_1239) << 2;
      if (restore) begin
        repairs++;
        next_position = restore_at;
        if (resolve) reference[next_position][0] = resolve_taken;
      end else begin
        next_position = position + (advance ? int'(count) : 0);
        if (!advance) held++;
        if (next_position > position + 1) multi_append++;
        for (int i = position+1; i <= next_position; i++)
          reference[i] = (reference[i-1] << 1) | history_t'(taken && i == next_position);
      end
      assert (next_position < $size(reference));
      if (next_position / Cfg.BP.HISTORY_CAPACITY > position / Cfg.BP.HISTORY_CAPACITY) wraps++;
      expected_lookup = reference[next_position];
      check_hash = 1;
      #2;
      assert (lookup_ptr == ptr_t'(next_position) && training_window == expected_train)
          else $fatal(1, "bad pointer or retained training window, trial %0d", trial);
      if (restore) begin
        assert (repaired == expected_lookup) else $fatal(1, "bad recovery window");
        assert (train_ready) else $fatal(1, "recovery blocked concurrent training");
      end
      @(negedge clk_i);
      position = next_position;
    end
    assert (wraps > 1 && repairs > 1 && held > 0 && (Width == 1 || multi_append > 0));
    check_hash = 0;
    $display("PASS %s history ring, width %0d, %0d history bits, %0d wraps and %0d repairs",
        TestTage ? "TAGE" : "GShare", Width, HistoryBits, wraps, repairs);
    done_o = 1;
  end
endmodule

module bp_history_ring_tb;
  bit clk;
  always #5 clk = ~clk;
  wire [3:0] done;
  bp_history_ring_case #(.Width(8)) u_tage (.clk_i(clk), .done_o(done[0]));
  bp_history_ring_case #(.TestTage(0), .Width(1)) u_gshare_narrow (.clk_i(clk), .done_o(done[1]));
  bp_history_ring_case #(.TestTage(0), .Width(4)) u_gshare_wide (.clk_i(clk), .done_o(done[2]));
  bp_history_ring_case #(.DefaultTage(1)) u_default_tage (.clk_i(clk), .done_o(done[3]));
  initial begin
    wait (&done);
    $finish;
  end
  initial #22000 $fatal(1, "history ring test timed out");
endmodule
