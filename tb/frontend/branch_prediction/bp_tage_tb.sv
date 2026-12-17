// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

module bp_tage_tb;
  import len5_config_pkg::*;
  import fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.LEN5_MULTIPLE_ISSUES = 2;
    cfg.BP.DIR_PRED = BP_TAGE;
    cfg.BP.DIR_ROWS = 1;
    cfg.BP.TAGE_N = 1;
    cfg.BP.TAGE_TABLES[0] = '{1, 3, 3, 3, 2};
    cfg.BP.HISTORY_BITS = 3;
    return build_config(cfg);
  endfunction
  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_BP_META_T(Cfg) meta_t;

  bit clk, rst_n;
  always #5 clk = ~clk;

  bit lookup, train_valid;
  logic train_ready;
  logic [63:0] lookup_pc;
  logic [2:0] history;
  logic [1:0] taken;
  meta_t [1:0] metadata;
  meta_t train_metadata, older_provider;
  target_training_t train;
  wire [3:0] policy_done;

  for (genvar i = 0; i < 4; i++) begin : gen_policy
    bp_tage_provider_case #(
      .Policy(tage_weak_policy_t'(i))
    ) u_policy (
      .clk_i (clk),
      .done_o(policy_done[i])
    );
  end

  bp_tage #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .lookup_i(lookup), .lookup_pc_i(lookup_pc),
    .departing_i('0), .train_history_i(history), .advance_i(1'b0), .count_i('0), .taken_i(1'b0),
    .restore_i(lookup), .restore_history_i(history), .meta_o(metadata), .taken_o(taken),
    .train_valid_i(train_valid), .train_ready_o(train_ready),
    .train_meta_i(train_metadata), .train_i(train)
  );

  task automatic predict(logic [63:0] pc, logic [2:0] h);
    lookup_pc = pc;
    history = h;
    lookup = 1;
    @(negedge clk);
    lookup = 0;
  endtask

  task automatic update(logic [63:0] pc, bit outcome, meta_t saved);
    train = '{valid: 1'b1, kind: CF_BRANCH, pc: pc, taken: outcome, target: '0};
    train_metadata = saved;
    train_valid = 1;
    #1;
    assert (train_ready);
    @(negedge clk);
    train_valid = 0;
  endtask

  initial begin
    assert (Cfg.BP.TAGE_WEAK_POLICY == TAGE_WEAK_BIM);
    repeat (2) @(negedge clk);
    rst_n = 1;
    repeat (2) @(negedge clk);

    predict(64'h0, 3'b000);
    assert (metadata[0].dir_valid && metadata[0].dir_counter == 2'b10);
    assert (!metadata[0].tage_provider_valid && metadata[0].tage_alloc_valid && taken == 2'b11);

    update(64'h0, 1'b0, metadata[0]);
    predict(64'h0, 3'b000);
    assert (taken == 2'b10 && metadata[0].tage_provider_valid && metadata[0].tage_counter == 3);
    older_provider = metadata[0];

    update(64'h0, 1'b0, older_provider);
    predict(64'h0, 3'b000);
    assert (metadata[0].tage_counter == 2 && taken == 2'b10);

    // Row is constant. PC bundle number 1 XOR history 0 has a different tag.
    predict(64'h8, 3'b000);
    assert (!metadata[0].tage_provider_valid && metadata[0].tage_alloc_valid);
    update(64'h8, 1'b1, metadata[0]);
    update(64'h0, 1'b0, older_provider);
    predict(64'h8, 3'b000);
    assert (metadata[0].tage_provider_valid && metadata[0].tage_counter == 4);
    predict(64'h0, 3'b000);
    assert (!metadata[0].tage_provider_valid);

    // Same hash as the new allocation, independent of the original lookup PC.
    predict(64'h0, 3'b001);
    assert (metadata[0].tage_provider_valid && metadata[0].tage_counter == 4);
    assert (!metadata[1].tage_provider_valid && taken[1] == 1'b1);
    $display("PASS TAGE allocation, weak alternate, hash, column isolation and stale provider");
    wait (&policy_done);
    $finish;
  end
endmodule

module bp_tage_provider_case #(
  parameter len5_config_pkg::tage_weak_policy_t Policy = len5_config_pkg::TAGE_WEAK_BIM
) (
  input  bit clk_i,
  output bit done_o
);
  import len5_config_pkg::*;
  import fetch_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.LEN5_MULTIPLE_ISSUES = 1;
    cfg.BP.DIR_PRED = BP_TAGE;
    cfg.BP.DIR_ROWS = 1;
    cfg.BP.TAGE_N = 2;
    cfg.BP.TAGE_WEAK_POLICY = Policy;
    cfg.BP.TAGE_TABLES[0] = '{1, 1, 3, 3, 2};
    cfg.BP.TAGE_TABLES[1] = '{2, 3, 3, 3, 2};
    cfg.BP.HISTORY_BITS = 3;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  localparam bit KeepWeakTagged = Policy inside {TAGE_ALWAYS_PROVIDER, TAGE_WEAK_BIM};
  typedef `LEN5_BP_META_T(Cfg) meta_t;
  bit rst_n, lookup, train_valid;
  logic ready, taken;
  logic [2:0] history;
  target_training_t outcome;
  meta_t predicted, train_meta, seed, short_provider;

  bp_tage #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk_i), .rst_ni(rst_n), .lookup_i(lookup), .lookup_pc_i('0),
    .departing_i('0), .train_history_i(history), .advance_i(1'b0), .count_i('0), .taken_i(1'b0),
    .restore_i(lookup), .restore_history_i(history), .meta_o(predicted), .taken_o(taken),
    .train_valid_i(train_valid), .train_ready_o(ready), .train_meta_i(train_meta),
    .train_i(outcome)
  );

  task automatic read_history(logic [2:0] original_history);
    history = original_history;
    lookup = 1;
    @(negedge clk_i);
    lookup = 0;
  endtask

  task automatic confirm(meta_t snapshot, bit actual_taken);
    outcome = '{valid: 1'b1, kind: CF_BRANCH, taken: actual_taken, default: '0};
    train_meta = snapshot;
    train_valid = 1;
    #1;
    assert (ready);
    @(negedge clk_i);
    train_valid = 0;
  endtask

  initial begin
    repeat (2) @(negedge clk_i);
    rst_n = 1;
    repeat (2) @(negedge clk_i);
    read_history(0);
    assert (taken && !predicted.tage_provider_valid);
    // Emulate the legal cold-start allocation choice of the short bank.
    seed = predicted;
    seed.tage_alloc = 0;
    confirm(seed, 0);
    read_history(0);
    assert (!taken && predicted.tage_provider_valid && predicted.tage_provider == 0);
    assert (predicted.tage_alloc_valid && predicted.tage_alloc == 1);
    confirm(predicted, 1);

    // History 010 has the same short tag as 000 and a distinct long tag.
    read_history(2);
    assert (predicted.tage_provider == 0);
    short_provider = predicted;
    confirm(predicted, 0);
    read_history(2);
    confirm(predicted, 0);
    read_history(0);
    assert (predicted.tage_provider == 1 && predicted.tage_counter == 4 && predicted.tage_useful == 0);
    assert (taken == KeepWeakTagged && predicted.tage_alternate_differs == KeepWeakTagged);
    confirm(predicted, 1);
    read_history(0);
    assert (predicted.tage_provider == 1 && predicted.tage_counter == 5 && taken &&
        predicted.tage_alternate_differs);
    confirm(predicted, 1);
    read_history(0);
    assert (predicted.tage_counter == 6 && predicted.tage_useful == (KeepWeakTagged ? 2 : 1));
    $display("PASS TAGE longest provider, tagged alternate and usefulness updates");

    // The one-row bank finishes scrub one clock earlier. Keep it busy while the
    // two-row bank ages on the following clock of the same training stream.
    wait (dut.gen_table[0].u_table.age_due);
    @(negedge clk_i);
    history = 2;
    repeat (3) confirm(short_provider, short_provider.tage_direction);
    assert (dut.gen_table[0].u_table.age_plane_q == 0 && dut.gen_table[1].u_table.age_row_q == 1);
    @(negedge clk_i);
    assert (dut.gen_table[0].u_table.age_plane_q == 1);
    $display("PASS TAGE trains a busy bank while another bank ages");

    // Two histories share the BIM but occupy different rows of the long
    // bank. Leave the short bank empty so the BIM is the only alternate.
    rst_n = 0;
    repeat (2) @(negedge clk_i);
    rst_n = 1;
    repeat (2) @(negedge clk_i);

    for (int h = 0; h < 2; h++) begin
      read_history(3'(h));
      assert (!predicted.tage_provider_valid && predicted.tage_alloc_valid && taken != h[0]);
      seed = predicted;
      seed.tage_alloc = 1;
      confirm(seed, h[0]);
    end

    read_history(0);
    assert (predicted.tage_provider_valid && predicted.tage_counter == 3 && predicted.tage_useful == 0);
    assert (predicted.dir_counter == 2 && taken == (Policy != TAGE_ALWAYS_PROVIDER));
    confirm(predicted, 0);

    // Build usefulness on correct disagreements, then bring the counter
    // back to weakly not taken while retaining nonzero usefulness.
    repeat (3) begin
      read_history(1);
      confirm(predicted, 1);
      read_history(0);
      assert (!taken && predicted.dir_counter == 2);
      confirm(predicted, 0);
    end

    repeat (3) begin
      read_history(0);
      confirm(predicted, 1);
    end

    read_history(0);
    assert (predicted.tage_provider_valid && predicted.tage_counter == 3 && predicted.tage_useful == 1);
    assert (predicted.dir_counter == 3 && taken == (Policy inside {TAGE_WEAK_BIM, TAGE_WEAK_ALTERNATE}));

    // Install a taken alternate without disturbing the useful long hit.
    repeat (2) begin
      read_history(1);
      confirm(predicted, 0);
    end

    read_history(2);
    assert (!taken && !predicted.tage_provider_valid && predicted.tage_alloc_valid);
    seed = predicted;
    seed.tage_alloc = 0;
    confirm(seed, 1);

    read_history(0);
    assert (dut.hit[0] == 2'b11 && predicted.tage_provider == 1 && predicted.tage_useful == 1);
    assert (predicted.tage_counter == 3 && taken == (Policy == TAGE_WEAK_ALTERNATE));
    $display("PASS TAGE weak provider policy %0d", Policy);
    done_o = 1;
  end
  initial #25000 $fatal(1, "TAGE multi-provider timeout");
endmodule
