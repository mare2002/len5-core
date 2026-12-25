`include "len5_typedef.svh"
// Copyright 2022 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: rob.sv
// Author: Michele Caon
// Date: 14/07/2022

/**
 * @brief Reorder buffer
 *
 * @details Ordered issue and replay use circular indices. Block issue
 *          allocates vacant slots and releases them on registered completion.
 */
module rob #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type slot_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type bb_event_t = `LEN5_BB_EVENT_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type issue_count_t = `LEN5_ISSUE_COUNT_T(Len5Cfg),
  localparam type phys_idx_t = logic [$clog2(Len5Cfg.PHYS_REGS)-1:0],
  localparam int unsigned Channels = Len5Cfg.NUM_CDB,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam int unsigned Depth = Len5Cfg.ROB_DEPTH
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // Block ownership. Ordered execution and replay share the same counters.
  input  bb_event_t          bb_i,
  input  slot_t [Width-1:0] issue_block_i,
  output slot_t                  [Channels-1:0] lookup_block_o,
  output expipe_pkg::retirement_pending_t pending_o,

  // Issue stage
  input  logic                   [Width-1:0] issue_accept_i,
  output logic                   [Width-1:0] issue_ready_o,
  input  expipe_pkg::rob_entry_t [Width-1:0] issue_data_i,
  input  phys_idx_t              [Width-1:0] issue_phys_i,
  output rob_idx_t               [Width-1:0] issue_tail_idx_o,

  // Ordered access to the shared PC array
  output logic [Depth-1:0]                     pc_we_o,
  output logic [Depth-1:0][len5_pkg::XLEN-1:0] pc_write_o,
  input  logic            [len5_pkg::XLEN-1:0] comm_pc_i,

  // CDB lookup before the input register
  input  rob_idx_t               [Channels-1:0] lookup_idx_i,
  output logic                   [Channels-1:0] lookup_valid_o,
  output logic                   [Channels-1:0] lookup_write_o,
  output phys_idx_t              [Channels-1:0] lookup_phys_o,

  // Registered completion
  input  logic                   [Channels-1:0] complete_i,
  input  rob_idx_t               [Channels-1:0] complete_idx_i,
  input  logic                   [Channels-1:0] except_raised_i,
  input  len5_pkg::except_code_t [Channels-1:0] except_code_i,
  input  expipe_pkg::flags_t     [Channels-1:0] flags_i,

  // Store buffer
  input  rob_idx_t sb_mem_idx_i,
  output logic     sb_mem_clear_o,

  // Ordered transfer to the commit pipeline
  output logic                      comm_valid_o,
  input  logic                      comm_ready_i,
  output expipe_pkg::commit_entry_t comm_data_o,
  output phys_idx_t                 comm_phys_o,
  output rob_idx_t                  comm_idx_o,

  // Architectural retirement
  input  logic     retire_i,
  output rob_idx_t head_idx_o
);
  import expipe_pkg::*;

  // Ordered slots name an architectural destination. Block slots instead
  // name the block whose exit map supplies the architectural destinations.
  localparam int unsigned DestBits = Len5Cfg.BB_COMMIT_EN && $bits(slot_t) > $bits(arch_idx_t) ?
                                    $bits(slot_t) : $bits(arch_idx_t);
  typedef logic [DestBits-1:0] destination_t;

  typedef struct packed {
    destination_t   destination;
    comm_type_t     comm_type;
    logic           res_ready;
    logic           rd_upd;
    commit_result_t result;
`ifndef SYNTHESIS
    // Reference PC for ownership and retirement checks in both modes.
    logic [len5_pkg::XLEN-1:0] instr_pc;
