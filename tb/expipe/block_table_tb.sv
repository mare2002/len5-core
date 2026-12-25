// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module block_table_tb #(
  parameter int unsigned Policy = 0,
  parameter bit Hpm = 0
);
  import len5_config_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg config_for_test();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH = 4;
    cfg.BB_COMMIT_EN = 1;
    cfg.BB_DEPTH = 4;
    cfg.BB_MAX_INSTR = 4;
    cfg.BB_MERGE_MODE = Policy;
    cfg.LEN5_CSR_HPMCOUNTERS_EN = Hpm;
    cfg.STBUFF_DEPTH = 2;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = config_for_test();
  typedef `LEN5_BB_IDX_T(Cfg) slot_t;
  typedef `LEN5_BB_COUNT_T(Cfg) count_t;
  typedef `LEN5_BB_EVENT_T(Cfg) bb_event_t;
  typedef `LEN5_RAS_CHECKPOINT_T(Cfg) ras_t;
  typedef `LEN5_CFI_ID_T(Cfg) cfi_t;

  bit clk, rst_n, flush, active, drain;
  logic [3:0] accepted, ready, first;
  slot_t [3:0] slots;
  logic [3:0][63:0] pc;
  comm_type_t [3:0] kind;
  ras_t [3:0] ras;
  cfi_t [3:0] cfi;
  logic complete, fault, resolved, redirect, empty, replay;
  slot_t completed;
  bb_event_t ev;
  count_t total, originals;
  retirement_pending_t effects;
  wire [31:0] pending = effects.total;
  count_t [3:0] classes;
  logic [63:0] restart;
  flags_t flags, received;
  int commits, retired, merges;

  typedef `LEN5_BP_PTR_T(Cfg) ptr_t;
  logic [63:0] saved_pc[4], next_pc[4];
  ras_t saved_ras[4], next_ras[4], published_ras;
  logic [3:0] write_pc, write_ras;
  cfi_t published_cfi;
  ptr_t published_ptr;

  for (genvar i = 0; i < 4; i++) begin : gen_checkpoint
    always_ff @(posedge clk) begin
      if (write_pc[i]) saved_pc[i] <= next_pc[i];
      if (write_ras[i]) saved_ras[i] <= next_ras[i];
    end
  end

  block_table #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i           (clk),
    .rst_ni          (rst_n),
    .flush_i         (flush),
    .active_i        (active),
    .drain_i         (drain),
    .accept_i        (accepted),
    .class_i         (kind),
    .pc_i            (pc),
    .ras_i           (ras),
    .cfi_i           (cfi),
    .ready_o         (ready),
    .slot_o          (slots),
    .first_o         (first),
    .complete_i      (complete),
    .complete_slot_i (completed),
    .fault_i         (fault),
    .resolved_i      (resolved),
    .redirect_i      (redirect),
    .flags_i         (flags),
    .pc_read_i       (saved_pc),
    .pc_write_o      (next_pc),
    .pc_we_o         (write_pc),
    .ras_read_i      (saved_ras),
    .ras_write_o     (next_ras),
    .ras_we_o        (write_ras),
    .confirmed_cfi_i ('1),
    .publish_cfi_o   (published_cfi),
    .publish_ptr_o   (published_ptr),
    .confirmed_ptr_i ('0),
    .confirmed_ras_i ('0),
    .branch_ptr_o    (),
    .branch_id_o     (),
    .branch_ras_o    (),
    .publish_ras_o   (published_ras),
    .conditional_o   (),
    .event_o         (ev),
    .empty_o         (empty),
    .replay_o        (replay),
    .replay_pc_o     (restart),
    .total_o         (total),
    .originals_o     (originals),
    .pending_o       (effects),
    .classes_o       (classes),
    .flags_o         (received)
  );

  task automatic tick();
    #1;
    if (ev.publish) begin
      commits++;
      retired += int'(total);
    end
    if (ev.combine) merges++;
    if (Policy == BB_MERGE_OFF || !active) assert (!ev.combine);
    clk = 1;
    #1 clk = 0;
    #1;
    accepted = '0;
    complete = 0;
    resolved = 0;
    redirect = 0;
    fault = 0;
    flags = '0;
    #1;
  endtask

  task automatic finish_slot(slot_t slot, bit branch = 0);
    complete = 1;
    completed = slot;
    resolved = branch;
    tick();
  endtask

  wire [3:0] widths_done;

  if (Policy == BB_MERGE_OFF) begin : gen_widths
    for (genvar i = 0; i < 4; i++) begin : gen_case
      block_width_case #(
        .Width(1 << i)
      ) u_width (
        .done_o(widths_done[i])
      );
    end
  end else begin : gen_skip
    assign widths_done = '1;
  end

  initial begin
    accepted = '0;
    completed = '0;
    complete = 0;
    resolved = 0;
    redirect = 0;
    fault = 0;
    flags = '0;
    active = 1;
    drain = 0;
    ras = '0;
    cfi = '0;
    pc = {64'h10c, 64'h108, 64'h104, 64'h100};
    kind = '{default: COMM_TYPE_INT_RF};
    tick();
    rst_n = 1;
    #1;
    assert (empty && &ready && slots == '0 && first == 1);

    // One grant for four instructions, then four single-channel completions.
    accepted = '1;
    tick();
    assert (pending == 4 && !ev.publish);
    for (int i = 0; i < 4; i++) begin
      assert (!ev.publish);
      flags.raw = 5'(1 << i);
      finish_slot(0);
    end
    assert (ev.publish && total == 4 && received.raw == 15);
    assert (published_cfi == '1 && published_ptr == 0);
    tick();
    assert (empty && commits == 1 && retired == 4);

    // Force a split before the second store. An unresolved branch keeps
    // the completed successor reversible even in backward mode.
    kind = '{COMM_TYPE_JUMP, COMM_TYPE_STORE, COMM_TYPE_BRANCH, COMM_TYPE_STORE};
    accepted = '1;
    #1;
    assert (first == 4'b0101 && slots == 8'b01_01_00_00);
    tick();
    finish_slot(1, 1);
    finish_slot(1);
    finish_slot(0);
    assert (!ev.combine && !ev.publish);
    completed = 0;
    complete = 1;
    redirect = 1;
    resolved = 1;
    #1;
    assert (ev.kill == 2 && ev.reclaim && ev.released == 1 && !ev.combine);
    tick();
    assert (ev.publish && total == 2 && pending == 2 && published_ptr == 1);
    assert (classes[3] == count_t'(Hpm) && classes[1] == count_t'(Hpm));
    kind = '{default: COMM_TYPE_STORE};
    accepted = 3;
    #1;
    assert (first == 15 && slots[0] == 1 && slots[1] == 2);
    tick();
    assert (pending == 2);
    flush = 1;
    tick();
    flush = 0;
    #1;
    assert (empty);

    // A fault in an unfinished head starts replay without a publication.
    kind = '{default: COMM_TYPE_INT_RF};
    accepted = 7;
    tick();
    fault = 1;
    finish_slot(0);
    assert (replay && restart == 'h100 && total == 3 && !ev.publish);
    flush = 1;
    tick();
    flush = 0;
    active = 0;
    tick();
    assert (empty && merges == 0 && retired == 6);
    active = 1;

    // Two separately ready groups must be published on consecutive cycles.
    kind = '{default: COMM_TYPE_JUMP};
    accepted = 3;
    tick();
    finish_slot(1, 1);
    finish_slot(0, 1);
    assert (ev.publish && ev.head == 0 && total == 1);
    tick();
    assert (ev.publish && ev.head == 1 && total == 1);
    tick();
    assert (empty && commits == 4 && retired == 8);

    // A is waiting on a long producer after its branch. B is complete.
    kind = '{COMM_TYPE_INT_RF, COMM_TYPE_JUMP, COMM_TYPE_BRANCH, COMM_TYPE_INT_RF};
    cfi = {cfi_t'(9), cfi_t'(8), cfi_t'(7), cfi_t'(7)};
    ras[2].action = 1;
    ras[2].top = 64'h12345678;
    accepted = 7;
    tick();
    ras = '0;
    finish_slot(0, 1);
    flags.raw = 1;
    finish_slot(1, 1);
    assert (ev.combine == (Policy == BB_MERGE_BACKWARD));
    if (ev.combine) assert (ev.survivor == 0 && ev.absorbed == 1);
    flags.raw = 2;
    finish_slot(0);
    assert (ev.publish && pending == 3 && restart == 'h100);
    if (Policy == BB_MERGE_BACKWARD) begin
      assert (total == 3 && originals == 2 && received.raw == 3);
      assert (classes[0] == count_t'(Hpm) && classes[1] == count_t'(Hpm) && dut.valid_q == 1);
      assert (published_cfi == 8 && published_ptr == 1 && published_ras.top == 64'h12345678);
    end else begin
      assert (total == 2 && originals == 1 && received.raw == 2);
      assert (published_cfi == 7 && published_ptr == 1 && published_ras.top == 0);
      tick();
      assert (ev.publish && total == 1 && received.raw == 1);
    end
    tick();
    assert (empty && retired == 11);

    // Head is unresolved. A completes, B keeps accepting through a merge.
    accepted = 15;
    tick();
    finish_slot(1, 1);
    assert (ev.combine == (Policy == BB_MERGE_FORWARD));
    if (ev.combine) assert (ev.survivor == 2 && ev.absorbed == 1);
    kind = '{default: COMM_TYPE_INT_RF};
    accepted = 1;
    complete = 1;
    completed = 2;
    tick();
    assert (!first[0] && slots[0] == 2 && pending == 5);
    assert (dut.tail_position == 2 && dut.entry_q[2].pending == 1);
    if (Policy == BB_MERGE_FORWARD) begin
      assert (dut.valid_q == 5 && dut.order_q[1] == 2);
      assert (saved_pc[2] == 'h108 && dut.entry_q[2].total == 3);
      assert (dut.entry_q[2].cfi == 8 && dut.entry_q[2].history == 1);
    end
    resolved = 1;
    redirect = 1;
    complete = 1;
    completed = 0;
    #1;
    assert (ev.kill == (Policy == BB_MERGE_FORWARD ? 4 : 6));
    tick();
    assert (pending == 2);
    finish_slot(0);
    tick();
    assert (empty && retired == 13);

    // A single long producer holds publication while adjacent successors
    // merge repeatedly. The fifth original must not truncate the group.
    if (Policy != BB_MERGE_OFF) begin
      kind = '{COMM_TYPE_BRANCH, COMM_TYPE_BRANCH, COMM_TYPE_BRANCH, COMM_TYPE_INT_RF};
      accepted = 15;
      tick();
      if (Policy == BB_MERGE_BACKWARD) begin
        finish_slot(0, 1);
        finish_slot(1, 1);
        for (int i = 2; i <= 4; i++) begin
          assert (ev.combine && ev.survivor == 0);
          tick();
          if (i != 4) begin
            accepted = 1;
            kind = '{default: COMM_TYPE_BRANCH};
            completed = dut.order_q[1];
            complete = 1;
            resolved = 1;
            tick();
          end
        end
        assert (originals == 4 && total == 5);
        finish_slot(dut.order_q[1], 1);
        assert (dut.merge_full && !ev.combine);
        fault = 1;
        finish_slot(0);
        assert (replay && restart == 'h100 && !ev.publish);
      end else begin
        finish_slot(1, 1);
        kind = '{default: COMM_TYPE_BRANCH};
        for (int i = 2; i <= 4; i++) begin
          assert (ev.combine && ev.survivor == dut.order_q[2]);
          accepted = 1;
          completed = ev.survivor;
          complete = 1;
          resolved = 1;
          tick();
          assert (dut.originals_q[dut.order_q[1]] == 3'(i));
        end
        assert (dut.merge_full && !ev.combine);
      end
      assert (merges >= 4);
    end else begin
      assert (merges == 0);
    end
    assert (&widths_done) else $fatal(1, "Incomplete width coverage %b", widths_done);
    $display("PASS block formation, atomic publication and recovery policy=%0d", Policy);
    $finish;
  end
endmodule


// Fill a non-power-of-two table from several bundle widths. Redirect a
// younger branch, immediately reuse its first victim and redirect an older
// branch before the initial cleanup has drained.
module block_width_case #(
  parameter int unsigned Width = 1
) (
  output bit done_o
);
  import len5_config_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.BB_COMMIT_EN = 1;
    cfg.BB_DEPTH = 5;
    cfg.ISSUE_WIDTH = Width;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  typedef `LEN5_BB_IDX_T(Cfg) slot_t;
  typedef `LEN5_BB_EVENT_T(Cfg) event_t;

  bit clk, rst_n, resolve;
  slot_t target;
  event_t ev;
  logic [Width-1:0] ready, accept;
  slot_t [Width-1:0] slots;

  block_table #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i           (clk),
    .rst_ni          (rst_n),
    .flush_i         (1'b0),
    .active_i        (1'b1),
    .drain_i         (1'b0),
    .accept_i        (accept),
    .class_i         ('{default: COMM_TYPE_BRANCH}),
    .pc_i            ('0),
    .ras_i           ('0),
    .cfi_i           ('0),
    .ready_o         (ready),
    .slot_o          (slots),
    .first_o         (),
    .complete_i      (resolve),
    .complete_slot_i (target),
    .fault_i         (1'b0),
    .resolved_i      (resolve),
    .redirect_i      (resolve),
    .flags_i         ('0),
    .pc_read_i       ('{default: '0}),
    .pc_write_o      (),
    .pc_we_o         (),
    .ras_read_i      ('{default: '0}),
    .ras_write_o     (),
    .ras_we_o        (),
    .confirmed_cfi_i ('1),
    .publish_cfi_o   (),
    .publish_ptr_o   (),
    .confirmed_ptr_i ('0),
    .confirmed_ras_i ('0),
    .branch_ptr_o    (),
    .branch_id_o     (),
    .branch_ras_o    (),
    .publish_ras_o   (),
    .conditional_o   (),
    .event_o         (ev),
    .empty_o         (),
    .replay_o        (),
    .replay_pc_o     (),
    .total_o         (),
    .originals_o     (),
    .pending_o       (),
    .classes_o       (),
    .flags_o         ()
  );

  task automatic tick();
    #1 clk = 1;
    #1 clk = 0;
    accept = '0;
    resolve = 0;
    #1;
  endtask

  initial begin
    int slots_used;

    accept = '0;
    target = '0;
    slots_used = 0;
    tick();
    rst_n = 1;

    while (slots_used < 5) begin
      #1;
      for (int i = 0; i < Width; i++) begin
        assert (ready[i] == (slots_used+i < 5));
        if (ready[i]) assert (int'(slots[i]) == slots_used+i);
      end
      accept = ready;
      slots_used += $countones(ready);
      tick();
    end

    assert (ready == '0);
    target = 1;
    resolve = 1;
    #1;
    assert (ev.kill == 5'b11100 && ev.released == 2);
    tick();
    assert (ready == Width'(1) && slots[0] == 2);
    accept = Width'(1);
    tick();
    assert (dut.valid_q == 7 && $countones(dut.dead_q) == 1);

    target = 0;
    resolve = 1;
    #1;
    assert (ev.kill == 5'b00110 && ev.released == 1);
    tick();
    assert (ev.publish && ev.head == 0 && ready[0] && slots[0] == 1);
    accept = Width'(1);
    tick();
    tick();
    assert (dut.dead_q == 0 && dut.valid_q == 2 && ev.head == 1);
    done_o = 1;
    $display("PASS prefix, full, nested redirects and next-cycle reuse W=%0d", Width);
  end
endmodule
