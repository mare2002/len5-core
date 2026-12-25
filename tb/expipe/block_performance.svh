// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
// Observe the same reset-to-MMIO interval as memory_protocol_monitor.
  `define PERF_LSU `BP_BE.u_exec_stage.u_load_store_unit
  wire [31:0] buffered_stores = $countones(`PERF_LSU.u_store_buffer.occupied_slots);
  wire [31:0] buffered_loads  = $countones(~`PERF_LSU.u_load_buffer.free_slots);
  `undef PERF_LSU

  longint unsigned perf_last_store, perf_store_span, perf_store_pairs;
  longint unsigned perf_peak_lq, perf_peak_sq, perf_queue_cycles;
  bit              perf_queue_done;

  /* verilator lint_off BLKSEQ */
  always @(posedge clk_i) begin : measure_queues
    if (!rst_ni) begin
      perf_queue_cycles = 0;
      perf_queue_done   = 0;
      perf_last_store   = 0;
      perf_store_span   = 0;
      perf_store_pairs  = 0;
      perf_peak_lq      = 0;
      perf_peak_sq      = 0;
    end else if (!perf_queue_done) begin
      perf_queue_cycles++;

      if (dp2mem_store_valid && mem2dp_store_ready) begin
        if (perf_last_store != 0) begin
          perf_store_span += perf_queue_cycles - perf_last_store;
          if (perf_last_store + 1 == perf_queue_cycles) perf_store_pairs++;
        end

        perf_last_store = perf_queue_cycles;
      end

      if (64'(buffered_stores) > perf_peak_sq) perf_peak_sq = 64'(buffered_stores);
      if (64'(buffered_loads) > perf_peak_lq) perf_peak_lq = 64'(buffered_loads);

      if (exit_code_recv) begin
        perf_queue_done = 1;
        $display("BLOCK_MEMORY store_span=%0d store_pairs=%0d peak_sq=%0d peak_lq=%0d",
            perf_store_span, perf_store_pairs, perf_peak_sq, perf_peak_lq);
      end
    end
  end
  /* verilator lint_on BLKSEQ */

`ifdef LEN5_BLOCK_PERF
  `define PERF_CS `BP_BE.u_commit_stage
  `define PERF_ISSUE `BP_BE.u_issue_stage

  // Count lane stalls only at the first nonaccepted issue position.
  wire [Len5Cfg.ISSUE_WIDTH-1:0] perf_rob_stall, perf_table_stall;

  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_block_stall
    logic offered;

    assign offered = `PERF_ISSUE.cu_issue_enable && `PERF_ISSUE.ex_req_o[i] &&
                     `PERF_ISSUE.gen_grants[i].older_accepted;
    assign perf_rob_stall[i] = offered && !`PERF_CS.rob_ready[i];
    assign perf_table_stall[i] = offered && `BP_BE.block_mode && !`PERF_CS.group_ready[i] &&
                                 !`BP_BE.bb_redirect && !`BP_BE.serial;
  end

  longint unsigned perf_publications, perf_originals, perf_instructions, perf_merges;
  longint unsigned perf_reused, perf_squashed, perf_reclaimed, perf_rob_wait, perf_table_wait;
  longint unsigned perf_precise, perf_replay, perf_freed;
  longint unsigned perf_attempts, perf_full, perf_unresolved, perf_waiting;
  bit              perf_blocks_done;
  logic [Len5Cfg.PHYS_REGS-1:0] perf_last_used;
  logic perf_try, perf_capacity, perf_control, perf_pending;

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_merge_observation
    assign perf_try      = `PERF_CS.gen_blocks.u_blocks.merge_attempt;
    assign perf_capacity = `PERF_CS.gen_blocks.u_blocks.merge_full;
    assign perf_control  = `PERF_CS.gen_blocks.u_blocks.merge_unresolved;
    assign perf_pending  = `PERF_CS.gen_blocks.u_blocks.merge_waiting;
  end else begin : gen_no_merge_observation
    assign perf_try      = 1'b0;
    assign perf_capacity = 1'b0;
    assign perf_control  = 1'b0;
    assign perf_pending  = 1'b0;
  end

  /* verilator lint_off BLKSEQ */
  always @(posedge clk_i) begin : measure_publication
    if (!rst_ni) begin
      perf_publications = 0;
      perf_originals    = 0;
      perf_instructions = 0;
      perf_merges       = 0;
      perf_attempts     = 0;
      perf_full         = 0;
      perf_unresolved   = 0;
      perf_waiting      = 0;
      perf_reused       = 0;
      perf_squashed     = 0;
      perf_reclaimed    = 0;
      perf_rob_wait     = 0;
      perf_table_wait   = 0;
      perf_precise      = 0;
      perf_replay       = 0;
      perf_freed        = 0;
      perf_last_used    = '0;
      perf_blocks_done  = 0;
    end else if (!perf_blocks_done) begin
      if (`BP_BE.bb_publish) begin
        perf_publications++;
        perf_originals    += 64'(`BP_BE.bb_originals);
        perf_instructions += 64'(`BP_BE.bb_retired);
      end

      if (`PERF_CS.retire_valid_o) perf_precise++;
      if (`PERF_CS.restart) perf_replay++;
      if (`BP_BE.bb_merge) perf_merges++;
      if (perf_try) perf_attempts++;

      // A rejected search can encounter different blockers on adjacent pairs.
      if (!`BP_BE.bb_merge) begin
        if (perf_capacity) perf_full++;
        if (perf_control) perf_unresolved++;
        if (perf_pending) perf_waiting++;
      end

      if (`BP_BE.bb.reclaim) perf_reclaimed++;
      if (|perf_rob_stall) perf_rob_wait++;
      if (|perf_table_stall) perf_table_wait++;

      perf_squashed += 64'($countones(`BP_BE.bb_kill));
      perf_reused   += 64'($countones(`BP_BE.reuse_name & `BP_BE.alloc_valid));
      perf_freed    += 64'($countones(perf_last_used & ~`BP_BE.u_physical_reg_status.used));
      perf_last_used = `BP_BE.u_physical_reg_status.used;

      if (exit_code_recv) begin
        perf_blocks_done = 1;
        $display("BLOCK_PERF publications=%0d originals=%0d published=%0d precise=%0d replays=%0d",
            perf_publications, perf_originals, perf_instructions, perf_precise, perf_replay);
        $display("BLOCK_PERF merges=%0d squashed_slots=%0d reclaimed_slots=%0d reused_names=%0d freed_names=%0d",
            perf_merges, perf_squashed, perf_reclaimed, perf_reused, perf_freed);
        $display("BLOCK_PERF rob_stalls=%0d table_stalls=%0d", perf_rob_wait, perf_table_wait);
        $display("BLOCK_PERF merge_attempts=%0d full=%0d unresolved=%0d waiting=%0d",
            perf_attempts, perf_full, perf_unresolved, perf_waiting);
      end
    end
  end
  /* verilator lint_on BLKSEQ */

  `undef PERF_CS
  `undef PERF_ISSUE
`endif
