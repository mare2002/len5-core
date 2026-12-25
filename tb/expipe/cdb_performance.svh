// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
// Injected only into the instrumented full-core testbench.
  `define CDB_CS  `BP_BE.u_commit_stage
  `define CDB_ALU `BP_BE.u_exec_stage.u_alu_unit.u_arith_rs
  localparam int unsigned Channels = Len5Cfg.NUM_CDB;
  localparam int unsigned Sources = expipe_pkg::CDB_SOURCE_COUNT * Len5Cfg.CDB_PORTS;

  longint unsigned cdb_hist[Channels+1], cdb_uses[Channels], cdb_stalls[Channels];
  longint unsigned cdb_requests[Sources], cdb_wins[Sources], cdb_denied[Sources];
  longint unsigned cdb_wait[Sources], cdb_max_wait[Sources], cdb_blocked[Sources];
  longint unsigned cdb_writes[Channels], cdb_idle_loss, cdb_commit_wait, cdb_cycles;
  logic [Len5Cfg.ROB_IDX_LEN-1:0] cdb_last_tag[Sources];
  bit cdb_done, cdb_trace;

  initial cdb_trace = $test$plusargs("cdb_trace");

  // Consecutive denials are counted per transaction, including a final
  // denial before cancellation. A new ROB tag starts a new wait interval.
  /* verilator lint_off BLKSEQ */
  always @(posedge clk_i) begin : measure_cdb
    int accepted, source;
    bit busy, loss;

    if (!rst_ni) begin
      cdb_hist        = '{default: 0};
      cdb_uses        = '{default: 0};
      cdb_stalls      = '{default: 0};
      cdb_writes      = '{default: 0};
      cdb_requests    = '{default: 0};
      cdb_wins        = '{default: 0};
      cdb_denied      = '{default: 0};
      cdb_blocked     = '{default: 0};
      cdb_wait        = '{default: 0};
      cdb_max_wait    = '{default: 0};
      cdb_last_tag    = '{default: 0};
      cdb_idle_loss   = 0;
      cdb_commit_wait = 0;
      cdb_cycles      = 0;
      cdb_done        = 0;
    end else if (!cdb_done) begin
      cdb_cycles++;
      accepted = $countones(`BP_BE.cdb_others_valid & `BP_BE.comm_cdb_ready);
      cdb_hist[accepted]++;
      loss = 0;

      if (`CDB_CS.pending_o.total != 0 && !`BP_BE.bb_publish && !`BP_BE.retire_valid) cdb_commit_wait++;

      if (cdb_trace) begin
        $display("BUS %0d %h %h %h %h %h %h %h %h %h %h", cdb_cycles,
            `BP_BE.ex_cdb_valid, `BP_BE.cdb_ex_ready, `BP_BE.cdb_others_valid,
            `CDB_CS.complete, `BP_BE.wb_enable, `BP_BE.ex_mis_flush, `BP_BE.bb_kill,
            `BP_BE.issue_comm_valid, `BP_BE.bb_publish, `BP_BE.bb_retired);

        for (int u = 0; u < Len5Cfg.ALU_NUM_UNITS; u++) begin
          if (`CDB_ALU.completion_valid[u])
            $display("ALU %0d %0d %h", u, `CDB_ALU.completion_rob_idx[u], `CDB_ALU.eu_result_i[u]);
        end
      end

      for (int k = 0; k < Channels; k++) begin
        busy = 0;

        if (`BP_BE.cdb_others_valid[k]) begin
          if (`BP_BE.comm_cdb_ready[k]) cdb_uses[k]++;
          else cdb_stalls[k]++;
        end

        if (`BP_BE.wb_enable[k] && !`CDB_CS.csr_write) cdb_writes[k]++;

        if (cdb_trace && `CDB_CS.accept_cdb[k])
          $display("CAP %0d %0d %h %0d %b %0d", k, `CDB_CS.lookup_tag[k], `BP_BE.live_value[k],
              `CDB_CS.lookup_phys[k], `CDB_CS.lookup_write[k] && !`BP_BE.cdb_others_data[k].except_raised, `CDB_CS.lookup_block[k]);

        if (cdb_trace && `CDB_CS.complete[k])
          $display("REG %0d %0d %h %0d %b %0d", k, `BP_BE.wb_rob_idx[k], `BP_BE.wb_value[k],
              `BP_BE.wb_phys[k], `BP_BE.wb_valid[k], `CDB_CS.cdb_block_q[k]);

        // This reference walks the requested row, independently of the arbiter.
        // The production commit pipeline drains every input on each cycle.
        for (int r = 0; r < len5_config_pkg::CDB_RANKS; r++) begin
          if (Len5Cfg.CDB_ROWS[k][r] != 0) begin
            source = int'(Len5Cfg.CDB_ROWS[k][r][7:3]) * expipe_pkg::CDB_SOURCE_COUNT + int'(Len5Cfg.CDB_ROWS[k][r][2:0]) - 1;

            if (!`BP_BE.ex_cdb_valid[source] || `BP_BE.ex_mis_flush) begin
              cdb_wait[source] = 0;
            end else begin
              cdb_requests[source]++;
              assert (`BP_BE.cdb_ex_ready[source] == (!busy && `BP_BE.comm_cdb_ready[k]));

              if (`BP_BE.cdb_ex_ready[source]) begin
                assert (`BP_BE.ex_cdb_data[source] == `BP_BE.cdb_others_data[k]);
                cdb_wins[source]++;
                cdb_wait[source] = 0;
              end else begin
                if (busy) begin
                  cdb_denied[source]++;
                  loss = 1;
                end else cdb_blocked[source]++;

                if (cdb_last_tag[source] != `BP_BE.ex_cdb_data[source].rob_idx) cdb_wait[source] = 0;
                cdb_wait[source]++;
                if (cdb_wait[source] > cdb_max_wait[source]) cdb_max_wait[source] = cdb_wait[source];
              end

              cdb_last_tag[source] = `BP_BE.ex_cdb_data[source].rob_idx;
              busy = 1;
            end
          end
        end

        assert (busy == `BP_BE.cdb_others_valid[k]);
      end

      if (loss && accepted < Channels) cdb_idle_loss++;

      if (exit_code_recv) begin
        cdb_done = 1;
        $display("CDB_RUN %0d %0d %0d %0d %0d %h %h", cdb_cycles, cdb_idle_loss, cdb_commit_wait,
            Len5Cfg.ALU_NUM_UNITS, Channels, Len5Cfg.CDB_MASK, Len5Cfg.CDB_OUTPUTS);
        for (int n = 0; n <= Channels; n++) $display("CDB_HIST %0d %0d", n, cdb_hist[n]);
        for (int k = 0; k < Channels; k++)
          $display("CDB_BUS %0d %h %0d %0d %0d", k, Len5Cfg.CDB_ROWS[k], cdb_uses[k], cdb_stalls[k], cdb_writes[k]);
        for (int s = 0; s < Sources; s++)
          $display("CDB_SRC %0d %0d %0d %0d %0d %0d", s, cdb_requests[s], cdb_wins[s], cdb_denied[s], cdb_blocked[s], cdb_max_wait[s]);
      end
    end
  end
  /* verilator lint_on BLKSEQ */
  `undef CDB_ALU
  `undef CDB_CS
