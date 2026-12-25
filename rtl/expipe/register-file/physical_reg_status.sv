`include "len5_typedef.svh"
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0. See http://solderpad.org/licenses/SHL-2.0.

module physical_reg_status #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam int unsigned Channels = Len5Cfg.NUM_CDB,
  localparam int unsigned Depth = Len5Cfg.PHYS_REGS,
  localparam type slot_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type bb_event_t = `LEN5_BB_EVENT_T(Len5Cfg),
  localparam type phys_idx_t = logic [$clog2(Depth)-1:0],
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg)
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // Issue requests and accepted destinations
  input  logic      [Width-1:0] issue_write_i,
  input  logic      [Width-1:0] issue_accept_i,
  input  rob_idx_t  [Width-1:0] issue_rob_idx_i,
  output logic      [Width-1:0] issue_ready_o,
  output logic      [Width-1:0] alloc_valid_o,
  output phys_idx_t [Width-1:0] alloc_phys_o,

  // Repeated writes and block publication
  input bb_event_t             bb_i,
  input slot_t     [Width-1:0] issue_block_i,
  input logic      [Width-1:0] reuse_i,
  input phys_idx_t [Width-1:0] assigned_phys_i,
  input logic      [Depth-1:0] confirm_i,
  input logic      [Depth-1:0] release_i,

  // Operand lookup
  input  phys_idx_t [Width-1:0][2:0] src_phys_i,
  output logic      [Width-1:0][2:0] src_pending_o,
  output rob_idx_t  [Width-1:0][2:0] src_rob_idx_o,

  // Registered writeback
  input  logic      [Channels-1:0] wb_valid_i,
  input  phys_idx_t [Channels-1:0] wb_phys_i,
  input  rob_idx_t  [Channels-1:0] wb_rob_idx_i,
  output logic      [Channels-1:0] wb_enable_o,

  // New and displaced architectural mappings
  input logic      retire_valid_i,
  input phys_idx_t retire_phys_i,
  input logic      release_valid_i,
  input phys_idx_t release_phys_i
);

  localparam int unsigned RankLen = Width > 1 ? $clog2(Width) : 1;
  localparam int unsigned TagBits = Len5Cfg.ROB_IDX_LEN < 2 ? 2 : Len5Cfg.ROB_IDX_LEN;

  typedef enum logic [1:0] {
    FREE      = 2'b00,
    READY     = 2'b01,
    PENDING   = 2'b10,
    CONFIRMED = 2'b11
  } reg_state_t;

  // A pending name uses the whole payload for its producer. Otherwise
  // the low two bits distinguish FREE, READY and CONFIRMED.
  typedef struct packed {
    logic               pending;
    logic [TagBits-1:0] payload;
  } status_t;

  logic      [Depth-1:0] used, pending, free_mask, insert, writable;
  logic      [Width-1:0] fresh;
  logic unused_event;

  assign unused_event = ^{bb_i.redirect, bb_i.restart, bb_i.kill};

  slot_t     [Depth-1:0] insert_block;
  phys_idx_t [Width-1:0] destination;
  rob_idx_t  [Depth-1:0] producer, insert_tag;
  phys_idx_t [Width-1:0] free_idx;
  logic      [Width-1:0] available, lane_ready;

  // ----------
  // ALLOCATION
  // ----------

  // Only entries already FREE at the start of the cycle may be selected.
  assign free_mask   = ~used;
  assign fresh       = issue_write_i & ~reuse_i;
  assign destination = bb_i.active ? assigned_phys_i : alloc_phys_o;

  if (Width == 1) begin : gen_single
    prio_enc #(
      .N  (Depth),
      .INV(1'b1)
    ) u_free (
      .lines_i(free_mask),
      .enc_o  (free_idx[0]),
      .valid_o(available[0])
    );
  end else begin : gen_parallel
    localparam int unsigned Pairs = Width / 2;

    phys_idx_t [Pairs-1:0] low_idx, high_idx;
    logic      [Pairs-1:0] pair_valid, unused_high_valid;

    // Both encoders remove one name per rank, so they agree on validity.
    prio_enc_multi #(
      .N          (Depth),
      .NUM_RESULTS(Pairs),
      .INV        (1'b1)
    ) u_low (
      .lines_i(free_mask),
      .enc_o  (low_idx),
      .valid_o(pair_valid)
    );

    prio_enc_multi #(
      .N          (Depth),
      .NUM_RESULTS(Pairs),
      .INV        (1'b0)
    ) u_high (
      .lines_i(free_mask),
      .enc_o  (high_idx),
      .valid_o(unused_high_valid)
    );

    // Meeting indices grant only the low side. Crossing exhausts the prefix.
    for (genvar i = 0; i < Pairs; i++) begin : gen_pair
      logic low_valid;

      assign low_valid        = pair_valid[i] && low_idx[i] <= high_idx[i];
      assign free_idx[2*i]    = low_idx[i];
      assign free_idx[2*i+1]  = high_idx[i];
      assign available[2*i]   = low_valid;
      assign available[2*i+1] = low_valid && low_idx[i] != high_idx[i];
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk_i) disable iff (!rst_ni) pair_valid == unused_high_valid);
`endif
  end

  // A stalled lane also blocks all younger lanes, so the number of older
  // requests selects the right free name independently of the final grant.
  for (genvar i = 0; i < Width; i++) begin : gen_lane
    logic [RankLen-1:0] rank;

    if (i == 0) begin : gen_head
      assign rank = '0;
    end else begin : gen_younger
      assign rank = RankLen'($countones(fresh[i-1:0]));
    end

    assign alloc_phys_o[i]  = free_idx[rank];
    assign lane_ready[i]    = !fresh[i] || available[rank];
    assign issue_ready_o[i] = &lane_ready[i:0];
    assign alloc_valid_o[i] = issue_accept_i[i] && issue_write_i[i] && !flush_i;
  end

  always_comb begin : insert_demux
    insert     = '0;
    insert_tag = '0;
    insert_block = '0;

    for (int i = 0; i < Width; i++) begin
      if (alloc_valid_o[i]) begin
        insert[destination[i]]     = 1'b1;
        insert_tag[destination[i]] = issue_rob_idx_i[i];
        insert_block[destination[i]] = issue_block_i[i];
      end
    end
  end

  // ------------------------
  // PHYSICAL REGISTER STATUS
  // ------------------------

  // Channel rank cannot break a WAW tie. Only the current producer may
  // write, even when several results target the same physical name.
  for (genvar c = 0; c < Channels; c++) begin : gen_write_ports
    assign wb_enable_o[c] = wb_valid_i[c] && !flush_i && writable[wb_phys_i[c]] &&
                            producer[wb_phys_i[c]] == wb_rob_idx_i[c];
  end

  for (genvar p = 0; p < Depth; p++) begin : gen_status
    status_t    status_q;
    reg_state_t curr_state, next_state;
    logic       confirm, displace, abandon;
    logic [Channels-1:0] writeback;

    if (Len5Cfg.BB_COMMIT_EN) begin : gen_owner
      slot_t owner_q;

      always_ff @(posedge clk_i) begin : association
        if (insert[p]) owner_q <= insert_block[p];
        else if (bb_i.combine && owner_q == bb_i.absorbed) owner_q <= bb_i.survivor;
      end

      // Merged groups can retain overwritten names until all their producers
      // have returned. Only the exit mapping transfers to confirmed state.
      assign abandon = (bb_i.reclaim && owner_q == bb_i.released) ||
                       (bb_i.publish && owner_q == bb_i.head && !confirm_i[p]);
    end else begin : gen_ordered
      logic unused_owner;

      assign unused_owner = ^{bb_i, insert_block[p]};
      assign abandon = 1'b0;
    end

    assign curr_state  = status_q.pending ? PENDING : reg_state_t'(status_q.payload[1:0]);
    assign used[p]     = status_q.pending || status_q.payload[0];
    assign pending[p]  = status_q.pending;
    assign producer[p] = rob_idx_t'(status_q.payload);

    // A new same-block producer takes ownership on this edge. Older
    // consumers still see the registered bypass independently of the PRF.
    assign writable[p] = pending[p] && !(Len5Cfg.BB_COMMIT_EN && insert[p]) && !abandon;
    assign confirm     = confirm_i[p] || (retire_valid_i && retire_phys_i == phys_idx_t'(p));
    assign displace    = release_i[p] || (release_valid_i && release_phys_i == phys_idx_t'(p));

    for (genvar c = 0; c < Channels; c++) begin : gen_writeback
      assign writeback[c] = wb_enable_o[c] && wb_phys_i[c] == phys_idx_t'(p);
    end

    always_comb begin : state_progression
      next_state = curr_state;

      unique case (curr_state)
        FREE: if (insert[p]) next_state = PENDING;
        PENDING: begin
          // A serialized CSR writes its result on the retirement edge.
          if (flush_i || abandon) next_state = FREE;
          else if (insert[p]) next_state = PENDING;
          else if (|writeback) next_state = confirm ? CONFIRMED : READY;
        end
        READY: begin
          // A redirecting jump retires its link as younger names are freed.
          if (confirm) next_state = CONFIRMED;
          else if (flush_i || abandon) next_state = FREE;
          else if (insert[p]) next_state = PENDING;
        end
        CONFIRMED: if (displace) next_state = FREE;
        default: next_state = FREE;
      endcase
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : state_update
      if (!rst_ni) status_q <= '0;
      else if (next_state != PENDING) status_q <= '{pending: 1'b0, payload: TagBits'(next_state)};
      else if (insert[p]) status_q <= '{pending: 1'b1, payload: TagBits'(insert_tag[p])};
    end
  end

  // --------------
  // OPERAND LOOKUP
  // --------------

  for (genvar i = 0; i < Width; i++) begin : gen_sources
    for (genvar j = 0; j < 3; j++) begin : gen_operand
      assign src_pending_o[i][j] = pending[src_phys_i[i][j]];
      assign src_rob_idx_o[i][j] = producer[src_phys_i[i][j]];
    end
  end

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  logic [Depth-1:0] confirmed, written;

  for (genvar p = 0; p < Depth; p++) begin : gen_check_state
    assign confirmed[p] = gen_status[p].curr_state == CONFIRMED;
    assign written[p]   = |gen_status[p].writeback;
  end

  always @(posedge clk_i) begin : check_ownership
    if (rst_ni) begin
      assert ($countones(confirmed) <= len5_pkg::XREG_NUM + len5_pkg::FREG_NUM - 1);
      assert ($countones(insert & ~used) == $countones(alloc_valid_o & ~reuse_i));
      assert (!(|(insert & confirmed)));
      assert (!(|(confirm_i & (pending | ~used | confirmed))));
      assert (!(|(release_i & ~confirmed)));
      for (int i = 0; i < Width; i++) begin
        if (alloc_valid_o[i] && !reuse_i[i]) assert (!used[destination[i]]);
      end
      assert (!(|(issue_accept_i & ~issue_ready_o)));

      if (release_valid_i) assert (retire_valid_i && confirmed[release_phys_i]);

      if (retire_valid_i) begin
        assert (used[retire_phys_i] && !confirmed[retire_phys_i]);
        assert (!pending[retire_phys_i] || written[retire_phys_i]);
      end

      if (flush_i) assert (!(|wb_enable_o) && !(|insert));
      assert ($countones(written) == $countones(wb_enable_o));
      assert (!(|(insert & written)));

      for (int c = 0; c < Channels; c++) begin
        if (wb_enable_o[c]) assert (pending[wb_phys_i[c]] && producer[wb_phys_i[c]] == wb_rob_idx_i[c]);
      end
    end
  end
`endif

endmodule
