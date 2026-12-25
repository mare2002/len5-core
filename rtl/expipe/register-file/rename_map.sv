`include "len5_typedef.svh"
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0. See http://solderpad.org/licenses/SHL-2.0.

module rename_map #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam type slot_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type bb_event_t = `LEN5_BB_EVENT_T(Len5Cfg),
  localparam type phys_idx_t = logic [$clog2(Len5Cfg.PHYS_REGS)-1:0]
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // Issue source lookup and accepted destination writes
  input  expipe_pkg::arch_idx_t [Width-1:0][2:0] src_arch_i,
  output logic                  [Width-1:0][2:0] src_mapped_o,
  output phys_idx_t             [Width-1:0][2:0] src_phys_o,
  input  logic                  [Width-1:0]      alloc_valid_i,
  input  expipe_pkg::arch_idx_t [Width-1:0]      alloc_arch_i,
  input  phys_idx_t             [Width-1:0]      alloc_phys_i,

  // Block exit maps and physical ownership
  input  bb_event_t                      bb_i,
  input  slot_t      [Width-1:0]         issue_block_i,
  input  logic       [Width-1:0]         first_i,
  input  logic       [Width-1:0]         accept_i,
  input  logic       [Width-1:0]         write_i,
  output logic       [Width-1:0]         reuse_o,
  output phys_idx_t  [Width-1:0]         assigned_phys_o,
  output logic [Len5Cfg.PHYS_REGS-1:0]   confirm_o,
  output logic [Len5Cfg.PHYS_REGS-1:0]   release_o,

  // In-order retirement
  input  logic                  retire_valid_i,
  input  expipe_pkg::arch_idx_t retire_arch_i,
  input  phys_idx_t             retire_phys_i,
  output logic                  release_valid_o,
  output phys_idx_t             release_phys_o
);

  localparam int unsigned ArchRegs = len5_pkg::XREG_NUM + len5_pkg::FREG_NUM;

  typedef struct packed {
    logic      valid;
    phys_idx_t phys;
  } mapping_t;

  mapping_t confirmed_q[ArchRegs], speculative_q[ArchRegs];
  mapping_t retiring;
  logic unused_event;

  assign unused_event = ^{bb_i.kill, bb_i.reclaim, bb_i.released, bb_i.combine, bb_i.absorbed, bb_i.survivor};

  mapping_t [ArchRegs-1:0] published, restored;
  logic     [ArchRegs-1:0] publish_write;

  // Read the pre-issue map. The issue queue identifies the youngest older
  // writer in the bundle and issue_dependencies forwards its ROB tag.
  for (genvar i = 0; i < Width; i++) begin : gen_sources
    for (genvar j = 0; j < 3; j++) begin : gen_operand
      assign src_mapped_o[i][j] = speculative_q[src_arch_i[i][j]].valid;
      assign src_phys_o[i][j]   = speculative_q[src_arch_i[i][j]].phys;
    end
  end

  // The first retirement of a destination has no displaced name.
  assign retiring        = '{valid: 1'b1, phys: retire_phys_i};
  assign release_valid_o = retire_valid_i && confirmed_q[retire_arch_i].valid;
  assign release_phys_o  = confirmed_q[retire_arch_i].phys;

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_blocks
    localparam int unsigned Depth = Len5Cfg.BB_DEPTH;

    // x0 has no mapping. A zero ID means unmapped except for the single
    // logical destination named by p0_arch. A zero p0_arch means no owner.
    typedef struct packed {
      phys_idx_t [ArchRegs-1:1] phys;
      expipe_pkg::arch_idx_t    p0_arch;
    } exit_map_t;

    exit_map_t exit_q[Depth], exit_d[Depth];
    exit_map_t head_map, restart_map;
    logic [ArchRegs-1:1] maps_p0;
    logic [Depth-1:0] update;
    logic [ArchRegs-1:0] local_writes, local_next;
    logic [Width-1:0] reuse_map;
    logic [Width-1:0][Width-1:0] reuse_lane;

    // Only writes in the same original block can share a name. A grant
    // implies that every older lane has been accepted.
    for (genvar i = 0; i < Width; i++) begin : gen_lane
      always_comb begin : previous_writer
        reuse_map[i]  = bb_i.active && !first_i[i] && local_writes[alloc_arch_i[i]];
        reuse_lane[i] = '0;

        for (int j = 0; j < i; j++) begin
          if (first_i[j]) reuse_map[i] = 1'b0;
          if (bb_i.active && write_i[j] && issue_block_i[i] == issue_block_i[j] &&
              alloc_arch_i[i] == alloc_arch_i[j]) reuse_lane[i][j] = 1'b1;
        end
      end

      assign reuse_o[i] = write_i[i] && (reuse_map[i] || |reuse_lane[i]);
    end

    always_comb begin : physical_names
      assigned_phys_o = alloc_phys_i;

      for (int i = 0; i < Width; i++) begin
        if (reuse_map[i]) assigned_phys_o[i] = speculative_q[alloc_arch_i[i]].phys;

        for (int j = 0; j < i; j++) begin
          if (reuse_lane[i][j]) assigned_phys_o[i] = assigned_phys_o[j];
        end
      end
    end

    // Exit checkpoints
    // ----------------
    for (genvar a = 1; a < ArchRegs; a++) begin : gen_p0
      assign maps_p0[a] = speculative_q[a].valid && speculative_q[a].phys == '0;
    end

    always_comb begin : exit_maps
      exit_map_t snapshot;

      snapshot   = '0;
      local_next = local_writes;
      update     = '0;
      exit_d     = exit_q;

      // Invalid live mappings hold ID zero from reset. Encode the unique
      // p0 owner once before applying the accepted lanes in program order.
      for (int a = 1; a < ArchRegs; a++) begin
        snapshot.phys[a]  = speculative_q[a].phys;
        snapshot.p0_arch |= maps_p0[a] ? expipe_pkg::arch_idx_t'(a) : '0;
      end

      for (int i = 0; i < Width; i++) begin
        if (bb_i.active && accept_i[i]) begin
          if (first_i[i]) local_next = '0;

          if (alloc_valid_i[i]) begin
            local_next[alloc_arch_i[i]]    = 1'b1;
            snapshot.phys[alloc_arch_i[i]] = assigned_phys_o[i];

            if (assigned_phys_o[i] == '0) snapshot.p0_arch = alloc_arch_i[i];
            else if (snapshot.p0_arch == alloc_arch_i[i]) snapshot.p0_arch = '0;
          end

          update[issue_block_i[i]] = 1'b1;
          exit_d[issue_block_i[i]] = snapshot;
        end
      end

      // Only backward merging moves B's exit. The local write set always
      // describes the current original block, even when B inherits A.
      if (Len5Cfg.BB_MERGE_MODE == len5_config_pkg::BB_MERGE_BACKWARD && bb_i.combine) begin
        update[bb_i.survivor] = 1'b1;
        exit_d[bb_i.survivor] = exit_d[bb_i.absorbed];
      end
    end

    always_ff @(posedge clk_i or negedge rst_ni) begin : local_ownership
      if (!rst_ni) local_writes <= '0;
      else if (flush_i || bb_i.redirect) local_writes <= '0;
      else if (accept_i[0]) local_writes <= local_next;
    end

    for (genvar b = 0; b < Depth; b++) begin : gen_exit
      always_ff @(posedge clk_i) begin : save
        if (update[b]) exit_q[b] <= exit_d[b];
      end
    end

    // Publication and redirect can read different rows on the same edge.
    assign head_map         = exit_q[bb_i.head];
    assign restart_map      = exit_q[bb_i.restart];
    assign published[0]     = '0;
    assign restored[0]      = '0;
    assign publish_write[0] = 1'b0;

    for (genvar a = 1; a < ArchRegs; a++) begin : gen_decode
      assign restored[a].phys   = restart_map.phys[a];
      assign restored[a].valid  = |restart_map.phys[a] || restart_map.p0_arch == expipe_pkg::arch_idx_t'(a);
      assign published[a].phys  = head_map.phys[a];
      assign published[a].valid = |head_map.phys[a] || head_map.p0_arch == expipe_pkg::arch_idx_t'(a);

      // Every first write takes a fresh name. At the head all predecessor
      // mappings are confirmed, including those inherited through a merge.
      assign publish_write[a] = bb_i.publish && published[a].valid &&
                                (!confirmed_q[a].valid || confirmed_q[a].phys != published[a].phys);
    end

    always_comb begin : transfer_ownership
      confirm_o = '0;
      release_o = '0;

      for (int a = 1; a < ArchRegs; a++) begin
        if (publish_write[a]) begin
          confirm_o[published[a].phys] = 1'b1;
          if (confirmed_q[a].valid) release_o[confirmed_q[a].phys] = 1'b1;
        end
      end
    end

`ifndef SYNTHESIS
    always @(posedge clk_i) begin : check_encoding
      if (rst_ni) begin
        assert ($onehot0(maps_p0));

        for (int a = 1; a < ArchRegs; a++) begin
          assert (speculative_q[a].valid || speculative_q[a].phys == '0);
          if (bb_i.publish) begin
            assert (!confirmed_q[a].valid || published[a].valid);
            if (head_map.p0_arch == expipe_pkg::arch_idx_t'(a)) assert (published[a].phys == '0);
          end

          if (bb_i.redirect && restart_map.p0_arch == expipe_pkg::arch_idx_t'(a)) assert (restored[a].phys == '0);
        end
      end
    end
`endif
  end else begin : gen_ordered
    logic unused_block;

    assign unused_block    = ^{issue_block_i, first_i, accept_i, write_i, bb_i};
    assign reuse_o         = '0;
    assign assigned_phys_o = alloc_phys_i;
    assign confirm_o       = '0;
    assign release_o       = '0;
    assign publish_write   = '0;
    assign published       = '0;
    assign restored        = '0;
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : confirmed_map
    if (!rst_ni) begin
      foreach (confirmed_q[a]) confirmed_q[a] <= '0;
    end else if (bb_i.publish) begin
      foreach (confirmed_q[a]) begin
        if (publish_write[a]) confirmed_q[a] <= published[a];
      end
    end else if (retire_valid_i) begin
      confirmed_q[retire_arch_i] <= retiring;
    end
  end

  always_ff @(posedge clk_i or negedge rst_ni) begin : speculative_map
    if (!rst_ni) begin
      foreach (speculative_q[a]) speculative_q[a] <= '0;
    end else if (flush_i) begin
      // A retiring jump's link survives the flush of younger instructions.
      foreach (speculative_q[a]) speculative_q[a] <= confirmed_q[a];

      if (retire_valid_i) speculative_q[retire_arch_i] <= retiring;
    end else if (bb_i.redirect) begin
      foreach (speculative_q[a]) speculative_q[a] <= restored[a];
    end else begin
      // Repeated destinations leave the youngest accepted mapping visible.
      for (int i = 0; i < Width; i++) begin
        if (alloc_valid_i[i]) speculative_q[alloc_arch_i[i]] <= '{valid: 1'b1, phys: assigned_phys_o[i]};
      end
    end
  end

`ifndef SYNTHESIS
  always @(posedge clk_i) begin : check_mappings
    if (rst_ni) begin
      assert (!confirmed_q[0].valid && !speculative_q[0].valid);
      if (retire_valid_i) assert (|retire_arch_i && int'(retire_phys_i) < Len5Cfg.PHYS_REGS);
      if (release_valid_o) assert (retire_phys_i != release_phys_o);

      for (int i = 0; i < Width; i++) begin
        if (alloc_valid_i[i]) assert (!flush_i && |alloc_arch_i[i] && int'(assigned_phys_o[i]) < Len5Cfg.PHYS_REGS);
      end
    end
  end
`endif

endmodule
