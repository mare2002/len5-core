// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

`include "len5_typedef.svh"

module branch_training_queue #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type block_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type bb_event_t = `LEN5_BB_EVENT_T(Len5Cfg),
  parameter int unsigned Depth = 16,
  parameter int unsigned IssueWidth = 1,
  parameter int unsigned AllocWidth = IssueWidth,
  parameter int unsigned FetchWidth = 8,
  parameter int unsigned PcKeyBits = len5_config_pkg::bp_pc_key_bits(
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG, FetchWidth
  ),
  parameter bit HasExtended = 1'b1,
  parameter bit HasDirection = 1'b0,
  parameter logic [1:0] TargetClients = 2'b11,
  parameter type ROB_T = logic [4:0],
  parameter type META_T,
  parameter int unsigned MetaBits = $bits(META_T),
  parameter type PTR_T = logic,
  localparam int unsigned IndexWidth = len5_config_pkg::btq_index_bits(Depth),
  localparam type idx_t = logic [IndexWidth-1:0],
  localparam type branch_writeback_t = `LEN5_BRANCH_WRITEBACK_T(ROB_T),
  localparam type addr_t = logic [len5_pkg::ALEN-1:0]
) (
  input logic clk_i,
  input logic rst_ni,

  input bb_event_t                bb_i,
  input block_t [IssueWidth-1:0] issue_block_i,

  // Allocation at issue
  input  logic                 [IssueWidth-1:0] issue_valid_i,
  input  ROB_T                 [IssueWidth-1:0] issue_rob_i,
  input  logic                 [IssueWidth-1:0][PcKeyBits-1:0] issue_key_i,
  input  fetch_pkg::cfi_kind_t [IssueWidth-1:0] issue_kind_i,
  input  META_T                [IssueWidth-1:0] issue_meta_i,
  input  PTR_T                 [IssueWidth-1:0] issue_history_ptr_i,

  // Branch writeback
  input branch_writeback_t branch_writeback_i,

  // Commit observation and recovery
  input logic observe_valid_i,
  input ROB_T observe_rob_i,
  input logic flush_i,

  // Head transaction to the predictor clients
  output logic                         [2:0] train_valid_o,
  input  logic                         [2:0] train_ready_i,
  input  logic                         [2:0] train_done_i,
  output fetch_pkg::compact_training_t       train_o,
  output META_T                              train_meta_o,
  output PTR_T                               train_history_ptr_o
);

  import fetch_pkg::*;

  // ---------------
  // QUEUE STRUCTURE
  // ---------------

  // Data types and payload layout
  // -----------------------------
  typedef logic [$clog2(Depth+1)-1:0] count_t;

  localparam int unsigned ByteBits = len5_pkg::ILEN_BIT_SUFF;
  localparam int unsigned DispBits = len5_config_pkg::BP_TARGET_OFFSET_BITS;

  typedef logic [PcKeyBits-1:0] pc_key_t;
  typedef enum logic [1:0] {
    BTQ_S_EMPTY,
    BTQ_S_PENDING,   // waiting for writeback
    BTQ_S_READY,     // writeback received, waiting for commit observation
    BTQ_S_CONFIRMED  // waiting to train at the queue head
  } btq_state_t;

  typedef enum logic [2:0] {
    BTQ_OP_NONE,
    BTQ_OP_INSERT,
    BTQ_OP_SAVE_BRANCH,
    BTQ_OP_SAVE_LOCAL_JUMP,
    BTQ_OP_SAVE_FAR_JUMP
  } btq_op_t;

  typedef struct packed {
    ROB_T rob;
    pc_key_t key;
    btq_class_t cfi_class;
  } owner_t;

  localparam int unsigned BranchBits = 2 + $bits(short_offset_t) + MetaBits + $bits(PTR_T);
  localparam int unsigned LocalBits = 1 + $bits(short_offset_t);
  localparam int unsigned JumpBits = HasExtended ? $bits(aligned_pc_t) : LocalBits;
  localparam int unsigned PayloadBits = BranchBits > JumpBits ? BranchBits : JumpBits;

  typedef struct packed {
    // taken[0] and jalr[0] carry data. Upper bits pad each member to the union width.
    logic [PayloadBits-BranchBits:0] taken;
    logic [MetaBits-1:0] meta;
    PTR_T history_ptr;
    logic misaligned;  // bit 1 of the potential target, even on fall-through
    short_offset_t offset;
  } conditional_t;
  typedef struct packed {
    logic [PayloadBits-LocalBits:0] jalr;
    short_offset_t offset;
  } local_jump_t;
  typedef union packed {
    conditional_t conditional;
    local_jump_t local_jump;
    logic [PayloadBits-1:0] absolute_target;
  } payload_t;

  localparam int unsigned IssueSlots = IssueWidth < AllocWidth ? IssueWidth : AllocWidth;
  localparam int unsigned PushWidth = IssueSlots < Depth ? IssueSlots : Depth;

  typedef logic [len5_config_pkg::btq_index_bits(IssueWidth)-1:0] lane_t;

  // Queue entries
  // -------------
  btq_state_t curr_state[Depth], next_state[Depth];
  btq_op_t    btq_op[Depth];
  owner_t     owner_q  [Depth];
  payload_t   payload_q[Depth];
  logic [Depth-1:0] valid, confirmed, flush_boundary;
  logic [Depth-1:0] resolve_match, observe_match, killed, publishing;
  logic [Depth-1:0] retained;
  idx_t head_q, tail_q, flush_tail;
  logic no_boundary;
  count_t added_count;

  // Allocation credit includes a completing head.
  logic [IssueWidth-1:0] allocated;
  idx_t [IssueWidth-1:0] allocation_idx;
  logic [Depth-1:0] insert;
  lane_t insert_lane[Depth];
  logic [PushWidth-1:0] slot_available;

  logic unused_event;

  assign unused_event = ^{bb_i.active, bb_i.restart, bb_i.reclaim, bb_i.released};

  // Training head
  // -------------
  logic targets_sent_q, direction_wait;
  logic eligible, pop, conditional, local_jump;
  pc_key_t       head_key;
  btq_class_t    head_class;
  payload_t      head_payload;
  cfi_kind_t     train_kind;

  addr_t         target_delta;
  short_offset_t short_offset;
  logic target_aligned, target_local;

  // ------------------
  // TRAINING INTERFACE
  // ------------------

  // Branch writeback
  // ----------------
  // Classify jumps with the full writeback PC. The issue key omits upper address bits.
  assign target_delta = branch_writeback_i.target - branch_writeback_i.pc;
  assign target_aligned = !(|branch_writeback_i.target[ByteBits-1:0]);
  assign short_offset = target_delta[DispBits-1:ByteBits];
  assign target_local = target_aligned && target_delta[len5_pkg::ALEN-1:DispBits] ==
      {(len5_pkg::ALEN-DispBits){target_delta[DispBits-1]}};

  // Training requests
  // -----------------
  // Only the confirmed head drives the predictor clients.
  assign eligible = curr_state[head_q] == BTQ_S_CONFIRMED;
  assign head_key = owner_q[head_q].key;
  assign head_class = owner_q[head_q].cfi_class;
  assign head_payload = payload_q[head_q];
  assign conditional = head_class == BTQ_BRANCH;
  assign local_jump = head_class == BTQ_LOCAL_JUMP;
  assign train_meta_o = META_T'(head_payload.conditional.meta) << ($bits(META_T) - MetaBits);

  // L0 and L1 accept on the first cycle. Only direction training can hold the head.
  assign train_valid_o[1:0] = eligible && !targets_sent_q ? TargetClients : '0;
  assign train_valid_o[2]   = eligible && HasDirection && conditional && train_meta_o.dir_valid;
  assign direction_wait     = train_valid_o[2] && !train_ready_i[2];
  assign pop                = eligible && !direction_wait;

  always_comb begin : decode_class
    case (head_class)
      BTQ_BRANCH:     train_kind = CF_BRANCH;
      BTQ_LOCAL_JUMP: train_kind = head_payload.local_jump.jalr[0] ? CF_JALR : CF_JAL;
      BTQ_FAR_JALR:   train_kind = CF_JALR;
      default:        train_kind = CF_JAL;
    endcase
  end

  // Restore the low PC bits used to index and tag the predictor tables.
  assign train_o.valid     = train_valid_o[0];
  assign train_o.pc        = addr_t'(head_key) << ByteBits;
  assign train_o.kind      = train_kind;
  assign train_o.taken     = !conditional || head_payload.conditional.taken[0];
  assign train_o.aligned   = !conditional || !head_payload.conditional.misaligned;
  assign train_o.short_fit = conditional || local_jump;

  // Conditional branches and local jumps share the low offset bits.
  assign train_o.offset          = head_payload.local_jump.offset;
  assign train_o.absolute_target = HasExtended ? aligned_pc_t'(head_payload.absolute_target) : '0;
  assign train_history_ptr_o     = head_payload.conditional.history_ptr;

  // -------------
  // QUEUE CONTROL
  // -------------

  // Queue allocation
  // ----------------
  // Branch channels arrive in age order from execution-stage routing.
  for (genvar i = 0; i < IssueWidth; i++) begin : gen_allocation
    assign allocation_idx[i] = Depth == 1 ? '0 : tail_q + idx_t'(i);

    if (i < PushWidth) begin : gen_active
      assign slot_available[i] = !valid[allocation_idx[i]] || (pop && head_q == allocation_idx[i]);
      assign allocated[i] = issue_valid_i[i] && !flush_i && slot_available[i];
    end else begin : gen_unused
      assign allocated[i] = 1'b0;
    end
  end

  if (PushWidth == 1) begin : gen_single_push
    assign added_count = count_t'(allocated[0]);
  end else begin : gen_multi_push
    logic [$clog2(PushWidth+1)-1:0] push_count;
    logic unused_empty;

    lzc #(
      .WIDTH(PushWidth + 1),
      .MODE (1'b0)
    ) u_push_count (
      .in_i   ({1'b1, ~allocated[PushWidth-1:0]}),
      .cnt_o  (push_count),
      .empty_o(unused_empty)
    );

    assign added_count = count_t'(push_count);
  end

  always_comb begin : p_insert
    insert      = '0;
    insert_lane = '{default: '0};

    for (int k = 0; k < PushWidth; k++) begin
      if (allocated[k]) begin
        insert[allocation_idx[k]]      = 1'b1;
        insert_lane[allocation_idx[k]] = lane_t'(k);
      end
    end
  end

  // Entry ownership and confirmation
  // --------------------------------
  for (genvar i = 0; i < Depth; i++) begin : gen_entry
    localparam int unsigned Prev = (i + Depth - 1) % Depth;

    assign valid[i] = curr_state[i] != BTQ_S_EMPTY;
    // Include a same-edge confirmation and the old head even if it pops.
    assign confirmed[i] = curr_state[i] == BTQ_S_CONFIRMED || observe_match[i];
    assign retained[i] = confirmed[i] || (bb_i.redirect && valid[i] && !killed[i]);
    assign flush_boundary[i] = retained[Prev] && !retained[i];

    if (Len5Cfg.BB_COMMIT_EN) begin : gen_block
      block_t block_q;

      // Once resolved, the block association outlives the recycled ROB tag.
      always_ff @(posedge clk_i) begin : association
        if (insert[i]) block_q <= issue_block_i[insert_lane[i]];
        else if (bb_i.combine && block_q == bb_i.absorbed) block_q <= bb_i.survivor;
      end

      assign killed[i]     = bb_i.kill[block_q];
      assign publishing[i] = bb_i.publish && bb_i.head == block_q;
    end else begin : gen_ordered
      logic unused_issue;

      assign unused_issue  = ^{issue_block_i, bb_i};
      assign killed[i]     = 1'b0;
      assign publishing[i] = 1'b0;
    end

    // Each slot matches its ROB index only while waiting for the corresponding event.
    assign resolve_match[i] = curr_state[i] == BTQ_S_PENDING && branch_writeback_i.valid &&
        branch_writeback_i.rob_idx == owner_q[i].rob && (owner_q[i].cfi_class == BTQ_BRANCH || target_aligned);
    assign observe_match[i] = curr_state[i] == BTQ_S_READY &&
        (publishing[i] || (observe_valid_i && observe_rob_i == owner_q[i].rob));

`ifndef SYNTHESIS
    localparam idx_t NextIdx = Depth == 1 ? '0 : idx_t'(i + 1);

    logic [IssueWidth-1:0] slot_alloc;

    for (genvar j = 0; j < IssueWidth; j++) begin : gen_slot_check
      assign slot_alloc[j] = allocated[j] && allocation_idx[j] == idx_t'(i);
    end

    assert property (@(posedge clk_i) disable iff (!rst_ni) $onehot0(slot_alloc));
    assert property (@(posedge clk_i) disable iff (!rst_ni)
        insert[i] |-> curr_state[i] == BTQ_S_EMPTY || (pop && head_q == idx_t'(i)));
    assert property (@(posedge clk_i) disable iff (!rst_ni)
        !flush_i && resolve_match[i] |-> owner_q[i].key == branch_writeback_i.pc[ByteBits+:PcKeyBits]);
    assert property (@(posedge clk_i) disable iff (!rst_ni)
        flush_i && valid[i] && !confirmed[i] && NextIdx != tail_q |-> valid[NextIdx] && !confirmed[NextIdx]);
`endif
  end

  // State progression
  // -----------------
  always_comb begin : p_state_prog
    foreach (curr_state[i]) begin
      next_state[i] = curr_state[i];
      btq_op[i]     = BTQ_OP_NONE;

      case (curr_state[i])
        BTQ_S_EMPTY, BTQ_S_CONFIRMED: begin
          // A completing head can be allocated again on the same edge.
          if (insert[i]) begin
            next_state[i] = BTQ_S_PENDING;
            btq_op[i]     = BTQ_OP_INSERT;
          end else if (pop && head_q == idx_t'(i)) next_state[i] = BTQ_S_EMPTY;
        end
        BTQ_S_PENDING: begin
          if (flush_i || killed[i]) begin
            next_state[i] = BTQ_S_EMPTY;
          end else if (resolve_match[i]) begin
            next_state[i] = BTQ_S_READY;

            if (owner_q[i].cfi_class == BTQ_BRANCH) btq_op[i] = BTQ_OP_SAVE_BRANCH;
            else if (target_local) btq_op[i] = BTQ_OP_SAVE_LOCAL_JUMP;
            else if (HasExtended) btq_op[i] = BTQ_OP_SAVE_FAR_JUMP;
          end
        end
        BTQ_S_READY: begin
          // A restarting branch retires on the edge that discards its suffix.
          if (observe_match[i]) begin
            next_state[i] = BTQ_S_CONFIRMED;
          end else if (flush_i || killed[i]) begin
            next_state[i] = BTQ_S_EMPTY;
          end
        end
        default: ;
      endcase
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : p_state_update
    if (!rst_ni) foreach (curr_state[i]) curr_state[i] <= BTQ_S_EMPTY;
    else curr_state <= next_state;
  end

  // ------------
  // QUEUE UPDATE
  // ------------

  // Entry update
  // ------------
  // Issue saves the predictor snapshot. Branch writeback fills the outcome and
  // displacement in the same entry, leaving the snapshot intact.
  always_ff @(posedge clk_i) begin : p_btq_update
    foreach (btq_op[i]) begin
      case (btq_op[i])
        BTQ_OP_INSERT: begin
          owner_q[i].rob <= issue_rob_i[insert_lane[i]];
          owner_q[i].key <= issue_key_i[insert_lane[i]];

          case (issue_kind_i[insert_lane[i]])
            CF_BRANCH: begin
              owner_q[i].cfi_class <= BTQ_BRANCH;
              payload_q[i].conditional.meta <= issue_meta_i[insert_lane[i]][$bits(META_T)-1-:MetaBits];
              payload_q[i].conditional.history_ptr <= issue_history_ptr_i[insert_lane[i]];
            end
            CF_JAL:  owner_q[i].cfi_class <= BTQ_FAR_JAL;
            default: owner_q[i].cfi_class <= BTQ_FAR_JALR;
          endcase
        end
        BTQ_OP_SAVE_BRANCH: begin
          payload_q[i].conditional.taken      <= {{(PayloadBits - BranchBits) {1'b0}}, branch_writeback_i.taken};
          payload_q[i].conditional.misaligned <= branch_writeback_i.target[1];
          payload_q[i].conditional.offset     <= short_offset;
        end
        BTQ_OP_SAVE_LOCAL_JUMP: begin
          owner_q[i].cfi_class <= BTQ_LOCAL_JUMP;
          payload_q[i].local_jump <= '{
              jalr: {{(PayloadBits - LocalBits) {1'b0}}, owner_q[i].cfi_class == BTQ_FAR_JALR},
              offset: short_offset
          };
        end
        BTQ_OP_SAVE_FAR_JUMP: begin
          payload_q[i].absolute_target <= PayloadBits'(branch_writeback_i.target[len5_pkg::ALEN-1:ByteBits]);
        end
        default: ;
      endcase
    end
  end

  // Queue pointers and flush
  // ------------------------
  // A flush leaves a confirmed prefix. With no boundary the queue was either
  // fully confirmed or has no survivors, and the new tail is the old head.
  lzc #(
    .WIDTH(Depth),
    .MODE (1'b0)
  ) u_flush_tail (
    .in_i   (flush_boundary),
    .cnt_o  (flush_tail),
    .empty_o(no_boundary)
  );

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      head_q <= '0;
      tail_q <= '0;
    end else begin
      if (pop) head_q <= Depth == 1 ? '0 : head_q + 1'b1;

      if (flush_i) tail_q <= no_boundary ? head_q : flush_tail;
      else if (bb_i.redirect && |(valid & ~retained)) tail_q <= no_boundary ? head_q : flush_tail;
      else tail_q <= Depth == 1 ? '0 : tail_q + idx_t'(added_count);
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) targets_sent_q <= 1'b0;
    else targets_sent_q <= direction_wait;
  end

  // -------------------------
  // ASSERTIONS AND STATISTICS
  // -------------------------
`ifndef SYNTHESIS
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      (train_ready_i[1:0] & TargetClients) == TargetClients);
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      train_done_i == (train_valid_o & train_ready_i));

  // Free slots form a prefix from the tail, including the slot released by pop.
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      (slot_available & (slot_available + 1'b1)) == '0);
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      (issue_valid_i & (issue_valid_i + 1'b1)) == '0);
  assert property (@(posedge clk_i) disable iff (!rst_ni) flush_i |-> $onehot0(flush_boundary));

  // Occupancy probe used by queue tests and statistics.
  count_t count_q, discarded;

  assign count_q = count_t'($countones(valid));
  assign discarded = flush_i || bb_i.redirect ? count_t'($countones(valid & ~retained)) : '0;

  localparam int unsigned BundleShift = ByteBits + $clog2(FetchWidth);

  bit bp_stats;
  longint unsigned cycles, allocated_count, drop_count, invalidated_count, trained_count;
  longint unsigned occupied_cycles, full_cycles, total_residence, max_residence;
  longint unsigned issued_at[Depth];
  longint unsigned service_at, service_cycles, max_service, ready_head_cycles;
  logic [len5_pkg::ALEN-1:BundleShift] prior_bundle_q;
  longint unsigned consecutive_same_bundle;
  logic prior_conditional;
  longint unsigned l0_accepts, l1_accepts, dir_accepts, dir_wait_cycles;
  count_t peak_occupancy;

  initial bp_stats = $test$plusargs("bp_stats");

  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      cycles                  <= '0;
      allocated_count         <= '0;
      drop_count              <= '0;
      invalidated_count       <= '0;
      trained_count           <= '0;
      occupied_cycles         <= '0;
      full_cycles             <= '0;
      total_residence         <= '0;
      max_residence           <= '0;
      peak_occupancy          <= '0;
      service_at              <= '0;
      service_cycles          <= '0;
      max_service             <= '0;
      ready_head_cycles       <= '0;
      prior_bundle_q          <= '0;
      prior_conditional       <= 1'b0;
      consecutive_same_bundle <= '0;
      l0_accepts              <= '0;
      l1_accepts              <= '0;
      dir_accepts             <= '0;
      dir_wait_cycles         <= '0;
    end else if (bp_stats) begin
      cycles            <= cycles + 1;
      allocated_count   <= allocated_count + 64'(added_count);
      drop_count        <= drop_count + 64'($countones(issue_valid_i & ~allocated));
      invalidated_count <= invalidated_count + 64'(discarded);
      trained_count     <= trained_count + 64'(pop);
      occupied_cycles   <= occupied_cycles + 64'(count_q);
      full_cycles       <= full_cycles + 64'(count_q == count_t'(Depth));

      if (count_q > peak_occupancy) peak_occupancy <= count_q;

      ready_head_cycles <= ready_head_cycles + 64'(eligible);

      if (|train_valid_o[1:0]) service_at <= cycles;

      prior_conditional <= pop && conditional;

      if (pop) begin
        if (prior_conditional && conditional &&
            prior_bundle_q == train_o.pc[len5_pkg::ALEN-1:BundleShift])
          consecutive_same_bundle <= consecutive_same_bundle + 1;

        prior_bundle_q <= train_o.pc[len5_pkg::ALEN-1:BundleShift];
        service_cycles <= service_cycles + (targets_sent_q ? cycles - service_at + 1 : 1);

        if (max_service == 0 || (targets_sent_q && cycles - service_at + 1 > max_service))
          max_service <= targets_sent_q ? cycles - service_at + 1 : 1;

        total_residence <= total_residence + cycles - issued_at[head_q];

        if (cycles - issued_at[head_q] > max_residence) max_residence <= cycles - issued_at[head_q];
      end

      l0_accepts      <= l0_accepts + 64'(train_valid_o[0]);
      l1_accepts      <= l1_accepts + 64'(train_valid_o[1]);
      dir_accepts     <= dir_accepts + 64'(train_valid_o[2] && train_ready_i[2]);
      dir_wait_cycles <= dir_wait_cycles + 64'(direction_wait);
    end
  end

  always @(posedge clk_i) begin
    // Allocation owns a distinct slot for each accepted lane.
    for (int lane = 0; lane < IssueWidth; lane++) begin
      if (bp_stats && allocated[lane]) issued_at[allocation_idx[lane]] <= cycles;
    end
  end

  assert property (@(posedge clk_i) disable iff (!rst_ni)
      (|train_valid_o) |-> eligible && (pop || next_state[head_q] == BTQ_S_CONFIRMED));
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      1'b1 |=> int'(count_q) == $past(int'(count_q) + int'(added_count) - int'(discarded) - int'(pop)));
  assert property (@(posedge clk_i) disable iff (!rst_ni)
      flush_i |=> tail_q == (Depth == 1 ? '0 : idx_t'($past(tail_q) - idx_t'($past(discarded)))));
  assert property (@(posedge clk_i) disable iff (!rst_ni) !flush_i |-> $onehot0(resolve_match));
  assert property (@(posedge clk_i) disable iff (!rst_ni) !bb_i.publish |-> $onehot0(observe_match));

  final
    if (bp_stats) begin
      $display("BP_BTQ cycles=%0d allocated=%0d dropped=%0d invalidated=%0d trained=%0d live=%0d",
               cycles, allocated_count, drop_count, invalidated_count, trained_count, count_q);
      $display(
          "BP_BTQ occupied_slot_cycles=%0d full_cycles=%0d peak=%0d residence_cycles=%0d longest_residence=%0d",
          occupied_cycles, full_cycles, peak_occupancy, total_residence, max_residence);
      $display(
          "BP_BTQ accepted_l0=%0d accepted_l1=%0d accepted_direction=%0d direction_write_wait=%0d",
          l0_accepts, l1_accepts, dir_accepts, dir_wait_cycles);
      $display(
          "BP_BTQ ready_head_cycles=%0d service_cycles=%0d longest_service=%0d adjacent_same_bundle=%0d",
          ready_head_cycles, service_cycles, max_service, consecutive_same_bundle);
    end
`endif

endmodule
