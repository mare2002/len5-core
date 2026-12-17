// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

module bp_ras_tb;
  import len5_config_pkg::*;
  import fetch_pkg::*;

  function automatic len5_cfg config_for_test();
    len5_user_cfg_t user_cfg;
    len5_cfg cfg;
    user_cfg = DEFAULT_LEN5_USER_CFG;
    user_cfg.RAS_DEPTH = 4;
    cfg = build_config(user_cfg);
    cfg.CFI_ID_BITS = 5;
    return cfg;
  endfunction

  localparam len5_cfg Cfg = config_for_test();
  typedef `LEN5_RAS_CHECKPOINT_T(Cfg) checkpoint_t;
  typedef `LEN5_CFI_ID_T(Cfg) id_t;

  bit clk, rst_n;
  always #5 clk = ~clk;

  ras_action_t action;
  bit accept, restore;
  logic valid;
  id_t id, safe, cut;
  logic [63:0] top, link;
  checkpoint_t post, saved, repair;

  bp_ras #(.Len5Cfg(Cfg)) dut (
    .clk_i(clk), .rst_ni(rst_n), .valid_o(valid), .top_o(top),
    .accept_i(accept), .action_i(action), .action_id_i(id), .link_i(link),
    .checkpoint_o(post), .safe_frontier_i(safe), .restore_i(restore),
    .restore_cut_i(cut), .restore_checkpoint_i(repair)
  );

  task automatic step(ras_action_t op, id_t writer, logic [63:0] next_link);
    action = op;
    id = writer;
    link = next_link;
    accept = 1;
    @(negedge clk);
    accept = 0;
  endtask

  task automatic roll_back(id_t boundary, checkpoint_t checkpoint);
    cut = boundary;
    repair = checkpoint;
    restore = 1;
    @(negedge clk);
    restore = 0;
  endtask

  initial begin
    action = RAS_NONE;
    safe = 5'd27;
    repeat (2) @(negedge clk);
    rst_n = 1;
    step(RAS_POP, 5'd28, '0);
    assert (!valid);

    step(RAS_PUSH, 5'd29, 64'h100);
    step(RAS_PUSH, 5'd30, 64'h200);
    step(RAS_PUSH, 5'd31, 64'h300);
    step(RAS_PUSH, 5'd0, 64'h400);
    action = RAS_NONE;
    #1;
    assert (valid && top == 64'h400);
    saved = post;
    saved.action = 1;
    safe = 5'd0;
    step(RAS_PUSH, 5'd1, 64'h500);
    step(RAS_PUSH, 5'd2, 64'h600);
    roll_back(5'd0, saved);
    #1;
    assert (valid && top == 64'h400);
    step(RAS_POP, 5'd1, '0);
    assert (valid && top == 64'h300);
    step(RAS_POP, 5'd2, '0);
    assert (!valid);
    step(RAS_POP_PUSH, 5'd3, 64'h700);
    assert (valid && top == 64'h700);
    roll_back(5'd0, saved);
    assert (valid && top == 64'h400);
    step(RAS_POP, 5'd1, '0);
    assert (valid && top == 64'h300); // Repeated repair preserves the untouched entry.
    step(RAS_POP, 5'd2, '0);
    step(RAS_POP, 5'd3, '0);
    step(RAS_POP, 5'd4, '0);
    assert (!valid);
    $display("PASS RAS circular wrap, overflow, holes, coroutine hint and repeated repair");
    $finish;
  end
endmodule