`endif
  } entry_t;

  rob_idx_t head_idx, tail_idx, commit_idx;
  logic     fifo_push, fifo_pop, completing;
  logic     all_submitted, transfer_valid;

  logic      data_valid[Depth];
  entry_t    data[Depth];
  phys_idx_t phys[Depth];

  commit_result_t [Channels-1:0] completion;
  logic [Depth-1:0]              done, fault;
  commit_result_t [Depth-1:0]    slot_result;

  logic       [Width-1:0] alloc_available;
  issue_count_t           alloc_count;
  logic                   unused_alloc_empty;
  logic unused_event;

  assign unused_event = ^{bb_i.publish, bb_i.head, bb_i.redirect, bb_i.restart, bb_i.reclaim, bb_i.released};

  logic      [Depth-1:0] issue_write_en;
  entry_t    [Depth-1:0] issue_write_data;
  phys_idx_t [Depth-1:0] issue_write_phys;
  entry_t    [Width-1:0] issue_entry;

  // -----------------
  // FIFO CONTROL UNIT
  // -----------------
  // The transfer cursor can run ahead of retirement by the commit pipeline
  // capacity. Submitted entries retain ownership until the actual effect.
  assign fifo_push = issue_accept_i[0] && !bb_i.active;
  assign fifo_pop  = comm_valid_o && comm_ready_i;

  // ROB allocation
  // --------------
  logic [Depth-1:0] occupied, invalidate, retag;
  rob_idx_t [Width-1:0] free_idx;
  logic [Width-1:0] free_valid;

  for (genvar i = 0; i < Depth; i++) begin : gen_valid
    assign occupied[i] = data_valid[i];
  end

  always_comb begin : pending_effects
    pending_o       = '0;
    pending_o.total = $countones(occupied);

    for (int r = 0; r < Depth; r++) begin
      if (occupied[r]) begin
        // The bare testbench also checks for stores draining during replay.
        pending_o.effects.fp     |= data[r].comm_type == COMM_TYPE_FP;
        pending_o.effects.stores |= data[r].comm_type == COMM_TYPE_STORE;

        if (Len5Cfg.LEN5_CSR_HPMCOUNTERS_EN) begin
          pending_o.effects.jumps    |= data[r].comm_type == COMM_TYPE_JUMP;
          pending_o.effects.branches |= data[r].comm_type == COMM_TYPE_BRANCH;
          pending_o.effects.loads    |= data[r].comm_type == COMM_TYPE_LOAD;
        end
      end
    end
  end

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_sparse
    slot_t owner[Depth];

    prio_enc_multi #(
      .N          (Depth),
      .NUM_RESULTS(Width),
      .INV        (1'b1)
    ) u_free (
      .lines_i(~occupied),
      .enc_o  (free_idx),
      .valid_o(free_valid)
    );

    // A concurrent CDB transfer sees the survivor on its accepting edge.
    for (genvar k = 0; k < Channels; k++) begin : gen_lookups
      slot_t lookup_owner;

      assign lookup_owner      = owner[lookup_idx_i[k]];
      assign lookup_block_o[k] = bb_i.combine && lookup_owner == bb_i.absorbed ? bb_i.survivor : lookup_owner;
    end

    for (genvar r = 0; r < Depth; r++) begin : gen_owner
      assign owner[r] = slot_t'(data[r].destination);
      assign retag[r] = bb_i.combine && owner[r] == bb_i.absorbed;

      // A fault cannot wake source operands. Keep its tag reserved until
      // the group replays or is squashed by an older branch.
      assign invalidate[r] = bb_i.active && data_valid[r] &&
          (bb_i.kill[owner[r]] || (done[r] && !fault[r]));
    end
  end else begin : gen_ordered
    logic unused_block;

    assign unused_block   = ^{issue_block_i, bb_i};
    assign free_idx       = '0;
    assign free_valid     = '0;
    assign lookup_block_o = '0;
    assign invalidate     = '0;
    assign retag          = '0;
  end

  // The ordered path wraps by overflow. Sparse grants use only registered
  // free slots, so the registered completion never aliases a new occupant.
  for (genvar i = 0; i < Width; i++) begin : gen_alloc
    rob_idx_t sequential;

    assign sequential          = tail_idx + rob_idx_t'(i);
    assign issue_tail_idx_o[i] = bb_i.active ? free_idx[i] : sequential;
    assign alloc_available[i]  = bb_i.active ? free_valid[i] : !data_valid[sequential];
    assign issue_ready_o[i]    = &alloc_available[i:0];

    assign issue_entry[i].destination = Len5Cfg.BB_COMMIT_EN && bb_i.active ?
                                        destination_t'(issue_block_i[i]) :
                                        destination_t'({issue_data_i[i].rd_fp, issue_data_i[i].rd_idx});
    assign issue_entry[i].comm_type   = issue_data_i[i].comm_type;
    assign issue_entry[i].res_ready   = issue_data_i[i].res_ready;
    assign issue_entry[i].rd_upd      = issue_data_i[i].rd_upd;
    assign issue_entry[i].result      = issue_data_i[i].result;
`ifndef SYNTHESIS
    assign issue_entry[i].instr_pc    = issue_data_i[i].instr_pc;
