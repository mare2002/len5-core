// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module fetch_compact_targets_tb;
  import fetch_pkg::*;
  import len5_pkg::*;
  import len5_config_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.LEN5_MULTIPLE_ISSUES = 8;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_FETCH_TARGETS_T(Cfg) targets_t;
  typedef `LEN5_FETCH_STEERING_T(Cfg, targets_t) steering_t;
  bit clk, rst_n, ready, first_taken, first_extended;
  logic [2:0] first;
  logic [7:0] active, ext, taken, delivered;
  logic [63:0] followed, base, successor;
  logic redirect, discard;
  aligned_pc_t far_target, indirect;
  short_prediction_t [7:0] primary, l0;
  short_prediction_t followed_pred;
  instr_t [7:0] instr;
  steering_t steering;
  always #5 clk = ~clk;

  fetch_target_encoder #(.Len5Cfg(Cfg)) u_encoder (
    .active_i(active), .primary_i(primary), .l0_i(l0), .extended_i(ext),
    .extended_target_i(far_target), .first_taken_i(first_taken), .first_slot_i(first),
    .first_pred_i(followed_pred), .first_extended_i(first_extended),
    .followed_i(followed[63:2]), .steering_o(steering)
  );

  fetch_prediction_unit #(.Len5Cfg(Cfg)) u_final (
    .clk_i(clk), .rst_ni(rst_n), .flush_i(1'b0), .instr_valid_i(1'b1), .issue_ready_i(ready),
    .instr_i(instr), .valid_instr_i(active), .except_raised_i('0), .bundle_pc_i(base),
    .steering_i(steering), .dir_valid_i('1), .dir_taken_i('0),
    .action_id_i('0), .safe_frontier_i('1), .restore_ras_i(1'b0), .restore_cut_i('0),
    .restore_ras_checkpoint_i('0), .ras_checkpoint_o(), .history_count_o(), .history_taken_o(),
    .valid_instr_o(delivered), .taken_o(taken), .indirect_target_o(indirect),
    .redirect_valid_o(redirect), .discard_younger_o(discard),
    .redirect_pc_o(successor)
  );

  task automatic check(target_format_t format, logic [63:0] expected, logic [7:0] exits,
                       logic [7:0] mask);
    for (int accept = 0; accept <= 1; accept++) begin
      ready = 1'(accept);
      #1;
      assert (steering.targets.format == format && successor == expected &&
          taken == exits && delivered == mask && redirect == (followed != expected) &&
          discard == (ready && redirect))
        else $fatal(1, "format %d, expected %h, got %h, followed %h", format, expected, successor, followed);
      if (|exits[7:6])
        assert ({indirect, 2'b0} == expected);
    end
  endtask

  initial begin
    assert ($bits(targets_t) == 78 && $bits(steering_t) == 91);
    base = 64'hffff_ffff_ffff_f000;
    active = 8'b1111_1100;
    instr = {8{32'h00000013}};
    instr[2].raw = 32'h00000463; // The advanced predictor reverses the early taken branch.
    instr[7].raw = 32'h00010067;
    first_taken = 1;
    first = 2;
    primary[2] = '{hit:1, taken:1, kind:CF_BRANCH, offset:11'd1023};
    followed_pred = primary[2];
    primary[0] = '{hit:1, taken:1, kind:CF_JALR, offset:11'd17}; // Before entry.
    primary[7] = '{hit:1, taken:1, kind:CF_JALR, offset:11'd1018};
    followed = 4; // slot 2 + 4092 and slot 7 + 4072 wrap to the same RV64 address.
    repeat (2) @(negedge clk);
    rst_n = 1;
    check(FIRST_SHORT_ALT_SHORT, 4, 'h80, 'hfc);
    assert (steering.targets.alternate_slot == 7);
    primary[7].offset = 11'd1023;
    check(FIRST_SHORT_ALT_SHORT, 24, 'h80, 'hfc);
    primary[7].offset = 11'h400;
    check(FIRST_SHORT_ALT_SHORT, 64'hffff_ffff_ffff_e01c, 'h80, 'hfc);

    far_target = 62'h2389_1234_5678_9abc;
    ext[7] = 1;
    check(FIRST_SHORT_ALT_FULL, {far_target, 2'b00}, 'h80, 'hfc);
    first_taken = 0;  // Sequential first plus full alternate.
    followed = base + 32;
    check(FIRST_SHORT_ALT_FULL, {far_target, 2'b00}, 'h80, 'hfc);

    // An older short prediction and newer full prediction can name the same slot.
    first_taken = 1;
    first = 7;
    followed_pred = primary[7];
    followed = base + 28 - 4096;
    check(FIRST_SHORT_ALT_FULL, {far_target, 2'b00}, 'h80, 'hfc);
    first_extended = 1;
    followed = {far_target, 2'b00};
    check(FIRST_FULL_NO_ALT, followed, 'h80, 'hfc);

    // The full first is still in wide_data when the alternate occupies short_data.
    first = 2;
    followed_pred.kind = CF_JAL;
    ext = 8'h04;
    check(FIRST_FULL_ALT_SHORT, base + 28 - 4096, 'h80, 'hfc);

    // The decoded J displacement exceeds the entire BTB displacement range.
    first_extended = 0;
    followed_pred = primary[2];
    followed = 4;
    instr[2].raw = 32'h0000106f; // jal x0,+4096
    check(FIRST_SHORT_ALT_SHORT, 8, 'h04, 'h04);
    primary = '0;
    ext = '0;
    first_taken = 0;
    instr = {8{32'h00000013}};
    followed = base + 32;
    check(FIRST_FULL_NO_ALT, followed, 0, 'hfc);

    // A zero-offset return prefers a live link over the cached target.
    @(negedge clk);
    active = 8'h80;
    instr[7].raw = 32'h00008067; // jalr x0,0(x1)
    primary[7] = '{hit:1, taken:1, kind:CF_JALR, offset:'0};
    ext = 'h80;
    check(FIRST_SHORT_ALT_FULL, {far_target, 2'b00}, 'h80, 'h80);
    @(negedge clk);
    active = 8'h01;
    instr[0].raw = 32'h008000ef; // Return address is base + 4.
    @(negedge clk);
    active = 8'h80;
    check(FIRST_SHORT_ALT_FULL, base + 4, 'h80, 'h80);

    // A nonzero offset uses the cached target but still consumes the link.
    @(negedge clk);
    active = 8'h01;
    @(negedge clk);
    active = 8'h80;
    instr[7].raw = 32'h00408067; // jalr x0,4(x1)
    check(FIRST_SHORT_ALT_FULL, {far_target, 2'b00}, 'h80, 'h80);
    @(negedge clk);
    instr[7].raw = 32'h00008067;
    check(FIRST_SHORT_ALT_FULL, {far_target, 2'b00}, 'h80, 'h80);

    // Without a cached target, resume at the next instruction after JALR.
    @(negedge clk);
    active = 8'h01;
    instr[0].raw = 32'h008002ef; // jal x5,+8
    @(negedge clk);
    active = 8'hc0;
    instr[6].raw = 32'hffc28067; // jalr x0,-4(x5)
    check(FIRST_SHORT_ALT_FULL, base + 28, '0, 'h40);
    @(negedge clk);
    instr[6].raw = 32'h00028067; // jalr x0,0(x5)
    check(FIRST_SHORT_ALT_FULL, base + 28, '0, 'h40);
    @(negedge clk);
    active = 8'h01;
    @(negedge clk);
    active = 8'hc0;
    check(FIRST_SHORT_ALT_FULL, base + 4, 'h40, 'h40);

    // A pop followed by a push still saves the new link on a cached prediction.
    @(negedge clk);
    active = 8'h01;
    @(negedge clk);
    active = 8'hc0;
    instr[6].raw = 32'h800280e7; // jalr x1,-2048(x5)
    primary[6] = '{hit:1, taken:1, kind:CF_JALR, offset:11'd2};
    check(FIRST_SHORT_ALT_SHORT, base + 32, 'h40, 'h40);
    @(negedge clk);
    instr[6].raw = 32'h00008067;
    check(FIRST_SHORT_ALT_SHORT, base + 28, 'h40, 'h40);
    @(negedge clk);
    check(FIRST_SHORT_ALT_SHORT, base + 32, 'h40, 'h40);

    $display("PASS compact targets: four formats, accepted/stalled correction, boundaries and aliases");
    $finish;
  end
endmodule
