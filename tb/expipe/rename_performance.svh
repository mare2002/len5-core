// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
// Sample with memory_protocol_monitor through its first MMIO exit observation.
  longint unsigned perf_cycles, perf_cdb_contention, perf_last_load, perf_load_span, perf_pairs;
  longint unsigned perf_prf_sum, perf_prf_peak, perf_prf_stalls;
  bit              perf_done;

`ifdef LEN5_RENAMED
  wire [31:0] perf_prf_used = $countones(`BP_BE.u_physical_reg_status.used);
  wire [Len5Cfg.ISSUE_WIDTH-1:0] perf_prf_stall;

  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_measure_alloc
    assign perf_prf_stall[i] = `BP_BE.issue_write[i] && !`BP_BE.rename_ready[i] &&
        `BP_BE.rob_ready[i] && `BP_BE.u_issue_stage.gen_grants[i].older_accepted &&
        ((`BP_BE.u_issue_stage.cu_issue_enable && !`BP_BE.u_issue_stage.operand_serializing[i]) ||
         (i == 0 && `BP_BE.u_issue_stage.cu_issue_special));
  end
`endif

  /* verilator lint_off BLKSEQ */
  always @(posedge clk_i) begin
    if (!rst_ni) begin
      perf_cycles         = 0;
      perf_cdb_contention = 0;
      perf_last_load      = 0;
      perf_load_span      = 0;
      perf_pairs          = 0;
      perf_prf_sum        = 0;
      perf_prf_peak       = 0;
      perf_prf_stalls     = 0;
      perf_done           = 0;
    end else if (!perf_done) begin
      perf_cycles++;
`ifdef LEN5_CDB_PERF
      // Independent winners are not in contention with one another.
      if (|(`BP_BE.ex_cdb_valid & ~`BP_BE.cdb_ex_ready) && !`BP_BE.ex_mis_flush) perf_cdb_contention++;
`else
      if ($countones(`BP_BE.ex_cdb_valid) > 1) perf_cdb_contention++;
`endif

      if (dp2mem_load_valid && mem2dp_load_ready) begin
        if (perf_last_load != 0) begin
          perf_load_span += perf_cycles - perf_last_load;
          if (perf_last_load + 1 == perf_cycles) perf_pairs++;
        end
        perf_last_load = perf_cycles;
      end

`ifdef LEN5_RENAMED
      perf_prf_sum += 64'(perf_prf_used);
      if (perf_prf_peak < 64'(perf_prf_used)) perf_prf_peak = 64'(perf_prf_used);
      if (|perf_prf_stall) perf_prf_stalls++;
`endif

      if (exit_code_recv) begin
        perf_done = 1;
        $display("RENAME_PERF cycles=%0d cdb_contended=%0d load_span=%0d pairs=%0d used=%0d peak=%0d stalls=%0d",
            perf_cycles, perf_cdb_contention, perf_load_span, perf_pairs, perf_prf_sum, perf_prf_peak, perf_prf_stalls);
      end
    end
  end
  /* verilator lint_on BLKSEQ */

  // Sample the branch monitor after it has accounted for the same final edge.
  always @(negedge clk_i) begin
    if (perf_done && exit_cnt_q == 0)
      $display("RENAME_BP restart_windows=%0d first_correct_issue_cycles=%0d missing_samples=%0d",
          bp_windows, bp_first_issue_delay, bp_missing);
  end