`endif
  end

  lzc #(
    .WIDTH(Len5Cfg.ISSUE_WIDTH + 1),
    .MODE (1'b0)
  ) u_alloc_count (
    .in_i   ({1'b1, ~issue_accept_i}),
    .cnt_o  (alloc_count),
    .empty_o(unused_alloc_empty)
  );

  // Block issue writes only the entry PC through the block table.
  assign pc_we_o = bb_i.active ? '0 : issue_write_en;

  always_comb begin : alloc_demux
    issue_write_en   = '0;
    issue_write_phys = '0;
    issue_write_data = '0;
    pc_write_o       = '0;

    for (int i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin
      if (issue_accept_i[i]) begin
        issue_write_en[issue_tail_idx_o[i]]   = 1'b1;
        issue_write_data[issue_tail_idx_o[i]] = issue_entry[i];
        issue_write_phys[issue_tail_idx_o[i]] = issue_phys_i[i];
        pc_write_o[issue_tail_idx_o[i]]       = issue_data_i[i].instr_pc;
      end
    end
  end

  // -----------------------
  // COMPLETION AND RECOVERY
  // -----------------------
  // The lookup and writeback sides of each channel refer to different
  // cycles. Only registered completions can advance a slot.
  for (genvar k = 0; k < Channels; k++) begin : gen_lookup
    logic recovery;

    assign lookup_valid_o[k] = data_valid[lookup_idx_i[k]] && !data[lookup_idx_i[k]].res_ready;
    assign lookup_write_o[k] = data[lookup_idx_i[k]].rd_upd;
    assign lookup_phys_o[k]  = phys[lookup_idx_i[k]];

    assign recovery                            = except_raised_i[k] || except_code_i[k] == len5_pkg::E_MISPREDICTION;
    assign completion[k].exception_or_redirect = recovery;
    assign completion[k].payload               = recovery ? except_code_i[k] : flags_i[k].raw;
  end

  // At most one channel owns a tag. Share the one-hot selection between
  // the result metadata write and ordered head bypass.
  for (genvar r = 0; r < Depth; r++) begin : gen_completions
    logic [Channels-1:0] hit;

    for (genvar k = 0; k < Channels; k++) begin : gen_hit
      assign hit[k] = complete_i[k] && complete_idx_i[k] == rob_idx_t'(r);
    end

    assign done[r]  = |hit;
    assign fault[r] = |(hit & except_raised_i);

    always_comb begin : result_mux
      slot_result[r] = '0;

      for (int k = 0; k < Channels; k++) begin
        slot_result[r] |= hit[k] ? completion[k] : '0;
      end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i) $onehot0(hit));
`endif
  end

  // Only a two-entry ROB with the spill cell can fit entirely downstream.
  // Remember a second transfer without retirement until the head advances.
  if (Depth == 2 && !Len5Cfg.COMMIT_SPILL_SKIP) begin : gen_wrap
    always_ff @(posedge clk_i or negedge rst_ni) begin : transfer_wrap
      if (!rst_ni) all_submitted <= 1'b0;
      else if (flush_i || retire_i) all_submitted <= 1'b0;
      else if (fifo_pop && commit_idx != head_idx) all_submitted <= 1'b1;
    end
  end else begin : gen_no_wrap
    assign all_submitted = 1'b0;
  end

  // Include the registered completion when the oldest waiting slot finishes.
  // A stalled transfer sees the same metadata in the array on the next cycle.
  assign transfer_valid = !bb_i.active && data_valid[commit_idx] && !all_submitted;
  assign completing     = done[commit_idx];
  assign comm_valid_o   = transfer_valid && (data[commit_idx].res_ready || completing);
  assign comm_idx_o     = commit_idx;
  assign comm_phys_o    = phys[commit_idx];
  assign head_idx_o     = head_idx;

  assign {comm_data_o.rd_fp, comm_data_o.rd_idx} = arch_idx_t'(data[commit_idx].destination);

  assign comm_data_o.instr_pc  = comm_pc_i;
  assign comm_data_o.comm_type = data[commit_idx].comm_type;
  assign comm_data_o.rd_upd    = data[commit_idx].rd_upd;
  assign comm_data_o.result    = completing ? slot_result[commit_idx] : data[commit_idx].result;

  // The commit stage also checks older entries already in the spill and CU.
  assign sb_mem_clear_o = transfer_valid && sb_mem_idx_i == commit_idx;

  // -----------
  // FIFO UPDATE
  // -----------
  for (genvar i = 0; i < Depth; i++) begin : gen_entry
    always_ff @(posedge clk_i or negedge rst_ni) begin : validity
      if (!rst_ni) data_valid[i] <= 1'b0;
      else if (flush_i || invalidate[i] || (retire_i && head_idx == rob_idx_t'(i))) data_valid[i] <= 1'b0;
      else if (issue_write_en[i]) data_valid[i] <= 1'b1;
    end

    always_ff @(posedge clk_i) begin : payload
      if (issue_write_en[i]) begin
        data[i] <= issue_write_data[i];
        phys[i] <= issue_write_phys[i];
      end else begin
        if (retag[i]) data[i].destination <= destination_t'(bb_i.survivor);

        if (done[i] && (!bb_i.active || fault[i])) begin
          data[i].res_ready <= 1'b1;
          data[i].result    <= slot_result[i];
        end
      end
    end
  end

  // ------------
  // ROB COUNTERS
  // ------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : head_index_register
    if (!rst_ni) head_idx <= '0;
    else if (flush_i) head_idx <= '0;
    else if (retire_i) head_idx <= head_idx + 1'b1;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : commit_cursor
    if (!rst_ni) commit_idx <= '0;
    else if (flush_i) commit_idx <= '0;
    else if (fifo_pop) commit_idx <= commit_idx + 1'b1;
  end

  modn_counter_special #(
    .N(Depth),
    .I($clog2(Width))
  ) u_tail_counter (
    .clk_i         (clk_i),
    .rst_ni        (rst_ni),
    .en_i          (fifo_push),
    .clr_i         (flush_i),
    .increase_val_i(alloc_count),
    .count_o       (tail_idx)
  );

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  always @(posedge clk_i) begin
    if (rst_ni && !flush_i) begin
      assert ((issue_accept_i & (issue_accept_i + 1'b1)) == '0);
      assert (!(|(issue_accept_i & ~issue_ready_o)));
      assert (!retire_i || (!bb_i.active && data_valid[head_idx]));
      assert (!bb_i.active || (!fifo_pop && !fifo_push && !comm_valid_o));
      assert (!bb_i.active || !(|pc_we_o));
      assert (!comm_valid_o || comm_data_o.instr_pc == data[commit_idx].instr_pc);
      assert ($countones(issue_write_en) == $countones(issue_accept_i));
      assert (!(|(issue_write_en & occupied)));
      for (int k = 0; k < Channels; k++) begin
        assert (!complete_i[k] || (data_valid[complete_idx_i[k]] && !data[complete_idx_i[k]].res_ready));
      end
      assert (!(fifo_push && retire_i) || head_idx != tail_idx);
    end
  end

  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      comm_valid_o && !comm_ready_i |=> comm_valid_o && $stable({comm_idx_o, comm_data_o, comm_phys_o}));
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      flush_i |=> !comm_valid_o && issue_ready_o[0]);

  for (genvar i = 0; i < Depth; i++) begin : gen_check_update
    wire valid = data_valid[i];
    wire entry_t entry = data[i];

    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        issue_write_en[i] |=> valid && entry == $past(issue_write_data[i]));
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        retire_i && head_idx == rob_idx_t'(i) |=> !valid);
  end
`endif
endmodule
