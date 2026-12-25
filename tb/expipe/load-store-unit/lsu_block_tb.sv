// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: SHL-2.0
`include "len5_typedef.svh"

// Block and precise store paths share the original SQ and CDB.
module lsu_block_tb #(
  parameter bit FIFO = 0,
  parameter bit SPILL = 1,
  parameter bit PIPE_DEP = 0,
  parameter int unsigned NUM_CDB = 1
);
  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;

  function automatic len5_cfg configuration();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;
    cfg.ISSUE_WIDTH                 = 2;
    cfg.NUM_CDB                     = NUM_CDB;
    if (NUM_CDB == 2) begin
      cfg.CDB_ROWS[0] = cdb_row_t'({PORT_STORE, PORT_DIV, PORT_MUL, PORT_ALU});
      cfg.CDB_ROWS[1] = cdb_row_t'({PORT_BR, PORT_FPU, PORT_LOAD});
    end
    cfg.LSU_ISSUE_WIDTH             = 2;
    cfg.LDBUFF_ISSUE_WIDTH          = 2;
    cfg.STBUFF_ISSUE_WIDTH          = 2;
    cfg.LSU_USE_FIFO                = FIFO;
    cfg.LSU_FIFO_DEPTH              = 4;
    cfg.LDBUFF_DEPTH                = 4;
    cfg.STBUFF_DEPTH                = 4;
    cfg.ROB_DEPTH                   = 32;
    cfg.LEN5_STORE_LOAD_FWD_EN      = 1;
    cfg.LOAD_BUFFER_DRAIN_ON_FLUSH  = 1;
    cfg.LSU_SPILL_SKIP              = SPILL;
    cfg.LDBUFF_RR_ARBITER           = FIFO;
    cfg.LDBUFF_PIPE_DEP_EN          = PIPE_DEP;
    cfg.BB_COMMIT_EN                = 1;
    cfg.BB_MAX_STORES               = 2;
    cfg.BB_DEPTH                    = 4;
    cfg.BB_DMEM_BASE                = 64'h1000;
    cfg.BB_DMEM_SIZE                = 4096;
    cfg.BB_SERIAL_ADDR              = 64'h8000_0000;
    cfg.BB_EXIT_ADDR                = 64'h8000_0008;
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = configuration();
  localparam bit ConfigValid = check_build(Cfg);
  typedef `LEN5_ROB_IDX_T(Cfg) rob_idx_t;
  typedef `LEN5_BB_IDX_T(Cfg) bb_idx_t;
  typedef `LEN5_OP_DATA_T(Cfg) operand_t;
  typedef `LEN5_CDB_DATA_T(Cfg) result_t;
  typedef logic [Cfg.BUFF_IDX_LEN-1:0] tag_t;

  logic clk = 0, rst_n = 0, flush = 0;
  logic block_mode = 1, merge = 0, publish = 0, stores_busy;
  bb_idx_t [1:0] owner;
  bb_idx_t absorbed, survivor, publish_block;
  logic [3:0] kill = '0;
  logic [1:0] request = '0, issue_ready;
  eu_ctl_t [1:0] controls;
  operand_t [1:0] rs1, rs2;
  logic [1:0][63:0] imm = '0;
  rob_idx_t [1:0] rob;
  logic store_authorized = 0;
  rob_idx_t permission_idx;
  logic    [NUM_CDB-1:0] broadcast_valid = '0;
  result_t [NUM_CDB-1:0] broadcast = '0;
  result_t load_result, store_result;
  logic load_result_valid, store_result_valid, load_result_ready = 0, store_result_ready = 0;
  logic load_req, load_ready = 1, load_rsp = 0, load_rsp_ready;
  logic [63:0] load_addr, load_rdata;
  logic [7:0] load_be;
  tag_t load_tag, load_rsp_tag;
  logic load_fault = 0;
  logic store_req, store_ready = 1, store_rsp = 0, store_rsp_ready;
  logic [63:0] store_addr, store_wdata;
  logic [7:0] store_be;
  tag_t store_tag, store_rsp_tag;
  logic store_fault = 0;

  load_store_unit #(
    .Len5Cfg(Cfg)
  ) dut (
    .clk_i                    (clk),
    .rst_ni                   (rst_n),
    .mis_flush_i              (flush),
    .except_flush_i           (flush),
    .block_mode_i             (block_mode),
    .issue_block_i            (owner),
    .kill_i                   (kill),
    .merge_i                  (merge),
    .absorbed_i               (absorbed),
    .survivor_i               (survivor),
    .publish_i                (publish),
    .publish_block_i          (publish_block),
    .stores_busy_o            (stores_busy),
    .issue_valid_i            (request),
    .issue_ready_o            (issue_ready),
    .issue_eu_ctl_i           (controls),
    .issue_rs1_i              (rs1),
    .issue_rs2_i              (rs2),
    .issue_imm_i              (imm),
    .issue_dest_rob_idx_i     (rob),
    .comm_sb_mem_clear_i      (store_authorized),
    .comm_sb_mem_idx_o        (permission_idx),
    .cdb_valid_i              (broadcast_valid),
    .cdb_data_i               (broadcast),
    .cdb_lb_ready_i           (load_result_ready),
    .cdb_sb_ready_i           (store_result_ready),
    .cdb_lb_valid_o           (load_result_valid),
    .cdb_sb_valid_o           (store_result_valid),
    .cdb_lb_data_o            (load_result),
    .cdb_sb_data_o            (store_result),
    .mem_load_valid_o         (load_req),
    .mem_load_ready_i         (load_ready),
    .mem_load_valid_i         (load_rsp),
    .mem_load_ready_o         (load_rsp_ready),
    .mem_load_we_o            (),
    .mem_load_addr_o          (load_addr),
    .mem_load_be_o            (load_be),
    .mem_load_tag_o           (load_tag),
    .mem_load_tag_i           (load_rsp_tag),
    .mem_load_rdata_i         (load_rdata),
    .mem_load_except_raised_i (load_fault),
    .mem_load_except_code_i   (E_LD_ACCESS_FAULT),
    .mem_store_valid_o        (store_req),
    .mem_store_ready_i        (store_ready),
    .mem_store_valid_i        (store_rsp),
    .mem_store_ready_o        (store_rsp_ready),
    .mem_store_we_o           (),
    .mem_store_addr_o         (store_addr),
    .mem_store_be_o           (store_be),
    .mem_store_wdata_o        (store_wdata),
    .mem_store_tag_o          (store_tag),
    .mem_store_tag_i          (store_rsp_tag),
    .mem_store_except_raised_i(store_fault),
    .mem_store_except_code_i  (E_ST_ACCESS_FAULT)
  );

  // Independent memory log. Every accepted request retains its tag until
  // explicitly acknowledged, including canceled loads and posted writes.
  int cycles = 0, reads = 0, writes = 0;
  logic [3:0] pending_reads = '0, pending_writes = '0;
  tag_t read_tag[16], write_tag[16];
  logic [63:0] read_address[16], write_address[16], write_data[16];
  int read_cycle[16], write_cycle[16];

  always @(posedge clk) begin
    cycles++;
    assert (cycles < 500) else $fatal(1, "LSU progress timeout");

    if (load_req && load_ready) begin
      assert (!pending_reads[load_tag]) else $fatal(1, "live load tag reused");
      pending_reads[load_tag] = 1;
      read_tag[reads] = load_tag;
      read_address[reads] = load_addr;
      read_cycle[reads] = cycles;
      reads++;
    end

    if (store_req && store_ready) begin
      assert (!pending_writes[store_tag]) else $fatal(1, "live store tag reused");
      pending_writes[store_tag] = 1;
      write_tag[writes] = store_tag;
      write_address[writes] = store_addr;
      write_data[writes] = store_wdata;
      write_cycle[writes] = cycles;
      writes++;
    end

    if (load_rsp) begin
      assert (load_rsp_ready && pending_reads[load_rsp_tag]) else $fatal(1, "load response lost");
      pending_reads[load_rsp_tag] = 0;
    end

    if (store_rsp) begin
      assert (store_rsp_ready && pending_writes[store_rsp_tag]) else $fatal(1, "store response lost");
      pending_writes[store_rsp_tag] = 0;
    end
  end

  task automatic tick();
    #4 clk = 1;
    #5 clk = 0;
    #1;
  endtask

  task automatic lane(int index, bb_idx_t block_id, rob_idx_t id, ldst_width_t width,
                      logic [63:0] address, logic [63:0] value = 0);
    owner[index] = block_id;
    rob[index] = id;
    controls[index].lsu = width;
    rs1[index].ready = 1;
    rs1[index].value = address;
    rs2[index].ready = 1;
    rs2[index].value = value;
    request[index] = 1;
  endtask

  task automatic send();
    #1;
    assert ((request & issue_ready) == request) else $fatal(1, "unexpected issue stall at %0d", cycles);
    tick();
    request = '0;
  endtask

  task automatic return_load(int index, logic [63:0] value);
    load_rsp_tag = read_tag[index];
    load_rdata = value;
    load_rsp = 1;
    tick();
    load_rsp = 0;
  endtask

  task automatic return_store(int index, bit fault = 0);
    store_rsp_tag = write_tag[index];
    store_fault = fault;
    store_rsp = 1;
    tick();
    store_rsp = 0;
    store_fault = 0;
  endtask

  task automatic check_result(bit store, rob_idx_t id, logic [63:0] value, except_code_t fault = E_UNKNOWN);
    result_t result;
    while (!(store ? store_result_valid : load_result_valid)) tick();
    result = store ? store_result : load_result;
    assert (result.rob_idx == id && result.res_value == value && result.except_raised == (fault != E_UNKNOWN) &&
            (fault == E_UNKNOWN || result.except_code == fault))
    else $fatal(1, "bad completion at %0d, id=%0d wanted=%0d data=%h code=%0d",
                cycles, result.rob_idx, id, result.res_value, result.except_code);
    store_result_ready = store;
    load_result_ready = !store;
    tick();
    store_result_ready = 0;
    load_result_ready = 0;
  endtask

  task automatic redirect(logic [3:0] mask);
    kill = mask;
    tick();
    kill = '0;
  endtask

  task automatic commit_block(bb_idx_t id);
    publish = 1;
    publish_block = id;
    tick();
    publish = 0;
  endtask

  task automatic wake_pair(logic [63:0] address, logic [63:0] value);
    broadcast[NUM_CDB-1].rob_idx   = 26;
    broadcast[NUM_CDB-1].res_value = address;
    broadcast[0].rob_idx           = 27;
    broadcast[0].res_value         = value;
    broadcast_valid                = '1;
  endtask

  task automatic check_parallel_wakeup();
    int prior_writes, prior_reads;
    logic [63:0] address, value;

    prior_reads = reads;
    for (int attempt = 0; attempt < 2; attempt++) begin
      prior_writes = writes;
      address = 64'h1300 + 64'(attempt)*8;
      value   = attempt == 0 ? 64'hfabc_def0_1122_3344 : '0;
      lane(0, 0, 8, S_DOUBLEWORD, 0);
      lane(1, 0, 9, L_DOUBLEWORD, 0);
      rs1[0] = '{ready: 0, rob_idx: 26, value: '0};
      rs1[1] = rs1[0];
      rs2[0] = '{ready: 0, rob_idx: 27, value: 64'hbad};

      // Exercise both insertion and resident wakeup. A single edge supplies
      // the two bases and the independent store data.
      if (attempt == 0) wake_pair(address, value);
      send();
      if (attempt == 1) begin
        repeat (4) tick();
        assert (!store_result_valid && !load_result_valid);
        wake_pair(address, value);
        tick();
      end
      broadcast_valid = '0;
      while (!load_result_valid || !store_result_valid) tick();
      repeat (3) tick();
      assert (load_result.rob_idx == 9 && load_result.res_value == value && !load_result.except_raised);
      assert (store_result.rob_idx == 8 && store_result.res_value == address && !store_result.except_raised);
      assert (reads == prior_reads && writes == prior_writes);

      load_result_ready = 1;
      store_result_ready = attempt == 1;
      tick();
      load_result_ready = 0;
      store_result_ready = 0;
      if (attempt == 0) begin
        assert (store_result_valid && !load_result_valid);
        check_result(1, 8, address);
      end
      assert (!store_result_valid && !load_result_valid);
      commit_block(0);
      while (writes == prior_writes) tick();
      assert (write_data[prior_writes] == value && write_address[prior_writes] == address);
      return_store(prior_writes);
      repeat (2) tick();
      assert (writes == prior_writes+1 && reads == prior_reads && !stores_busy);
    end
  endtask

  initial begin
    assert (ConfigValid) else $fatal(1, "bad test configuration");
    repeat (2) tick();
    rst_n = 1;

    // A known disjoint load passes a blocked older alias despite missing
    // store data. A second memory request follows while the first is pending.
    lane(0, 1, 1, S_DOUBLEWORD, 'h1000);
    rs2[0].ready = 0;
    rs2[0].rob_idx = 24;
    lane(1, 1, 2, L_BYTE_U, 'h1001);
    send();
    lane(0, 1, 3, L_DOUBLEWORD, 'h1010);
    lane(1, 1, 4, L_DOUBLEWORD, 'h1018);
    send();
    while (reads < 2) tick();
    assert (read_address[0] == 'h1010 && read_address[1] == 'h1018 &&
            read_cycle[1] == read_cycle[0]+1 && $countones(pending_reads) == 2)
    else $fatal(1, "younger independent loads serialized");
    assert (!store_result_valid && !load_result_valid && writes == 0)
    else $fatal(1, "blocked alias completed");

    // Complete the younger load first and hold the CDB. The earlier store
    // wakes later, so the first store preparation on the CDB is the second.
    return_load(1, 'h4444);
    lane(0, 2, 5, S_DOUBLEWORD, 'h1020, 'h1234);
    send();
    while (!store_result_valid) tick();
    broadcast[0].rob_idx = 24;
    broadcast[0].res_value = 'hbeef;
    broadcast_valid = 1;
    tick();
    broadcast_valid = 0;
    repeat (2) tick();
    check_result(1, 5, 'h1020);
    check_result(1, 1, 'h1000);
    check_result(0, 4, 'h4444);
    check_result(0, 2, 'hbe);
    assert (reads == 2 && writes == 0 && !stores_busy) else $fatal(1, "bad forwarding or early store");

    // Merge the prepared store with an outstanding load. Reuse the old ID
    // immediately, squash that ID and confirm both surviving owners.
    absorbed = 1;
    survivor = 2;
    merge = 1;
    return_load(0, 'h3333);
    merge = 0;
    lane(0, 1, 6, S_WORD, 'h1040, 'h99);
    send();
    while (!store_result_valid) tick();
    kill = 4'b0010;
    #1;
    assert (!store_result_valid) else $fatal(1, "killed held result escaped");
    tick();
    kill = 0;
    check_result(0, 3, 'h3333);

    // Issue an independent read while authorized writes are in flight. A
    // second block receives a forwarded byte from an unacknowledged write.
    store_ready = 0;
    commit_block(2);
    assert (stores_busy && store_req && store_addr == 'h1000 && writes == 0)
    else $fatal(1, "publication lost merged store");
    lane(0, 3, 7, L_DOUBLEWORD, 'h1030);
    lane(1, 3, 8, L_BYTE_U, 'h1021);
    send();
    while (!load_req) tick();
    store_ready = 1;
    tick();
    tick();
    assert (reads == 3 && writes == 2 && read_cycle[2] == write_cycle[0] &&
            write_cycle[1] == write_cycle[0]+1 && write_address[0] == 'h1000 && write_address[1] == 'h1020 &&
            write_data[0] == 'hbeef && write_data[1] == 'h1234 && $countones(pending_writes) == 2)
    else $fatal(1, "missing parallel memory transactions");
    check_result(0, 8, 'h12);

    // Block reuse and full replay cannot undo authorized writes. Return
    // younger responses first and keep the older address alive for forwarding.
    redirect(4'b0100);
    return_store(1);
    flush = 1;
    tick();
    flush = 0;
    assert (stores_busy && writes == 2 && reads == 3) else $fatal(1, "issued writes lost on flush");
    return_store(0);
    repeat (3) tick();
    assert (!stores_busy && writes == 2) else $fatal(1, "posted write replayed or leaked");

    // A delayed killed load keeps its physical memory tag. Reuse the ROB
    // index and logical owner before that reply, then drain it under CDB stall.
    lane(0, 3, 7, L_DOUBLEWORD, 'h1040);
    send();
    while (reads < 4) tick();
    assert (read_tag[3] != read_tag[2]) else $fatal(1, "killed request tag recycled");
    return_load(3, 'h7777);
    lane(0, 3, 9, L_DOUBLEWORD, 'h1050);
    send();
    while (reads < 5) tick();
    assert (load_result_valid && load_result.rob_idx == 7) else $fatal(1, "held result blocked request");
    return_load(2, 'hdead);
    check_result(0, 7, 'h7777);
    kill = 4'b1000;
    return_load(4, 'hdead);
    kill = 0;
    repeat (3) tick();
    assert (!load_result_valid && !store_result_valid) else $fatal(1, "late killed response leaked");

    // A selective kill must cancel a stalled request even when memory becomes ready.
    load_ready = 0;
    lane(0, 3, 9, L_DOUBLEWORD, 'h1058);
    send();
    while (!load_req) tick();
    tick();
    load_ready = 1;
    redirect(4'b1000);
    assert (reads == 5 && pending_reads == 0 && !load_req && !load_result_valid && &dut.u_load_buffer.free_slots)
    else $fatal(1, "killed stalled load accepted or retained its tag");

    // A same-block partial overlap cannot wait for its own publication.
    lane(0, 0, 10, S_BYTE, 'h1100, 'hff);
    lane(1, 0, 11, L_WORD, 'h1100);
    send();
    check_result(1, 10, 'h1100);
    check_result(0, 11, 'h1100, E_LD_ACCESS_FAULT);
    redirect(4'b0001);

    // Reject stores that can still fault and speculative I/O reads. No
    // irreversible transaction is permitted until ordered replay.
    lane(0, 0, 12, S_WORD, 'h2000, 'h123);
    lane(1, 0, 13, L_BYTE_U, 64'h8000_0000);
    send();
    check_result(1, 12, 'h2000, E_ST_ACCESS_FAULT);
    check_result(0, 13, 64'h8000_0000, E_LD_ACCESS_FAULT);
    redirect(4'b0001);
    lane(0, 0, 15, S_BYTE, 64'h8000_0008, 'hff);
    send();
    check_result(1, 15, 64'h8000_0008, E_ST_ACCESS_FAULT);
    redirect(4'b0001);
    lane(0, 0, 14, S_WORD, 'h1001, 'h99);
    send();
    check_result(1, 14, 'h1001, E_ST_ADDR_MISALIGNED);
    redirect(4'b0001);
    assert (reads == 5 && writes == 2) else $fatal(1, "speculative I/O or unsafe store issued");

    block_mode = 0;
    lane(0, 0, 12, S_WORD, 'h2000, 'h123);
    send();
    repeat (6) tick();
    assert (!store_result_valid && !store_req && permission_idx == 12)
    else $fatal(1, "replay issued without ROB permission");
    store_authorized = 1;
    while (writes < 3) tick();
    assert (!store_result_valid && write_address[2] == 'h2000)
    else $fatal(1, "precise store completed before response");
    return_store(2, 1);
    check_result(1, 12, 'h2000, E_ST_ACCESS_FAULT);
    store_authorized = 0;
    assert (pending_reads == 0 && pending_writes == 0 && reads == 5 && writes == 3)
    else $fatal(1, "incorrect transaction accounting");
    // Merge an allocation on the FIFO output edge. An older store with
    // unknown address blocks its younger load. A younger store with the
    // same address as the load cannot supply it.
    block_mode = 1;
    lane(0, 2, 16, S_WORD, 0, 'hfeed);
    rs1[0].ready = 0;
    rs1[0].rob_idx = 26;
    lane(1, 2, 17, L_WORD, 'h1080);
    send();
    absorbed = 2;
    survivor = 1;
    merge = 1;
    tick();
    merge = 0;
    redirect(4'b0100);
    lane(0, 3, 18, S_WORD, 'h1080, 'hbad);
    send();
    check_result(1, 18, 'h1080);
    repeat (3) tick();
    assert (reads == 5 && !load_result_valid) else $fatal(1, "unresolved store missed");
    broadcast[0].rob_idx = 26;
    broadcast[0].res_value = 'h1060;
    broadcast_valid = 1;
    tick();
    broadcast_valid = 0;
    check_result(1, 16, 'h1060);
    while (reads < 6) tick();
    assert (read_address[5] == 'h1080) else $fatal(1, "younger store interfered with older load");
    return_load(5, 'h1717);
    check_result(0, 17, 'h1717);

    // Kill only the younger prepared store while accepting a correct-path
    // load. The saved SQ boundary must exclude the discarded suffix.
    lane(0, 0, 19, L_WORD, 'h1060);
    kill = 4'b1000;
    send();
    kill = 0;
    check_result(0, 19, 'hfeed);
    assert (reads == 6 && writes == 3) else $fatal(1, "surviving store not forwarded");
    commit_block(1);
    while (writes < 4) tick();
    assert (write_address[3] == 'h1060 && write_data[3] == 'hfeed) else $fatal(1, "merged store lost");

    // The next block can publish while the previous write awaits response.
    // Its configured MMIO alias becomes visible exactly once.
    lane(0, 0, 20, S_BYTE, 64'h8000_0000, 'h55);
    send();
    check_result(1, 20, 64'h8000_0000);
    assert (writes == 4 && stores_busy) else $fatal(1, "early MMIO write");
    commit_block(0);
    while (writes < 5) tick();
    assert ($countones(pending_writes) == 2 && write_address[4] == 64'h8000_0000 &&
            write_data[4] == 'h55) else $fatal(1, "publication blocked by older store");
    return_store(3);
    return_store(4);
    repeat (2) tick();

    // Selectively kill a load after acceptance and reuse both logical IDs.
    // A killed result already held for the CDB is canceled on the same edge.
    lane(0, 3, 21, L_WORD, 'h1088);
    lane(1, 3, 22, L_WORD, 'h1090);
    send();
    while (reads < 8) tick();
    return_load(6, 'hdead);
    assert (load_result_valid) else $fatal(1, "expected held result");
    kill = 4'b1000;
    #1;
    assert (!load_result_valid) else $fatal(1, "killed held load escaped");
    tick();
    kill = 0;
    lane(0, 3, 22, L_WORD, 'h10a0);
    send();
    while (reads < 9) tick();
    assert (read_tag[7] != read_tag[8]) else $fatal(1, "selective kill recycled a memory tag");
    return_load(7, 'hdead);
    return_load(8, 'h2222);
    check_result(0, 22, 'h2222);
    repeat (3) tick();
    assert (!load_result_valid && !store_result_valid && !stores_busy && pending_reads == 0 &&
            pending_writes == 0 && reads == 9 && writes == 5)
    else $fatal(1, "LSU leaked state or duplicate transaction");
    // A full LQ holds the next mixed bundle inside the allocation FIFO.
    // Merge that stalled bundle, then kill a younger FIFO suffix.
    if (FIFO) begin
      for (int pair_idx = 0; pair_idx < 2; pair_idx++) begin
        lane(0, 0, rob_idx_t'(2*pair_idx+1), L_WORD, 64'h1200 + 64'(pair_idx)*8);
        lane(1, 0, rob_idx_t'(2*pair_idx+2), L_WORD, 64'h1204 + 64'(pair_idx)*8);
        send();
      end
      while (reads < 13) tick();
      assert ($countones(pending_reads) == 4) else $fatal(1, "LQ did not fill");
      lane(0, 1, 5, L_WORD, 'h1220);
      lane(1, 1, 6, S_WORD, 'h1230, 'h66);
      send();
      lane(0, 3, 7, L_WORD, 'h1240);
      send();
      absorbed = 1;
      survivor = 2;
      merge = 1;
      tick();
      merge = 0;
      redirect(4'b1010);
      for (int index = 9; index < 13; index++) begin
        return_load(index, 64'(index));
        check_result(0, rob_idx_t'((read_address[index] - 64'h1200) / 4 + 1), 64'(index));
      end
      while (reads < 14) tick();
      assert (read_address[13] == 'h1220) else $fatal(1, "wrong FIFO survivor");
      return_load(13, 'h55);
      check_result(0, 5, 'h55);
      check_result(1, 6, 'h1230);
      commit_block(2);
      while (writes < 6) tick();
      assert (write_address[5] == 'h1230 && write_data[5] == 'h66) else $fatal(1, "lost queued store");
      return_store(5);
      repeat (3) tick();
      assert (reads == 14 && writes == 6 && !stores_busy && pending_reads == 0 && pending_writes == 0)
      else $fatal(1, "FIFO suffix survived cancellation");
    end
    if (NUM_CDB == 2) check_parallel_wakeup();
    $display("PASS block LSU fifo=%b spill_skip=%b pipe_dep=%b reads=%0d writes=%0d CDB=%0d",
             FIFO, SPILL, PIPE_DEP, reads, writes, NUM_CDB);
    $finish;
  end
endmodule
