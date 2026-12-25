// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

module arith_result_tb;
  import len5_config_pkg::*;
  import expipe_pkg::*;

  bit clk;

  always #5 clk = ~clk;

  // -------------------
  // RESULT DISTRIBUTION
  // -------------------
  // Ascending local output IDs have gaps. The returning EU groups
  // deliberately differ from the groups implied by the RS entry index.
  localparam int Port[4] = '{0, 2, 4, 7};
  localparam logic [7:0] Outputs = 8'b1001_0101;

  bit [5:0] done;

  for (genvar t = 0; t < 6; t++) begin : gen_case
    localparam int unsigned Policy     = t / 2;
    localparam bit          RoundRobin = t % 2 != 0;

    bit rst_n, flush;
    bit [7:0] entries, ready;
    bit [7:0][1:0] unit_group;
    logic [7:0] valid, removed;
    logic [7:0][2:0] index;

    arith_result #(
      .DEPTH        (8),
      .PORTS        (8),
      .OUTPUTS      (Outputs),
      .RESULT_POLICY(Policy),
      .RR_ARBITER   (RoundRobin)
    ) dut (
      .clk_i      (clk),
      .rst_ni     (rst_n),
      .flush_i    (flush),
      .valid_i    (entries),
      .group_i    (unit_group),
      .remove_o   (removed),
      .cdb_ready_i(ready),
      .cdb_valid_o(valid),
      .cdb_idx_o  (index)
    );

    initial begin : scoreboard
      bit [31:0] random_state;
      bit [7:0] eligible, saved, accepted, visited, waiting, locked, offers;
      int held[4];
      int cancelled, parallel, partial;

      random_state = 32'h6c65_6e35 + t;
      held         = '{default: -1};

      for (int i = 0; i < 8; i++) unit_group[i] = 2'(i / 2);

      for (int cycle = 0; cycle < 536; cycle++) begin
        @(negedge clk);
        random_state = {random_state[30:0], random_state[31] ^ random_state[21] ^ random_state[1] ^ random_state[0]};
        rst_n        = cycle != 0 && cycle != 11;
        flush        = cycle == 9 || cycle == 264;
        ready        = random_state[7:0];
        entries      = (entries & ~accepted) | random_state[15:8];

        if (cycle % 5 == 0) entries &= ~random_state[23:16];

        // Saturate two rounds, stall every offer, then cancel one held
        // entry and reuse its index while the other ports remain blocked.
        case (cycle)
          0, 11: entries = '0;
          1, 2, 5: begin
            entries = '1;
            ready   = '1;
          end
          3, 7, 8, 10, 12: begin
            entries = '1;
            ready   = '0;
          end
          4: begin
            entries = '1;
            entries[held[0]] = 1'b0;
            ready = 8'b0001_0000;
          end
          6: begin
            entries = 8'h33;
            ready   = '1;
          end
          // Every accepted slot is immediately refilled. Alternating
          // outputs accept only held offers, yet must advance the round.
          13, 14, 15, 16, 17, 18, 19, 20: begin
            entries = '1;
            ready   = cycle[0] ? 8'b0001_0001 : 8'b1000_0100;
          end
          default: ;
        endcase

        #1;
        locked = '0;

        for (int g = 0; g < 4; g++) begin
          if (held[g] >= 0) begin
            if (!entries[held[g]] || flush) begin
              held[g] = -1;
              cancelled++;
            end else locked[held[g]] = 1'b1;
          end
        end

        // Held offers participate in the round until accepted or killed.
        eligible = flush ? '0 : entries;
        saved   &= eligible;
        waiting  = saved;
        offers   = '0;
        accepted = '0;

        for (int g = 0; g < 4; g++) begin
          int p, winner;
          bit [7:0] members, candidates;

          p       = Port[g];
          members = eligible;

          for (int i = 0; i < 8; i++) begin
            if (Policy == EU_STATIC && unit_group[i] != 2'(g)) members[i] = 0;
            if (Policy == RS_STATIC && i % 4 != g) members[i] = 0;
          end

          candidates = members & ~offers;

          // Only fresh selections exclude results reserved on other ports.
          if (Policy == RS_SHARED) candidates &= ~locked;
          if (|(saved & candidates)) candidates &= saved;

          winner = held[g];

          for (int i = 0; i < 8; i++) begin
            int slot;

            slot = RoundRobin ? i : 7-i;
            if (winner < 0 && candidates[slot]) winner = slot;
          end

          assert (valid[p] == (winner >= 0)) else $fatal(1, "case %0d cycle %0d output %0d valid", t, cycle, p);

          if (winner >= 0) begin
            assert (index[p] == 3'(winner)) else
              $fatal(1, "case %0d cycle %0d output %0d expected %0d got %0d", t, cycle, p, winner, index[p]);
            assert (!offers[winner]);
            offers[winner] = 1;

            if (ready[p]) begin
              accepted[winner] = 1;

              if (RoundRobin && !saved[winner]) waiting |= members;

              held[g] = -1;
            end else held[g] = winner;
          end
        end

        saved    = waiting & ~accepted;

        if (!rst_n) visited = '0;
        else visited |= accepted;

        assert (removed == accepted && !(|(valid & ~Outputs)));
        assert ({index[1], index[3], index[5], index[6]} == '0);

        if (&(valid | ~Outputs) && |accepted) parallel++;
        if ($countones(locked) >= 2 && |accepted) partial++;
        if (cycle == 2 && RoundRobin) assert (&visited);
        if (cycle == 6) assert ($countones(accepted) == (Policy == RS_SHARED ? 4 : 2));
        if (cycle == 20 && Policy == RS_SHARED && RoundRobin) begin
          assert (&visited) else $fatal(1, "Alternating stalls starved entries %b", ~visited);
        end
      end

      assert (&visited && cancelled > 1 && parallel > 0 && partial > 0);
      $display("PASS policy=%0d rr=%b cancelled=%0d parallel=%0d partial=%0d", Policy, RoundRobin, cancelled, parallel, partial);
      done[t] = 1;
    end
  end

  // ---------------------------
  // TWO ALUS, FOUR RESULT PORTS
  // ---------------------------
  function automatic len5_cfg configuration();
    len5_user_cfg_t cfg = DEFAULT_LEN5_USER_CFG;

    cfg.ISSUE_WIDTH          = 4;
    cfg.LEN5_MULTIPLE_ISSUES = 4;
    cfg.ALU_ISSUE_WIDTH      = 4;
    cfg.ALU_NUM_UNITS        = 2;
    cfg.NUM_CDB              = 4;
    cfg.CDB_ROWS             = '0;
    cfg.CDB_ROWS[0][1:0]     = {PORT_DIV, PORT_ALU};
    cfg.CDB_ROWS[1][1:0]     = {cdb_pair(PORT_ALU, 1), PORT_LOAD};
    cfg.CDB_ROWS[2][2:0]     = {cdb_pair(PORT_ALU, 2), PORT_STORE, PORT_BR};
    cfg.CDB_ROWS[3][2:0]     = {cdb_pair(PORT_ALU, 3), PORT_MUL, PORT_FPU};
    return build_config(cfg);
  endfunction

  localparam len5_cfg Cfg = configuration();
  typedef `LEN5_CDB_DATA_T(Cfg) cdb_t;
  typedef `LEN5_OP_DATA_T(Cfg) op_t;
  typedef `LEN5_ROB_IDX_T(Cfg) tag_t;

  bit reset_n;
  bit [3:0] issue, take;
  logic [3:0] available, result_valid;
  op_t [3:0] operands;
  tag_t [3:0] tags;
  cdb_t [3:0] results;

  alu_unit #(
    .Len5Cfg(Cfg)
  ) u_alu (
    .clk_i               (clk),
    .rst_ni              (reset_n),
    .flush_i             (1'b0),
    .block_mode_i        (1'b0),
    .issue_block_i       ('0),
    .kill_i              ('0),
    .merge_i             (1'b0),
    .absorbed_i          ('0),
    .survivor_i          ('0),
    .issue_valid_i       (issue),
    .issue_ready_o       (available),
    .issue_eu_ctl_i      ({4{ALU_ADD}}),
    .issue_rs1_i         (operands),
    .issue_rs2_i         (operands),
    .issue_dest_rob_idx_i(tags),
    .cdb_ready_i         (take),
    .cdb_valid_o         (result_valid),
    .cdb_data_o          (results),
    .cdb_valid_i         ('0),
    .cdb_data_i          ('0)
  );

  initial begin : burst
    bit [3:0] seen;
    cdb_t [3:0] stalled;

    assert (Cfg.ALU_RESULT_POLICY == RS_SHARED && $bits(u_alu.alu_rs_valid) == 2);

    for (int i = 0; i < 4; i++) begin
      tags[i]     = tag_t'(i);
      operands[i] = '{ready: 1'b1, rob_idx: '0, value: 64'(i)};
    end

    repeat (2) @(negedge clk);
    reset_n = 1;
    issue   = '1;

    assert (&available);
    @(negedge clk);
    issue = '0;
    assert (&u_alu.alu_rs_valid);
    @(negedge clk);
    assert (&u_alu.alu_rs_valid && $countones(result_valid) == 2);
    @(negedge clk);
    assert (&result_valid);

    stalled = results;
    take    = '1;
    #1;
    assert (&result_valid && results == stalled);

    for (int p = 0; p < 4; p++) begin
      assert (results[p].rob_idx < 4 && results[p].res_value == 64'(results[p].rob_idx) * 2);
      seen[results[p].rob_idx[1:0]] = 1;
    end
    assert (&seen);

    @(negedge clk);
    assert (result_valid == '0);
    $display("PASS two ALUs drained four distinct completed RS entries in one cycle");
    wait (&done);
    $finish;
  end
endmodule
