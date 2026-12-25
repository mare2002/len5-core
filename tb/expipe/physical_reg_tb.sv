`include "len5_typedef.svh"

module physical_reg_tb #(
  parameter int unsigned ISSUE_WIDTH = 4,
  parameter int unsigned NUM_CDB = 1,
  parameter int unsigned PHYS_REGS = 64 + 2 * ISSUE_WIDTH + 1,
  parameter bit BB_COMMIT_EN = 1'b0,
  parameter int unsigned BB_MERGE_MODE = len5_config_pkg::BB_MERGE_OFF,
  parameter int unsigned ROB_DEPTH = 256
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg test_config();
    len5_user_cfg_t cfg;
    cfg = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH   = ISSUE_WIDTH;
    cfg.NUM_CDB       = NUM_CDB;
    cfg.PHYS_REGS     = PHYS_REGS;
    cfg.ROB_DEPTH     = ROB_DEPTH;
    cfg.BB_COMMIT_EN  = BB_COMMIT_EN;
    cfg.BB_MERGE_MODE = BB_MERGE_MODE;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = test_config();
  localparam int unsigned ArchRegs = XREG_NUM + FREG_NUM;
  localparam int unsigned Width = Cfg.ISSUE_WIDTH;
  localparam int unsigned Depth = Cfg.PHYS_REGS;
  localparam int unsigned Fill = (Depth + Width - 1) / Width;
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;
  typedef `LEN5_BB_IDX_T(Cfg) slot_t;
  typedef `LEN5_BB_EVENT_T(Cfg) bb_event_t;
  typedef logic [$clog2(Depth)-1:0] phys_idx_t;

  logic clk, rst_n, flush;
  logic      [Width-1:0] write_req, accepted, ready, alloc_valid;
  arch_idx_t [Width-1:0] alloc_arch;
  phys_idx_t [Width-1:0] alloc_phys;
  rob_idx_t  [Width-1:0] issue_tag;

  arch_idx_t [Width-1:0][2:0] src_arch;
  phys_idx_t [Width-1:0][2:0] src_phys;
  logic      [Width-1:0][2:0] src_mapped, src_pending;
  rob_idx_t  [Width-1:0][2:0] src_tag;
  logic      [Width-1:0][2:0][XLEN-1:0] src_data;

  logic [Width-1:0] reuse_name;
  bb_event_t bb;
  slot_t [Width-1:0] issue_block;
  logic [Width-1:0] first;
  logic [Depth-1:0] confirm_mask, release_mask;
  phys_idx_t [Width-1:0] selected;

  logic             retire, release_valid;
  arch_idx_t        retire_arch;
  phys_idx_t        retire_phys, release_phys;

  logic      [NUM_CDB-1:0] wb_valid, wb_enable;
  phys_idx_t [NUM_CDB-1:0] wb_phys;
  rob_idx_t  [NUM_CDB-1:0] wb_tag;

  logic      [Width-1:0]           write_valid;
  phys_idx_t [Width-1:0]           write_phys;
  logic      [Width-1:0][XLEN-1:0] write_data;

  rename_map #(
    .Len5Cfg(Cfg)
  ) maps (
    .bb_i           (bb),
    .issue_block_i  (issue_block),
    .first_i        (first),
    .accept_i       (accepted),
    .write_i        (write_req),
    .reuse_o        (reuse_name),
    .assigned_phys_o(selected),
    .confirm_o      (confirm_mask),
    .release_o      (release_mask),
    .clk_i          (clk),
    .rst_ni         (rst_n),
    .flush_i        (flush),
    .src_arch_i     (src_arch),
    .src_mapped_o   (src_mapped),
    .src_phys_o     (src_phys),
    .alloc_valid_i  (alloc_valid),
    .alloc_arch_i   (alloc_arch),
    .alloc_phys_i   (alloc_phys),
    .retire_valid_i (retire),
    .retire_arch_i  (retire_arch),
    .retire_phys_i  (retire_phys),
    .release_valid_o(release_valid),
    .release_phys_o (release_phys)
  );

  physical_reg_status #(
    .Len5Cfg(Cfg)
  ) status (
    .bb_i           (bb),
    .issue_block_i  (issue_block),
    .reuse_i        (reuse_name),
    .assigned_phys_i(selected),
    .confirm_i      (confirm_mask),
    .release_i      (release_mask),
    .clk_i          (clk),
    .rst_ni         (rst_n),
    .flush_i        (flush),
    .issue_write_i  (write_req),
    .issue_accept_i (accepted),
    .issue_rob_idx_i(issue_tag),
    .issue_ready_o  (ready),
    .alloc_valid_o  (alloc_valid),
    .alloc_phys_o   (alloc_phys),
    .src_phys_i     (src_phys),
    .src_pending_o  (src_pending),
    .src_rob_idx_o  (src_tag),
    .wb_valid_i     (wb_valid),
    .wb_phys_i      (wb_phys),
    .wb_rob_idx_i   (wb_tag),
    .wb_enable_o    (wb_enable),
    .retire_valid_i (retire),
    .retire_phys_i  (retire_phys),
    .release_valid_i(release_valid),
    .release_phys_i (release_phys)
  );

  physical_reg_file #(
    .Len5Cfg(Cfg)
  ) prf (
    .clk_i        (clk),
    .write_valid_i(write_valid),
    .write_phys_i (write_phys),
    .write_data_i (write_data),
    .src_phys_i   (src_phys),
    .src_data_o   (src_data)
  );

  task automatic tick();
    #1 clk = 1'b1;
    #1 clk = 1'b0;
    #1;
  endtask

  task automatic block_step();
    tick();
    bb        = '0;
    bb.active = 1;
    accepted  = '0;
    write_req = '0;
    first     = '0;
    wb_valid  = 0;
  endtask

  task automatic complete(input phys_idx_t phys, input rob_idx_t tag);
    wb_valid[0] = 1;
    wb_phys[0]  = phys;
    wb_tag[0]   = tag;
    #1;
    assert (wb_enable[0]);
    block_step();
  endtask

  task automatic offer_result(int channel, phys_idx_t phys, int producer);
    wb_valid[channel]   = 1;
    wb_phys[channel]    = phys;
    wb_tag[channel]     = rob_idx_t'(producer);
    write_phys[channel] = phys;
    write_data[channel] = 64'hcdb0_0000 + 64'(producer);
  endtask

  task automatic accept_results(logic [NUM_CDB-1:0] expected);
    #1;
    assert (wb_enable == expected) else $fatal(1, "write enables %b, expected %b", wb_enable, expected);
    write_valid = Width'(wb_enable);
    block_step();
    write_valid = '0;
  endtask

  task automatic check_parallel();
    phys_idx_t [Width-1:0] names;
    phys_idx_t x1, f0;

    bb.active = 1;
    first[0] = 1;
    for (int i = 0; i < NUM_CDB; i++) begin
      accepted[i] = 1;
      write_req[i] = 1;
      issue_tag[i] = rob_idx_t'(i);
      alloc_arch[i] = i == 1 ? arch_idx_t'(32) : arch_idx_t'(i+1);
    end
    #1;
    names = selected;
    block_step();
    assert ($countones(status.pending) == NUM_CDB);
    for (int i = 0; i < NUM_CDB; i++) offer_result(NUM_CDB-1-i, names[i], i);
    accept_results('1);
    assert (status.pending == '0 && $countones(status.used) == NUM_CDB);
    for (int i = 0; i < NUM_CDB; i++) assert (prf.rf_data[names[i]] == 64'hcdb0_0000 + 64'(i));

    if (NUM_CDB >= 4) begin
      x1 = names[0];
      f0 = maps.speculative_q[32].phys;
      // Two WAW chains. The newest producer has the higher channel
      // number for x1 and the lower channel number for f0.
      for (int round = 0; round < 2; round++) begin
        for (int i = 0; i < 4; i++) begin
          accepted[i] = 1;
          write_req[i] = 1;
          issue_tag[i] = rob_idx_t'(8 + 4*round + i);
          alloc_arch[i] = i < 2 ? arch_idx_t'(1) : arch_idx_t'(32);
        end
        #1;
        assert ($countones(reuse_name) == 4);
        block_step();
        assert (status.producer[x1] == rob_idx_t'(9 + 4*round));
        assert (status.producer[f0] == rob_idx_t'(11 + 4*round));
        if (round == 0) begin
          offer_result(0, x1, 8);
          offer_result(1, x1, 9);
          offer_result(2, f0, 11);
          offer_result(3, f0, 10);
          accept_results(NUM_CDB'(4'b0110));
          assert (status.pending == '0 && prf.rf_data[x1] == 64'hcdb0_0009 && prf.rf_data[f0] == 64'hcdb0_000b);
        end
      end
      // A simultaneous rename revokes f0's write. Both superseded
      // producers complete after their respective younger writers.
      accepted[0] = 1;
      write_req[0] = 1;
      issue_tag[0] = rob_idx_t'(16);
      alloc_arch[0] = 32;
      offer_result(0, x1, 13);
      offer_result(3, f0, 15);
      accept_results(NUM_CDB'(1));
      assert (status.pending[f0] && status.producer[f0] == rob_idx_t'(16));
      assert (prf.rf_data[x1] == 64'hcdb0_000d && prf.rf_data[f0] == 64'hcdb0_000b);
      offer_result(1, x1, 12);
      offer_result(2, f0, 14);
      offer_result(3, f0, 16);
      accept_results(NUM_CDB'(4'b1000));
      assert (status.pending == '0 && prf.rf_data[x1] == 64'hcdb0_000d && prf.rf_data[f0] == 64'hcdb0_0010);
    end
    bb.publish = 1;
    block_step();
    assert ($countones(status.confirmed) == NUM_CDB);
    $display("PASS parallel physical writes CDB=%0d W=%0d", NUM_CDB, Width);
  endtask

  // The smallest ROB uses a one-bit producer tag. A confirmed name still
  // needs both status bits after a simultaneous reissue and writeback.
  task automatic check_small_rob();
    bb.active = 1;
    first[0] = 1;
    accepted[0] = 1;
    write_req[0] = 1;
    alloc_arch[0] = 32;
    issue_tag[0] = 0;
    block_step();
    assert (status.pending[0] && status.producer[0] == 0);

    accepted[0] = 1;
    write_req[0] = 1;
    issue_tag[0] = 1;
    wb_valid[0] = 1;
    wb_phys[0] = 0;
    wb_tag[0] = 0;
    #1;
    assert (!wb_enable[0] && reuse_name[0] && selected[0] == 0);
    block_step();
    assert (status.pending[0] && status.producer[0] == 1);
    complete(0, 1);
    assert (status.used[0] && !status.pending[0] && !status.confirmed[0]);

    bb.publish = 1;
    block_step();
    assert (status.confirmed[0] && maps.confirmed_q[32].valid && maps.confirmed_q[32].phys == 0);
    $display("PASS packed status ROB=%0d P=%0d", ROB_DEPTH, Depth);
  endtask

  task automatic check_blocks();
    phys_idx_t int_phys, new_fp;
    slot_t survivor;
    logic [Depth-1:0] expected;

    assert (Width >= 4 && ROB_DEPTH >= 8);
    bb.active = 1;

    // Three exits in one bundle. B inherits A's f0 at p0. Its branch
    // redirects while B's x31 is pending and C has overwritten f0.
    first     = Width'(4'b1011);
    accepted  = Width'(4'b1111);
    write_req = Width'(4'b1011);
    issue_block = '0;
    alloc_arch  = '0;

    for (int i = 0; i < Width; i++) begin
      issue_tag[i] = rob_idx_t'(i);
      case (i)
        0: alloc_arch[i] = arch_idx_t'(32);
        1: begin
          issue_block[i] = 1;
          alloc_arch[i]  = arch_idx_t'(31);
        end
        2: issue_block[i] = 1;
        3: begin
          issue_block[i] = 2;
          alloc_arch[i]  = arch_idx_t'(32);
        end
        default: issue_block[i] = '0;
      endcase
    end

    #1;
    assert (selected[0] == 0 && !(|reuse_name));
    int_phys = phys_idx_t'(Depth-1);
    block_step();
    assert (status.pending[0] && status.pending[int_phys] && status.pending[1]);
    assert (maps.speculative_q[32].phys == 1);
    complete(0, 0);

    bb.publish = 1;
    bb.head = 0;
    bb.redirect = 1;
    bb.restart = 1;
    bb.kill[2] = 1;
    bb.reclaim = 1;
    bb.released = 2;
    #1;
    assert (confirm_mask == 1 && release_mask == 0);
    block_step();
    assert (status.confirmed[0] && !status.used[1]);
    assert (status.pending[int_phys] && status.producer[int_phys] == 1);
    assert (maps.speculative_q[32].valid && maps.speculative_q[32].phys == 0);
    assert (maps.speculative_q[31].valid && maps.speculative_q[31].phys == int_phys);
    assert (!maps.speculative_q[0].valid && !maps.speculative_q[1].valid);

    // Allocate a new f0 at p1 and reject the killed producer's result.
    accepted[0] = 1;
    first[0] = 1;
    write_req[0] = 1;
    issue_block[0] = 2;
    issue_tag[0] = '1;
    #1;
    new_fp = selected[0];
    assert (new_fp == 1);
    block_step();
    wb_valid[0] = 1;
    wb_phys[0] = new_fp;
    wb_tag[0] = rob_idx_t'(3);
    #1;
    assert (!wb_enable[0] && status.pending[new_fp]);
    block_step();

    // Backward merging retags the ready younger name. Forward merging
    // inherits the older x31 value and lets the younger producer finish later.
    survivor = BB_MERGE_MODE == BB_MERGE_BACKWARD ? 1 : 2;
    if (BB_MERGE_MODE == BB_MERGE_BACKWARD) complete(new_fp, '1);
    else complete(int_phys, 1);

    if (BB_MERGE_MODE == BB_MERGE_OFF) begin
      bb.publish = 1;
      bb.head = 1;
      #1;
      assert ($onehot(confirm_mask) && confirm_mask[int_phys] && release_mask == 0);
    end else begin
      bb.combine = 1;
      bb.survivor = survivor;
      bb.absorbed = survivor == 1 ? 2 : 1;
    end
    block_step();

    if (BB_MERGE_MODE == BB_MERGE_BACKWARD) complete(int_phys, 1);
    else complete(new_fp, '1);

    bb.publish = 1;
    bb.head = survivor;
    expected = '0;
    expected[new_fp] = 1;
    expected[int_phys] = BB_MERGE_MODE != BB_MERGE_OFF;
    #1;
    assert (confirm_mask == expected && release_mask == 1);
    block_step();
    assert (!status.used[0] && status.confirmed[new_fp] && status.confirmed[int_phys]);
    assert ($countones(status.used) == 2);

    // Reassign p0 to f31, redirect to its exit, then replay from confirmed.
    first[0] = 1;
    accepted[0] = 1;
    write_req[0] = 1;
    issue_block[0] = 3;
    alloc_arch[0] = 63;
    issue_tag[0] = 1;
    #1;
    assert (selected[0] == 0);
    block_step();
    bb.redirect = 1;
    bb.restart = 3;
    block_step();
    assert (maps.speculative_q[63].valid && maps.speculative_q[63].phys == 0);
    assert (maps.speculative_q[32].valid && maps.speculative_q[32].phys == new_fp);
    assert (status.pending[0] && status.producer[0] == 1);
    flush = 1;
    block_step();
    assert (!status.used[0] && !maps.speculative_q[63].valid);
    assert (maps.speculative_q[32].valid && maps.speculative_q[32].phys == new_fp);
    $display("PASS block register checkpoints mode=%0d P=%0d", BB_MERGE_MODE, Depth);
  endtask

  // Replay live destinations on the committed map. Directed cases use the
  // allocator's lowest-index first grant to exercise p0 as a real name.
  initial begin : scoreboard
    phys_idx_t confirmed[ArchRegs], expected[ArchRegs], dst[Depth];
    arch_idx_t arch[Depth];
    logic [ArchRegs-1:0] confirmed_valid, expected_valid;
    logic [Depth-1:0] used, pending, confirmed_mask, kill;
    logic [XLEN-1:0] value[Depth];
    rob_idx_t owner[Depth], next_tag;
    int live, capacity, limit, candidate;

    clk = 0;
    rst_n = 0;
    bb = '0;
    issue_block = '0;
    first = '0;
    src_arch = '0;
    flush = 0;
    accepted = '0;
    write_req = '0;
    retire = 0;
    wb_valid = '0;
    wb_phys = '0;
    wb_tag = '0;
    write_valid = '0;
    tick();
    rst_n = 1;

    if (BB_COMMIT_EN) begin
      if (NUM_CDB > 1) check_parallel();
      else if (ROB_DEPTH == 2) check_small_rob();
      else check_blocks();
      $finish;
    end

    // Leave a nonzero value in p0 and exercise every write port. Reset must
    // invalidate mappings without clearing the raw PRF data.
    write_valid = '1;
    for (int i = 0; i < Width; i++) begin
      write_phys[i] = phys_idx_t'(i);
      write_data[i] = 64'hfeed_0000_0000_0000 + 64'(i);
    end
    tick();

    rst_n = 0;
    write_valid = '0;
    tick();
    rst_n = 1;
    live = 0;
    used = '0;
    pending = '0;
    next_tag = '0;
    confirmed_valid = '0;
    for (int i = 0; i < Width; i++) assert (prf.rf_data[i] == write_data[i]);
    assert (!(|src_mapped));

    for (int cycle = 0; cycle <= Fill + 2007; cycle++) begin
      expected = confirmed;
      expected_valid = confirmed_valid;
      confirmed_mask = '0;
      for (int i = 0; i < live; i++) begin
        expected[arch[i]] = dst[i];
        expected_valid[arch[i]] = 1;
      end
      foreach (expected[a]) begin
        assert (maps.confirmed_q[a].valid == confirmed_valid[a]);
        assert (maps.speculative_q[a].valid == expected_valid[a]);
        if (confirmed_valid[a]) begin
          confirmed_mask[confirmed[a]] = 1;
          assert (maps.confirmed_q[a].phys == confirmed[a]);
          assert (used[confirmed[a]] && !pending[confirmed[a]]);
        end
        if (expected_valid[a]) begin
          assert (maps.speculative_q[a].phys == expected[a] && used[expected[a]]);
        end
      end
      assert (!expected_valid[0] && !confirmed_valid[0]);
      assert ($countones(used) == $countones(confirmed_valid) + live);
      assert (status.used == used && status.pending == pending);
      assert ($countones(confirmed_mask) == $countones(confirmed_valid) && status.confirmed == confirmed_mask);

      // Exhaust every physical name with a chain of f0 writes. Its first
      // retirement confirms p0 without releasing any previous mapping.
      write_req = '1;
      limit = Width;
      flush = 0;
      retire = 0;
      candidate = -1;
      if (cycle == Fill) begin
        assert (&used && live == Depth);
        candidate = 0;
        write_req[0] = 0;
      end else if (cycle == Fill + 1) begin
        candidate = 0;
      end else if (cycle >= Fill + 2 && cycle <= Fill + 5) begin
        retire = 1;
        candidate = 1;
        flush = cycle == Fill + 5;
      end else if (cycle == Fill + 6 || cycle == Fill + 8) begin
        // Flush the only x1 writer, then issue a serialized CSR to x1.
        limit = 1;
      end else if (cycle == Fill + 7 || cycle == Fill + 2006) begin
        flush = 1;
        candidate = 0;
      end else if (cycle == Fill + 9) begin
        limit = 0;
        retire = 1;
        candidate = 0;
      end else if (cycle == Fill + 11 || cycle == Fill + 12) begin
        // Complete the jump and one younger writer to the same link register.
        candidate = cycle - Fill - 11;
      end else if (cycle == Fill + 13) begin
        // Confirm the first x5 link while squashing both ready and pending WAW versions.
        retire = 1;
        flush = 1;
        candidate = 2;
        assert (live >= 3 && !pending[dst[0]] && !pending[dst[1]] && pending[dst[2]]);
      end else if (cycle > Fill + 13) begin
        write_req = Width'($urandom);
        limit = $urandom_range(Width);
        flush = $urandom_range(31) == 0;
        retire = live > 0 && !pending[dst[0]] && $urandom_range(3) != 0;
        if (live > 0 && $urandom_range(5) != 0)
          candidate = $urandom_range(2) == 0 ? $urandom_range(live - 1) : 0;
      end
      retire_arch = retire ? arch[0] : '0;
      retire_phys = retire ? dst[0] : '0;
      kill = '0;
      if (flush)
        for (int i = int'(retire); i < live; i++) kill[dst[i]] = 1;

      wb_valid[0] = candidate >= 0 && candidate < live;
      wb_phys[0] = wb_valid[0] ? dst[candidate] : '0;
      wb_tag[0] = owner[wb_phys[0]];
      if (cycle == Fill) wb_tag[0] = ~wb_tag[0];

      capacity = Depth - $countones(used);
      for (int i = 0; i < Width; i++) begin
        if (write_req[i]) capacity--;
        accepted[i] = !flush && i < limit && capacity >= 0;
        issue_tag[i] = next_tag + rob_idx_t'(i);
        if (cycle <= Fill + 5) alloc_arch[i] = arch_idx_t'(32);
        else if (cycle <= Fill + 9) alloc_arch[i] = arch_idx_t'(1);
        else if (cycle <= Fill + 13) alloc_arch[i] = arch_idx_t'(5);
        else alloc_arch[i] = arch_idx_t'($urandom_range(63, 1));
        if (!write_req[i]) alloc_arch[i] = '0;
        src_arch[i][0] = alloc_arch[i];
        src_arch[i][1] = cycle == Fill + 10 ? arch_idx_t'(1) : arch_idx_t'($urandom);
        src_arch[i][2] = cycle <= Fill + 13 ? '0 : arch_idx_t'($urandom);
      end
      #1;
      assert (wb_enable[0] == (wb_valid[0] && !flush && pending[wb_phys[0]] && wb_tag[0] == owner[wb_phys[0]]));
      assert (release_valid == (retire && confirmed_valid[retire_arch]));
      if (release_valid) assert (release_phys == confirmed[retire_arch]);

      if (cycle == Fill + 2) assert (retire_phys == 0 && !release_valid);
      if (cycle == Fill + 3) assert (release_valid && release_phys == 0 && !(|alloc_valid));
      if (cycle == Fill + 4) assert (alloc_valid[0] && alloc_phys[0] == 0 && release_valid && wb_enable[0]);
      if (cycle == Fill + 8) assert (!src_mapped[0][0] && !confirmed_valid[1]);
      if (cycle == Fill + 9) assert (pending[retire_phys] && wb_enable[0] && wb_phys[0] == retire_phys && !release_valid);
      if (cycle == Fill + 10) assert (src_mapped[0] == 3'b010 && src_phys[0][1] == 0);
      if (cycle == Fill + 13) assert (!release_valid && retire_arch == 5);

      write_valid[0] = wb_enable[0];
      write_phys[0] = wb_phys[0];
      write_data[0] = {$urandom, $urandom};

      capacity = Depth - $countones(used);
      for (int i = 0; i < Width; i++) begin
        if (write_req[i]) capacity--;
        assert (ready[i] == (capacity >= 0));
        assert (alloc_valid[i] == (accepted[i] && write_req[i]));
        for (int j = 0; j < 3; j++) begin
          phys_idx_t p;
          assert (src_mapped[i][j] == expected_valid[src_arch[i][j]]);
          if (!src_mapped[i][j]) continue;
          p = expected[src_arch[i][j]];
          assert (src_phys[i][j] == p && src_pending[i][j] == pending[p]);
          if (pending[p]) begin
            assert (src_tag[i][j] == owner[p]);
          end else begin
            assert (src_data[i][j] == value[p]);
          end
        end
      end

      for (int i = 0; i < Width; i++) begin
        if (alloc_valid[i]) begin
          assert (int'(alloc_phys[i]) < Depth && !used[alloc_phys[i]]);
          used[alloc_phys[i]] = 1;
          pending[alloc_phys[i]] = 1;
          owner[alloc_phys[i]] = issue_tag[i];
          arch[live] = alloc_arch[i];
          dst[live] = alloc_phys[i];
          live++;
        end
      end
      next_tag += rob_idx_t'($countones(accepted));
      if (wb_enable[0]) begin
        pending[wb_phys[0]] = 0;
        value[wb_phys[0]] = write_data[0];
      end
      if (retire) begin
        assert (used[retire_phys] && !pending[retire_phys]);
        if (release_valid) begin
          assert (used[release_phys] && confirmed_mask[release_phys]);
          used[release_phys] = 0;
        end
        confirmed_valid[retire_arch] = 1;
        confirmed[retire_arch] = retire_phys;
        live--;
        for (int i = 0; i < live; i++) begin
          arch[i] = arch[i+1];
          dst[i] = dst[i+1];
        end
      end
      if (flush) begin
        used &= ~kill;
        pending &= ~kill;
        live = 0;
      end
      tick();
    end

    // A warm reset drops all architectural ownership, including the committed
    // f0 mapping. The old value stays in the unreset array.
    rst_n = 0;
    write_valid = '0;
    src_arch[0][0] = arch_idx_t'(32);
    tick();
    assert (status.used == '0 && src_mapped == '0 && !release_valid);
    foreach (confirmed[a]) assert (!maps.confirmed_q[a].valid && !maps.speculative_q[a].valid);
    assert (confirmed_valid[32] && prf.rf_data[confirmed[32]] == value[confirmed[32]]);

    $display("PASS physical registers W=%0d P=%0d", Width, Depth);
    $finish;
  end
endmodule
