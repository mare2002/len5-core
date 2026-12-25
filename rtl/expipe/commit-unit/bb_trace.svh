// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
// Simulation-only instruction history. The backend includes this file inside
// its synthesis guard. A completion frees its ROB tag long before publication.
  typedef struct packed {
    `LEN5_BB_IDX_T(Len5Cfg) owner;
    rob_idx_t               tag;
    logic [XLEN-1:0]        pc;
    logic [ILEN-1:0]        instruction;
    logic [REG_IDX_LEN-1:0] rd;
    logic                   write;
    logic                   fp;
    logic                   done;
    logic                   fault;
    logic [XLEN-1:0]        value;
  } trace_entry_t;

  localparam int unsigned TraceDepth = Len5Cfg.BB_COMMIT_EN ? Len5Cfg.BB_MAX_INSTR * Len5Cfg.BB_DEPTH : 1;

  trace_entry_t bb_trace[TraceDepth];
  int unsigned  bb_trace_count;

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_block_trace
    trace_entry_t pending[$];

    // Consumers sample the published array after this edge. Queue operations
    // are ordered here so a new producer cannot overwrite an older result.
    /* verilator lint_off BLKSEQ */
    always @(posedge clk_i) begin : ledger
      trace_entry_t item;
      int owners;

      bb_trace_count = 0;

      if (!rst_ni || ex_mis_flush) begin
        pending.delete();
      end else if (block_mode) begin
        for (int k = 0; k < Channels; k++) begin
          if (u_commit_stage.complete[k]) begin
            owners = 0;

            foreach (pending[i]) begin
              item = pending[i];
              if (!item.done && item.tag == u_commit_stage.cdb_q[k].rob_idx) begin
                item.done  = 1'b1;
                item.value = u_commit_stage.cdb_q[k].res_value;
                item.fault = u_commit_stage.cdb_q[k].except_raised;
                pending[i] = item;
                owners++;
              end
            end

            assert (owners == 1) else $fatal(1, "Unowned or duplicate registered completion");
          end
        end

        // Killed blocks form a suffix even when an older block has merged.
        while (pending.size() > 0 && bb_kill[pending[$].owner]) item = pending.pop_back();

        if (bb_publish) begin
          assert (bb_retired != '0 && int'(bb_retired) <= TraceDepth);
          bb_trace_count = int'(bb_retired);

          for (int i = 0; i < bb_trace_count; i++) begin
            assert (pending.size() > 0) else $fatal(1, "Publication exceeds issued instructions");
            item = pending.pop_front();
            assert (item.owner == bb_head && item.done && !item.fault)
            else $fatal(1, "Invalid publication at %h", item.pc);
            bb_trace[i] = item;
          end

          assert (pending.size() == 0 || pending[0].owner != bb_head)
          else $fatal(1, "Partial block publication");
        end

        if (bb_merge || |bb_kill) begin
          foreach (pending[i]) begin
            item = pending[i];
            assert (!bb_kill[item.owner]);

            if (bb_merge && item.owner == bb_absorbed) begin
              item.owner = bb_survivor;
              pending[i] = item;
            end
          end
        end

        for (int i = 0; i < Width; i++) begin
          if (issue_comm_valid[i]) begin
            item = '0;
            item.owner       = issue_block[i];
            item.tag         = comm_issue_rob_tail_idx[i];
            item.pc          = issue_comm_rob_data[i].instr_pc;
            item.instruction = issue_comm_instr[i].raw;
            item.rd          = issue_comm_rob_data[i].rd_idx;
            item.fp          = issue_comm_rob_data[i].rd_fp;
            item.write       = issue_comm_rob_data[i].rd_upd;
            item.done        = issue_comm_rob_data[i].res_ready;
            item.fault       = item.done && issue_comm_rob_data[i].result.exception_or_redirect;
            pending.push_back(item);
          end
        end
      end else begin
        assert (pending.size() == 0) else $fatal(1, "Block instructions leaked into precise execution");
      end
    end
    /* verilator lint_on BLKSEQ */
  end else begin : gen_no_block_trace
    assign bb_trace_count = '0;
    assign bb_trace[0]    = '0;
  end
