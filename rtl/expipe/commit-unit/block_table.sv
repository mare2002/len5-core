// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

// The age queue contains slot numbers only. The maps live in rename_map
// and prepared stores retain their association in the store buffer.
module block_table #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned BranchChannel = len5_config_pkg::cdb_channel(Len5Cfg, expipe_pkg::CDB_BRANCH_UNIT, 0),
  localparam int unsigned Channels = Len5Cfg.NUM_CDB,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam int unsigned Depth = Len5Cfg.BB_DEPTH,
  localparam type slot_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type count_t = `LEN5_BB_COUNT_T(Len5Cfg),
  localparam type bb_event_t = `LEN5_BB_EVENT_T(Len5Cfg),
  localparam type ras_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg),
  localparam type cfi_t = `LEN5_CFI_ID_T(Len5Cfg),
  localparam type ptr_t = `LEN5_BP_PTR_T(Len5Cfg)
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,
  input logic active_i,
  input logic drain_i,

  input  logic                   [Width-1:0] accept_i,
  input  expipe_pkg::comm_type_t [Width-1:0] class_i,
  input  logic [Width-1:0][len5_pkg::XLEN-1:0] pc_i,
  input  ras_t                   [Width-1:0] ras_i,
  input  cfi_t                   [Width-1:0] cfi_i,
  output logic                   [Width-1:0] ready_o,
  output slot_t                  [Width-1:0] slot_o,
  output logic                   [Width-1:0] first_o,

  input  logic                [Channels-1:0] complete_i,
  input  slot_t               [Channels-1:0] complete_slot_i,
  input  logic                [Channels-1:0] fault_i,
  input  logic                               resolved_i,
  input  logic                               redirect_i,
  input  expipe_pkg::flags_t  [Channels-1:0] flags_i,

  // Replay and block mode share the PC and RAS payload arrays.
  input  logic [len5_pkg::XLEN-1:0] pc_read_i[Depth],
  output logic [len5_pkg::XLEN-1:0] pc_write_o[Depth],
  output logic [Depth-1:0]          pc_we_o,
  input  ras_t                      ras_read_i[Depth],
  output ras_t                      ras_write_o[Depth],
  output logic [Depth-1:0]          ras_we_o,

  input  cfi_t     confirmed_cfi_i,
  output cfi_t     publish_cfi_o,
  output ptr_t     publish_ptr_o,
  input  ptr_t     confirmed_ptr_i,
  input  ras_t     confirmed_ras_i,
  output ptr_t     branch_ptr_o,
  output cfi_t     branch_id_o,
  output ras_t     branch_ras_o,
  output ras_t     publish_ras_o,
  output logic     conditional_o,

  output bb_event_t          event_o,
  output logic               empty_o,
  output logic               replay_o,
  output logic [len5_pkg::XLEN-1:0] replay_pc_o,
  output count_t             total_o,
  output count_t             originals_o,
  output expipe_pkg::retirement_pending_t pending_o,
  output count_t [3:0]       classes_o,
  output expipe_pkg::flags_t flags_o
);
  import expipe_pkg::*;

  localparam bit Merge    = Len5Cfg.BB_MERGE_MODE != len5_config_pkg::BB_MERGE_OFF;
  localparam bit Backward = Len5Cfg.BB_MERGE_MODE == len5_config_pkg::BB_MERGE_BACKWARD;
  localparam bit Forward  = Len5Cfg.BB_MERGE_MODE == len5_config_pkg::BB_MERGE_FORWARD;

  localparam int unsigned MaxStores = Len5Cfg.BB_MAX_STORES < Len5Cfg.STBUFF_DEPTH ?
                                      Len5Cfg.BB_MAX_STORES : Len5Cfg.STBUFF_DEPTH;
  localparam bit CheckStores = Merge && Depth * MaxStores > Len5Cfg.STBUFF_DEPTH;
  localparam bit Hpm = Len5Cfg.LEN5_CSR_HPMCOUNTERS_EN;

  typedef logic [$clog2(Depth+1)-1:0]                rank_t;
  typedef logic [$clog2(Len5Cfg.BB_MAX_INSTR+1)-1:0] pos_t;
  typedef logic [$clog2(MaxStores+1)-1:0]            stores_t;
  typedef logic [$clog2(Len5Cfg.STBUFF_DEPTH+1)-1:0] group_stores_t;

  // One input to every merge has completed. Only one original can
  // contribute outstanding operations, even after a chain of merges.
  typedef struct packed {
    count_t total;
    pos_t   pending;
    logic   fault;
    logic   conditional;
    flags_t flags;
    ptr_t   history;
    cfi_t   cfi;
  } entry_t;

  logic open_q, open_d;
  pos_t tail_position;
  stores_t tail_stores_q, tail_stores_d;
  logic [Depth-1:0] closed, unresolved_q, unresolved_d;
  rank_t originals_q[Depth], originals_d[Depth];
  group_stores_t num_stores_q[Depth], num_stores_d[Depth];
  count_t [2:0] events_q[Depth], events_d[Depth];

  entry_t entry_q[Depth], entry_d[Depth];
  slot_t  [Depth-1:0] order_q, order_d;
  rank_t  count_q, count_d;
  logic   [Depth-1:0] valid_q, valid_d, dead_q, dead_d, kill;
  slot_t  head, youngest, restart;
  rank_t  keep;
  logic   publish, redirect, reclaim;
  slot_t  released;
  logic   combine;
  slot_t  absorbed, survivor;
  logic   [Width-1:0] free_valid, ends;
  slot_t  [Width-1:0] free_slot;
  pos_t   [Width-1:0] position;
  stores_t [Width-1:0] stores;

  // -------------------
  // ORDERED PUBLICATION
  // -------------------

  assign head         = order_q[0];
  assign youngest     = order_q[slot_t'(count_q - 1'b1)];
  assign empty_o      = count_q == '0;
  assign replay_o     = active_i && !empty_o && entry_q[head].fault;
  assign replay_pc_o  = pc_read_i[head];
  assign publish      = active_i && !empty_o && closed[head] &&
                        entry_q[head].pending == '0 && !entry_q[head].fault;
  assign total_o      = entry_q[head].total;
  assign originals_o  = count_t'(originals_q[head]);
  assign classes_o    = Hpm ? {count_t'(num_stores_q[head]), events_q[head]} : '0;
  assign flags_o      = entry_q[head].flags;

  assign publish_cfi_o = entry_q[head].cfi;
  assign publish_ptr_o = entry_q[head].history;
  assign publish_ras_o = ras_read_i[head];

  always_comb begin : live_instructions
    pending_o = '0;

    for (int b = 0; b < Depth; b++) begin
      if (valid_q[b]) begin
        pending_o.total      += 32'(entry_q[b].total);
        pending_o.effects.fp |= |entry_q[b].flags.raw;

        if (Hpm) begin
          pending_o.effects.jumps    |= |events_q[b][0];
          pending_o.effects.branches |= |events_q[b][1];
          pending_o.effects.loads    |= |events_q[b][2];
          pending_o.effects.stores   |= |num_stores_q[b];
        end
      end
    end
  end

  // ---------------
  // BLOCK FORMATION
  // ---------------

  prio_enc_multi #(
    .N          (Depth),
    .NUM_RESULTS(Width),
    .INV        (1'b1)
  ) u_slots (
    .lines_i(~(valid_q | dead_q)),
    .enc_o  (free_slot),
    .valid_o(free_valid)
  );

  // Only the youngest original can still accept instructions. A forward
  // merge changes its group total while preserving its formation position.
  for (genvar b = 0; b < Depth; b++) begin : gen_closed
    assign closed[b] = !open_q || youngest != slot_t'(b);
  end

  if (Forward) begin : gen_position
    always_ff @(posedge clk_i) begin : save_position
      for (int i = 0; i < Width; i++) begin
        if (active_i && accept_i[i]) tail_position <= position[i];
      end
    end
  end else begin : gen_original_position
    assign tail_position = pos_t'(entry_q[youngest].total);
  end

  // Preview the complete prefix independently of execution grants. Only
  // accepted lanes write state, so a stalled suffix cannot reserve a slot.
  always_comb begin : formation
    logic open_block, is_store, control;
    slot_t slot;
    pos_t pos;
    stores_t nstores;
    logic [Width-1:0] grant;
    logic [Width-1:0] next_free;

    slot       = youngest;
    open_block = open_q;
    pos        = tail_position;
    nstores    = tail_stores_q;
    next_free  = Width'(1);
    grant      = '1;

    for (int i = 0; i < Width; i++) begin
      is_store = class_i[i] == COMM_TYPE_STORE;
      control  = class_i[i] inside {COMM_TYPE_BRANCH, COMM_TYPE_JUMP};
      first_o[i] = !open_block || (is_store && nstores == stores_t'(MaxStores));

      if (first_o[i]) begin
        pos      = '0;
        nstores  = '0;
        grant[i] = |(free_valid & next_free);

        for (int k = 0; k < Width; k++) begin
          if (next_free[k]) slot = free_slot[k];
        end

        next_free = next_free << 1;
      end

      pos         = pos + 1'b1;
      nstores     = nstores + stores_t'(is_store);
      position[i] = pos;
      stores[i]   = nstores;
      slot_o[i]   = slot;
      ends[i]     = control || position[i] == pos_t'(Len5Cfg.BB_MAX_INSTR) || class_i[i] == COMM_TYPE_EXCEPT;
      open_block  = !ends[i];
      ready_o[i]  = &grant && !redirect && !replay_o && !drain_i;
    end
  end

  // ------------------
  // SELECTIVE RECOVERY
  // ------------------

  assign restart       = complete_slot_i[BranchChannel];
  assign redirect      = active_i && redirect_i && !replay_o;
  assign branch_id_o   = entry_q[restart].cfi;
  assign branch_ras_o  = ras_read_i[restart];
  assign branch_ptr_o  = entry_q[restart].history;
  assign conditional_o = entry_q[restart].conditional;

  // Cancel the entire suffix now. Recycle the first dead slot on this
  // edge and one per later edge. New path slots never enter the old mask.
  always_comb begin : squash
    keep = count_q;
    kill = '0;

    for (int i = 0; i < Depth; i++) begin
      if (redirect && i < count_q && order_q[i] == restart) keep = rank_t'(i + 1);
      if (i >= keep && i < count_q) kill[order_q[i]] = 1'b1;
    end
  end

  slot_t cleanup_slot;
  logic  cleanup_valid;

  prio_enc_multi #(
    .N          (Depth),
    .NUM_RESULTS(1),
    .INV        (1'b1)
  ) u_cleanup (
    .lines_i(dead_q),
    .enc_o  (cleanup_slot),
    .valid_o(cleanup_valid)
  );

  assign reclaim  = |kill || cleanup_valid;
  assign released = |kill ? order_q[slot_t'(keep)] : cleanup_slot;

  // Merge selection
  // ---------------
  slot_t older, younger;
  logic merge_attempt, merge_full, merge_unresolved, merge_waiting;
  logic unused_statistics;

  if (Merge) begin : gen_merge
    logic [Depth-1:0] adjacent, full, unresolved, waiting, eligible;
    slot_t rank;
    logic selected;

    // An unresolved boundary is reversible until its own branch returns.
    // Unrelated older branches can still squash both entries together.
    for (genvar i = 0; i < Depth-1; i++) begin : gen_pair
      slot_t a, b;
      logic store_limit;

      assign a = order_q[i];
      assign b = order_q[i+1];

      // Reserve the remaining store allowance of an open successor.
      if (CheckStores) begin : gen_store_limit
        logic [31:0] reserved;

        assign reserved = closed[b] ? '0 : MaxStores - 32'(tail_stores_q);
        assign store_limit = 32'(num_stores_q[a]) + 32'(num_stores_q[b]) + reserved > Len5Cfg.STBUFF_DEPTH;
      end else begin : gen_store_fits
        assign store_limit = 1'b0;
      end

      assign adjacent[i] = active_i && !redirect && !replay_o && !flush_i && count_q > rank_t'(i+1) &&
                           !(i == 0 && publish) && !entry_q[a].fault && !entry_q[b].fault;
      assign full[i] = 32'(originals_q[a]) + 32'(originals_q[b]) > Depth || store_limit;
      assign unresolved[i] = Backward && unresolved_q[a];
      assign waiting[i] = Backward ? !closed[b] || entry_q[b].pending != '0 : entry_q[a].pending != '0;
      assign eligible[i] = adjacent[i] && !full[i] && !unresolved[i] && !waiting[i];
    end

    assign adjacent[Depth-1]   = 1'b0;
    assign full[Depth-1]       = 1'b0;
    assign unresolved[Depth-1] = 1'b0;
    assign waiting[Depth-1]    = 1'b0;
    assign eligible[Depth-1]   = 1'b0;

    prio_enc_multi #(
      .N          (Depth),
      .NUM_RESULTS(1),
      .INV        (1'b1)
    ) u_pair (
      .lines_i(eligible),
      .enc_o  (rank),
      .valid_o(selected)
    );

    assign combine          = selected;
    assign older            = order_q[rank];
    assign younger          = order_q[rank+1'b1];
    assign absorbed         = Backward ? younger : older;
    assign survivor         = Backward ? older : younger;
    assign merge_attempt    = |adjacent;
    assign merge_full       = |(adjacent & full);
    assign merge_unresolved = |(adjacent & unresolved);
    assign merge_waiting    = |(adjacent & waiting);
  end else begin : gen_no_merge
    assign combine          = 1'b0;
    assign absorbed         = '0;
    assign survivor         = '0;
    assign older            = '0;
    assign younger          = '0;
    assign merge_attempt    = 1'b0;
    assign merge_full       = 1'b0;
    assign merge_unresolved = 1'b0;
    assign merge_waiting    = 1'b0;
  end

  assign unused_statistics = ^{merge_attempt, merge_full, merge_unresolved, merge_waiting};

  assign event_o = '{
    active: active_i, publish: publish, head: head, redirect: redirect, restart: restart,
    kill: kill, reclaim: reclaim, released: released, combine: combine, absorbed: absorbed, survivor: survivor
  };

  // ---------------------
  // MEMBERSHIP AND COUNTS
  // ---------------------

  // Reduce by stable owner before applying issue and merge. A redirect
  // suppresses its younger siblings on the other registered channels.
  pos_t   finished[Depth];
  logic   [Depth-1:0] fault;
  flags_t accrued[Depth];

  for (genvar b = 0; b < Depth; b++) begin : gen_completed
    logic [Channels-1:0] hit;

    for (genvar k = 0; k < Channels; k++) begin : gen_owner
      assign hit[k] = complete_i[k] && complete_slot_i[k] == slot_t'(b);
    end

    assign finished[b] = pos_t'($countones(hit));
    assign fault[b]    = |(hit & fault_i);

    always_comb begin : flags
      accrued[b] = '0;

      for (int k = 0; k < Channels; k++) begin
        accrued[b] |= hit[k] ? flags_i[k] : '0;
      end
    end
  end

  always_comb begin : update
    slot_t last;
    ras_t ras;
    ptr_t ptr;
    cfi_t cfi;
    logic remove_slot;
    entry_t group;

    remove_slot = 1'b0;
    group       = '0;
    pc_we_o     = '0;
    ras_we_o    = '0;

    foreach (entry_d[b]) begin
      entry_d[b]      = entry_q[b];
      pc_write_o[b]   = '0;
      ras_write_o[b]  = ras_read_i[b];
      originals_d[b]  = originals_q[b];
      events_d[b]     = events_q[b];
      num_stores_d[b] = num_stores_q[b];
    end

    valid_d       = valid_q & ~kill;
    dead_d        = dead_q | kill;
    order_d       = order_q;
    count_d       = keep;
    open_d        = open_q && !redirect;
    tail_stores_d = tail_stores_q;
    unresolved_d  = unresolved_q;
    ras           = empty_o ? confirmed_ras_i : ras_read_i[youngest];
    ptr           = empty_o ? confirmed_ptr_i : entry_q[youngest].history;
    cfi           = empty_o ? confirmed_cfi_i : entry_q[youngest].cfi;
    last          = youngest;

    if (reclaim) dead_d[released] = 1'b0;

    if (publish) begin
      valid_d[head] = 1'b0;
      order_d       = order_q >> $bits(slot_t);
      count_d       = keep - 1'b1;
    end

    if (active_i) begin
      for (int b = 0; b < Depth; b++) begin
        entry_d[b].pending -= finished[b];
        entry_d[b].fault   |= fault[b];
        entry_d[b].flags   |= accrued[b];
      end

      if (resolved_i) unresolved_d[restart] = 1'b0;
    end

    if (active_i && !redirect) begin
      for (int i = 0; i < Width; i++) begin
        if (accept_i[i]) begin
          last = slot_o[i];

          if (first_o[i]) begin
            order_d[slot_t'(count_d)] = last;
            count_d                   = count_d + 1'b1;
            valid_d[last]             = 1'b1;
            entry_d[last]             = '0;
            originals_d[last]         = rank_t'(1);
            events_d[last]            = '0;
            num_stores_d[last]        = '0;
            pc_we_o[last]             = 1'b1;
            pc_write_o[last]          = pc_i[i];
          end

          // Non-control lanes carry the next CFI ID. The saved frontier
          // includes only actual control transfers in the accepted prefix.
          if (class_i[i] inside {COMM_TYPE_BRANCH, COMM_TYPE_JUMP}) cfi = cfi_i[i];
          if (class_i[i] == COMM_TYPE_BRANCH) ptr = ptr + 1'b1;
          if (ras_i[i].action) ras = ras_i[i];

          ras_we_o[last]           |= first_o[i] || ras_i[i].action;
          ras_write_o[last]         = ras;
          entry_d[last].history     = ptr;
          entry_d[last].cfi         = cfi;
          entry_d[last].total      += 1'b1;
          entry_d[last].conditional = class_i[i] == COMM_TYPE_BRANCH;
          unresolved_d[last]        = class_i[i] inside {COMM_TYPE_BRANCH, COMM_TYPE_JUMP};
          open_d                    = !ends[i];
          tail_stores_d             = stores[i];

          if (Hpm) begin
            events_d[last][0] += count_t'(class_i[i] == COMM_TYPE_JUMP);
            events_d[last][1] += count_t'(class_i[i] == COMM_TYPE_BRANCH);
            events_d[last][2] += count_t'(class_i[i] == COMM_TYPE_LOAD);
          end

          if (Hpm || CheckStores) num_stores_d[last] += group_stores_t'(class_i[i] == COMM_TYPE_STORE);

          if (class_i[i] == COMM_TYPE_EXCEPT) entry_d[last].fault = 1'b1;
          else entry_d[last].pending += 1'b1;
        end
      end

      // A serializing head or a completely drained open group cannot wait
      // for another grant to create a boundary.
      if (!empty_o && !accept_i[0] && (drain_i || entry_q[youngest].pending == '0)) open_d = 1'b0;
    end

    // B supplies the exit state. The absorbed side is already complete.
    if (Merge && combine) begin
      group          = entry_d[younger];
      group.total   += entry_d[older].total;
      group.flags   |= entry_d[older].flags;
      group.fault   |= entry_d[older].fault;

      if (Backward) begin
        group.pending           = entry_d[older].pending;
        ras_we_o[survivor]      = 1'b1;
        ras_write_o[survivor]   = ras_write_o[younger];
      end else begin
        pc_we_o[survivor]       = 1'b1;
        pc_write_o[survivor]    = pc_read_i[older];
      end

      originals_d[survivor]  = originals_d[older] + originals_d[younger];
      num_stores_d[survivor] = num_stores_d[older] + num_stores_d[younger];
      unresolved_d[survivor] = unresolved_d[younger];

      for (int k = 0; k < 3; k++) begin
        events_d[survivor][k] = events_d[older][k] + events_d[younger][k];
      end

      entry_d[survivor] = group;
      valid_d[absorbed] = 1'b0;

      for (int i = 0; i < Depth-1; i++) begin
        if (order_d[i] == absorbed) remove_slot = 1'b1;
        if (remove_slot) order_d[i] = order_d[i+1];
      end

      count_d -= 1'b1;
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : membership
    if (!rst_ni) begin
      open_q  <= 1'b0;
      valid_q <= '0;
      dead_q  <= '0;
      order_q <= '0;
      count_q <= '0;
    end else if (flush_i) begin
      open_q  <= 1'b0;
      valid_q <= '0;
      dead_q  <= '0;
      order_q <= '0;
      count_q <= '0;
    end else begin
      open_q  <= open_d;
      valid_q <= valid_d;
      dead_q  <= dead_d;
      order_q <= order_d;
      count_q <= count_d;
    end
  end

  always_ff @(posedge clk_i) begin : tail_store_count
    if (active_i && accept_i[0]) tail_stores_q <= tail_stores_d;
  end

  for (genvar b = 0; b < Depth; b++) begin : gen_entry
    always_ff @(posedge clk_i) begin : metadata
      if (valid_d[b]) entry_q[b] <= entry_d[b];
    end

    if (Merge) begin : gen_originals
      always_ff @(posedge clk_i) begin : save_originals
        if (valid_d[b]) originals_q[b] <= originals_d[b];
      end
    end else begin : gen_single
      assign originals_q[b] = rank_t'(1);
    end

    if (Backward) begin : gen_boundary
      always_ff @(posedge clk_i) begin : save_boundary
        if (valid_d[b]) unresolved_q[b] <= unresolved_d[b];
      end
    end else begin : gen_no_boundary
      assign unresolved_q[b] = 1'b0;
    end

    if (Hpm) begin : gen_events
      always_ff @(posedge clk_i) begin : save_events
        if (valid_d[b]) events_q[b] <= events_d[b];
      end
    end else begin : gen_no_events
      assign events_q[b] = '0;
    end

    if (Hpm || CheckStores) begin : gen_stores
      always_ff @(posedge clk_i) begin : save_stores
        if (valid_d[b]) num_stores_q[b] <= num_stores_d[b];
      end
    end else begin : gen_no_stores
      assign num_stores_q[b] = '0;
    end
  end

`ifndef SYNTHESIS
  // Track boundaries and stores independently even when the configured
  // policy needs neither register in the synthesized table.
  logic [Depth-1:0] check_unresolved;
  int unsigned check_stores[Depth];

  always @(posedge clk_i) begin : check_membership
    logic [Depth-1:0] boundary;
    int unsigned nstores[Depth];
    int unsigned outstanding[Depth];

    boundary = check_unresolved;
    nstores  = check_stores;

    for (int b = 0; b < Depth; b++) begin
      outstanding[b] = 32'(entry_q[b].pending);
    end

    if (active_i && resolved_i) boundary[restart] = 1'b0;

    for (int k = 0; k < Channels; k++) begin
      if (active_i && complete_i[k]) outstanding[complete_slot_i[k]]--;
    end

    for (int i = 0; i < Width; i++) begin
      if (active_i && accept_i[i]) begin
        if (first_o[i]) begin
          nstores[slot_o[i]]     = 0;
          outstanding[slot_o[i]] = 0;
        end

        boundary[slot_o[i]] = class_i[i] inside {COMM_TYPE_BRANCH, COMM_TYPE_JUMP};
        if (class_i[i] == COMM_TYPE_STORE) nstores[slot_o[i]]++;
        if (class_i[i] != COMM_TYPE_EXCEPT) outstanding[slot_o[i]]++;
      end
    end

    if (combine) begin
      boundary[survivor]     = boundary[younger];
      nstores[survivor]     += nstores[absorbed];
      outstanding[survivor] += outstanding[absorbed];
    end

    if (rst_ni && active_i && !flush_i) begin
      for (int b = 0; b < Depth; b++) begin
        if (valid_d[b]) begin
          assert (nstores[b] <= Len5Cfg.STBUFF_DEPTH);
          assert (outstanding[b] <= Len5Cfg.BB_MAX_INSTR && outstanding[b] == 32'(entry_d[b].pending));
          if (CheckStores || Hpm) assert (nstores[b] == 32'(num_stores_d[b]));
          if (Backward) assert (boundary[b] == unresolved_d[b]);
        end
      end
    end

    check_unresolved <= boundary;
    check_stores     <= nstores;
  end

  always @(posedge clk_i) begin : check_order
    if (rst_ni && active_i) begin
      assert ($countones(valid_q) == int'(count_q) && !(|(valid_q & dead_q)));
      assert (!(|(accept_i & ~ready_o)));
      if (resolved_i) assert (complete_i[BranchChannel]);

      for (int k = 0; k < Channels; k++) begin
        if (complete_i[k]) assert (valid_q[complete_slot_i[k]] && entry_q[complete_slot_i[k]].pending != '0);
      end
      if (publish) assert (valid_q[head] && !check_unresolved[head] && total_o != '0);
      if (redirect) assert (check_unresolved[restart] && !(|accept_i));
      if (reclaim) assert (!valid_d[released]);

      if (combine) begin
        assert (!redirect && !replay_o && valid_q[older] && valid_q[younger]);
        assert (closed[older] && !check_unresolved[older]);
        assert (!valid_d[absorbed] && valid_d[survivor]);
        assert (!publish || (head != older && head != younger));
        assert (32'(entry_d[survivor].total) <= Depth * Len5Cfg.BB_MAX_INSTR);
        assert (Backward ? entry_q[younger].pending == '0 : entry_q[older].pending == '0);
      end

      for (int i = 0; i < Depth; i++) begin
        if (i < count_q) assert (valid_q[order_q[i]]);
        for (int j = 0; j < i; j++) begin
          if (i < count_q) assert (order_q[i] != order_q[j]);
        end
      end
    end
  end
`endif
endmodule
