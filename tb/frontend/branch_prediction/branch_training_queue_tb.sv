// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
module branch_training_queue_tb;
  typedef logic [1:0] rob_t;
  typedef logic [7:0] history_ptr_t;
  import fetch_pkg::*;

  logic clk = 1'b0;
  always #5 clk = ~clk;

  logic rst_n;
  logic [1:0] issue_valid, alloc, alloc_idx;
  rob_t [1:0] rob_idx;
  logic [1:0][27:0] issue_key;
  cfi_kind_t [1:0] kind;
  logic resolve, observe, flush;
  rob_t r_rob, o_rob;
  logic [2:0] train, ready;
  bit dir_ready;
  compact_training_t training;
  logic taken;
  logic [63:0] resolve_pc, resolve_target;
  typedef struct packed { logic dir_valid; logic [2:0] counter; } meta_t;
  meta_t trained_meta;
  history_ptr_t [1:0] issue_history;
  history_ptr_t train_history;
  logic [1:0] occupancy;
  logic [3:1] depth_one_done;
  for (genvar clients = 1; clients <= 3; clients++) begin : gen_depth_one
    branch_training_queue_depth_one_case #(.TargetClients(2'(clients))) u_depth_one (
      .clk_i(clk), .done_o(depth_one_done[clients])
    );
  end

  branch_training_queue #(
    .Depth(2), .IssueWidth(2), .ROB_T(rob_t), .PTR_T(history_ptr_t),
    .META_T(meta_t), .MetaBits($bits(meta_t)), .HasDirection(1'b1)
  ) dut (
    .bb_i              ('0),
    .issue_block_i     ('0),
    .clk_i(clk), .rst_ni(rst_n),
    .issue_valid_i(issue_valid), .issue_rob_i(rob_idx), .issue_key_i(issue_key),
    .issue_kind_i(kind), .issue_meta_i({2{4'b1101}}), .issue_history_ptr_i(issue_history),
    .branch_writeback_i('{valid: resolve, rob_idx: r_rob, taken: taken, pc: resolve_pc, target: resolve_target}),
    .observe_valid_i(observe), .observe_rob_i(o_rob), .flush_i(flush),
    .train_valid_o(train), .train_ready_i(ready), .train_done_i(train & ready),
    .train_o(training), .train_meta_o(trained_meta), .train_history_ptr_o(train_history)
  );

  assign alloc = dut.allocated;
  assign alloc_idx = dut.allocation_idx;
  assign occupancy = dut.count_q;
  assign ready = {dir_ready, 2'b11};

  task automatic tick();
    @(posedge clk);
    @(negedge clk);
  endtask

  initial begin
    tick();
    rst_n = 1'b1;
    issue_valid = 2'b11;
    rob_idx = {2'd2, 2'd1};
    issue_key = {28'h80, 28'h40};
    issue_history = {8'h02, 8'hfd};
    kind = {CF_JAL, CF_BRANCH};
    #1;
    assert (alloc == 2'b11 && alloc_idx == 2'b10);
    tick();
    #1;
    assert (occupancy == 2 && alloc == '0);
    issue_valid = 0;

    // The younger jump can resolve and retire while the older BTQ record waits.
    resolve_pc = 64'hf000_0000_0000_0200;
    resolve_target = 64'h8fff_1234_5678_0500;
    taken = 1;
    resolve = 1; r_rob = 2;
    tick();
    resolve = 0;
    observe = 1; o_rob = 2;
    tick();
    observe = 0;
    assert (train == 0);
    resolve_pc = 64'h100;
    resolve_target = 64'h502;
    taken = 0;
    resolve = 1; r_rob = 1;
    tick();
    resolve = 0;
    assert (train == '0);
    // A retirement for a branch that did not receive a BTQ entry.
    observe = 1; o_rob = 3;
    tick();
    assert (train == '0);
    o_rob = 1;
    tick();
    observe = 0;
    assert (train == 3'b111 && training.pc == 64'h100 && train_history == 8'hfd);
    assert (training.kind == CF_BRANCH && !training.taken && !training.aligned &&
        training.offset == 11'h100 && trained_meta == 4'b1101);

    // Both targets train once. The confirmed head survives a flush while direction stalls.
    tick();
    assert (train == 3'b100 && training.pc == 64'h100);
    flush = 1;
    tick();
    flush = 0;
    assert (occupancy == 2 && train == 3'b100 && train_history == 8'hfd);
    dir_ready = 1;
    issue_valid = 2'b11;
    rob_idx = {2'd3, 2'd2};  // ROB 2 is reused while its retired jump waits at the head.
    issue_key[0] = 28'hc0;
    kind[0] = CF_BRANCH;
    issue_history = {8'h06, 8'h05};
    #1;
    assert (alloc == 2'b01 && alloc_idx[0] == 0);
    tick();
    issue_valid = 0;
    assert (train == 3'b011 && training.pc == 64'h200 && occupancy == 2);
    assert (training.kind == CF_JAL && training.taken && training.aligned && !training.short_fit &&
        {training.absolute_target, 2'b00} == 64'h8fff_1234_5678_0500);

    // The retired jump drains even with direction stalled. The faulting new owner is discarded.
    dir_ready = 0;
    r_rob = 2; resolve = 1; taken = 1;
    resolve_pc = 64'h300; resolve_target = 64'h302;
    #1;
    assert (dut.resolve_match == 2'b01);
    tick();
    assert (dut.resolve_match == '0 && occupancy == 1 && train == '0);
    resolve = 0; flush = 1;
    tick();
    flush = 0;
    assert (occupancy == 0 && train == 0);

    // The restarting jump retires on the flush edge. Its resolved younger sibling is discarded.
    issue_valid = 2'b11; kind = {CF_BRANCH, CF_JAL};
    rob_idx = {2'd1, 2'd0};
    issue_key = {28'h100, 28'hc0};
    tick();
    issue_valid = 0;
    r_rob = 1; resolve = 1;
    resolve_pc = 64'h400; resolve_target = 64'h420;
    tick();
    r_rob = 0; resolve_pc = 64'h300; resolve_target = 64'h340;
    tick();
    resolve = 0; observe = 1; o_rob = 0; flush = 1;
    issue_valid = 2'b11;
    #1;
    assert (alloc == 0);
    tick();
    observe = 0; flush = 0; issue_valid = 0;
    assert (occupancy == 1 && train == 3'b011 && training.pc == 64'h300);
    tick();
    assert (occupancy == 0 && train == 0);

    // A pending owner is killed even if a writeback with its ROB tag arrives on the flush edge.
    issue_valid = 2'b01;
    tick();
    assert (occupancy == 1);
    issue_valid = 0;
    resolve = 1; r_rob = 0; resolve_pc = 64'h400; flush = 1;
    tick();
    resolve = 0; flush = 0;
    assert (occupancy == 0 && train == 0);

    // Commit spill can report the old ROB owner while its replacement resolves.
    kind = {CF_JAL, CF_JAL}; rob_idx[0] = 2;
    issue_key[0] = 28'h100;
    issue_valid = 2'b01;
    tick();
    issue_valid = 0;
    resolve = 1; r_rob = 2; resolve_pc = 64'h400; resolve_target = 64'h420;
    tick();
    resolve = 0; issue_valid = 2'b01;
    issue_key[0] = 28'h200;
    tick();
    issue_valid = 0;
    resolve = 1; resolve_pc = 64'h800; resolve_target = 64'h840;
    observe = 1; o_rob = 2;
    tick();
    resolve = 0; observe = 0;
    assert (train == 3'b011 && training.pc == 64'h400);
    tick();
    assert (occupancy == 1 && train == 0);
    observe = 1;
    tick();
    observe = 0;
    assert (train == 3'b011 && training.pc == 64'h800 && training.offset == 11'h10);
    tick();
    assert (occupancy == 0);
    $display("PASS BTQ retirement, restart, ROB reuse, drop-new and stalled direction training");
    wait (&depth_one_done);
    $finish;
  end
endmodule

module branch_training_queue_depth_one_case #(
  parameter logic [1:0] TargetClients = 2'b11
) (
  input logic clk_i,
  output bit done_o
);
  import fetch_pkg::*;
  bit rst_n;
  logic [3:0] offer, grant;
  logic [3:0] rob_idx;
  logic [63:0] resolve_pc, resolve_target;
  cfi_kind_t issue_kind;
  logic resolved, confirmed, occupied;
  logic [2:0] train, ready;
  bit dir_ready;
  compact_training_t training;
  typedef struct packed { logic dir_valid; } meta_t;

  branch_training_queue #(
    .Depth(1), .IssueWidth(4), .ROB_T(logic), .META_T(meta_t), .HasDirection(1'b1),
    .HasExtended(1'b0), .TargetClients(TargetClients)
  ) dut (
    .bb_i              ('0),
    .issue_block_i     ('0),
    .clk_i, .rst_ni(rst_n),
    .issue_valid_i(offer), .issue_rob_i(rob_idx), .issue_key_i({4{resolve_pc[29:2]}}),
    .issue_kind_i({4{issue_kind}}), .issue_meta_i('1), .issue_history_ptr_i('0),
    .branch_writeback_i('{valid: resolved, rob_idx: 1'b0, taken: 1'b1, pc: resolve_pc, target: resolve_target}),
    .observe_valid_i(confirmed), .observe_rob_i(1'b0), .flush_i(1'b0),
    .train_valid_o(train), .train_ready_i(ready), .train_done_i(train & ready),
    .train_o(training), .train_meta_o(), .train_history_ptr_o()
  );

  assign grant = dut.allocated;
  assign occupied = dut.count_q;
  assign ready = {dir_ready, TargetClients};

  task automatic tick();
    @(negedge clk_i);
    #1;
  endtask

  initial begin
    tick();
    rst_n = 1;
    offer = '1;
    rob_idx = 4'b1110;
    issue_kind = CF_BRANCH;
    resolve_pc = 64'h100;
    resolve_target = 64'hfc;
    #1;
    assert (grant == 4'b0001);
    tick();

    for (int i = 0; i < 12; i++) begin
      assert (occupied && grant == '0 && train == '0);
      tick();
    end

    resolved = 1;
    tick();
    resolved = 0; confirmed = 1;
    tick();
    confirmed = 0;
    assert (train == {1'b1, TargetClients} && training.pc == 64'h100 && grant == '0);
    assert (training.kind == CF_BRANCH && training.taken && training.aligned &&
        training.short_fit && training.offset == 11'h7ff);

    tick();
    assert (train == 3'b100 && occupied && grant == '0);
    dir_ready = 1;
    issue_kind = CF_JALR;
    resolve_pc = 64'hffff_ffff_ffff_fffc;
    resolve_target = 64'h0;
    #1;
    assert (grant == 4'b0001);
    tick();
    assert (occupied && train == '0);

    // Reuse the physical ROB and BTQ slots. Only a resolved entry can accept retirement.
    offer = 0;
    confirmed = 1;
    tick();
    confirmed = 0;
    resolved = 1;
    tick();
    resolved = 0;
    assert (train == '0);
    confirmed = 1;
    tick();
    confirmed = 0;
    assert (train == {1'b0, TargetClients} && training.pc == 64'h0000_0000_3fff_fffc);
    assert (training.taken && training.kind == CF_JALR && training.aligned && training.short_fit &&
        training.offset == 11'd1);
    tick();
    assert (!occupied && train == '0);

    $display("PASS one-entry BTQ drop-new and same-cycle reuse, target clients %b", TargetClients);
    done_o = 1'b1;
  end
endmodule
