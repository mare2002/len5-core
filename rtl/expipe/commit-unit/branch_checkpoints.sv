`include "len5_typedef.svh"
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// Ordered issue checkpoints RAS actions by ROB tag. Block execution uses
// the same payload rows for the post-action top at each block's exit.
module branch_checkpoints #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type ras_checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg),
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam int unsigned Depth = Len5Cfg.CHECKPOINT_DEPTH,
  localparam int unsigned BlockDepth = Len5Cfg.BB_DEPTH
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  input  logic            [Width-1:0] issue_valid_i,
  output logic            [Width-1:0] issue_ready_o,
  input  rob_idx_t        [Width-1:0] issue_idx_i,
  input  ras_checkpoint_t [Width-1:0] checkpoint_i,

  input  rob_idx_t        resolve_idx_i,
  output ras_checkpoint_t resolved_o,
  input  logic            retire_i,
  input  rob_idx_t        retire_idx_i,
  output ras_checkpoint_t retired_o,

  input  logic                  block_mode_i,
  input  logic [BlockDepth-1:0] block_we_i,
  input  ras_checkpoint_t       block_write_i[BlockDepth],
  output ras_checkpoint_t       block_read_o[BlockDepth]
);
  localparam int unsigned Ports = Len5Cfg.BU_ISSUE_WIDTH;
  localparam int unsigned Rows  = Len5Cfg.BB_COMMIT_EN && BlockDepth > Depth ? BlockDepth : Depth;

  // Ordered reads reconstruct the action bit from a valid ROB tag match.
  // Block checkpoints already include the action's effect on the top.
  localparam int unsigned PayloadWidth = $bits(ras_checkpoint_t) - 1;

  typedef logic [(Ports > 1 ? $clog2(Ports) : 1)-1:0] port_t;
  typedef logic [(Depth > 1 ? $clog2(Depth) : 1)-1:0] slot_t;
  typedef `LEN5_ISSUE_COUNT_T(Len5Cfg) count_t;

  logic     [Depth-1:0]        valid_q, resolve_match, retire_match;
  rob_idx_t                    owner_q[Depth];
  logic     [PayloadWidth-1:0] checkpoint_q[Rows];

  logic  [Ports-1:0] available;
  slot_t [Ports-1:0] slot;
  logic  [Width-1:0] request, granted;
  slot_t [Width-1:0] destination;

  // ----------
  // ALLOCATION
  // ----------
  prio_enc_multi #(
    .N          (Depth),
    .NUM_RESULTS(Ports),
    .INV        (1'b1)
  ) u_select (
    .lines_i(~valid_q),
    .enc_o  (slot),
    .valid_o(available)
  );

  // A full checkpoint table blocks only the first unserved action and
  // its suffix. The optional training queue never enters this decision.
  for (genvar i = 0; i < Width; i++) begin : gen_lane
    count_t rank;

    if (i == 0) begin : gen_first
      assign rank = '0;
    end else begin : gen_rank
      assign rank = count_t'($countones(request[i-1:0]));
    end

    assign request[i]       = checkpoint_i[i].action;
    assign granted[i]       = !request[i] || (rank < count_t'(Ports) && available[port_t'(rank)]);
    assign issue_ready_o[i] = &granted[i:0];
    assign destination[i]   = slot[port_t'(rank)];
  end

  // --------------------
  // RECOVERY AND RELEASE
  // --------------------
  for (genvar j = 0; j < Depth; j++) begin : gen_checkpoint
    logic [Width-1:0]        insert;
    logic                    block_write;
    logic [PayloadWidth-1:0] block_payload;

    if (Len5Cfg.BB_COMMIT_EN && j < BlockDepth) begin : gen_shared
      assign block_write   = block_mode_i && block_we_i[j];
      assign block_payload = block_write_i[j][PayloadWidth-1:0];
    end else begin : gen_ordered
      assign block_write   = 1'b0;
      assign block_payload = '0;
    end

    for (genvar i = 0; i < Width; i++) begin : gen_insert
      assign insert[i] = issue_valid_i[i] && request[i] && destination[i] == slot_t'(j);
    end

    assign resolve_match[j] = valid_q[j] && owner_q[j] == resolve_idx_i;
    assign retire_match[j]  = valid_q[j] && owner_q[j] == retire_idx_i;

    always_ff @(posedge clk_i or negedge rst_ni) begin : validity
      if (!rst_ni) valid_q[j] <= 1'b0;
      else if (flush_i || (retire_i && retire_match[j])) valid_q[j] <= 1'b0;
      else if (|insert) valid_q[j] <= 1'b1;
    end

    always_ff @(posedge clk_i) begin : save_checkpoint
      if (block_write) begin
        checkpoint_q[j] <= block_payload;
      end else begin
        for (int i = 0; i < Width; i++) begin
          if (insert[i]) begin
            owner_q[j]      <= issue_idx_i[i];
            checkpoint_q[j] <= checkpoint_i[i][PayloadWidth-1:0];
          end
        end
      end
    end

`ifndef SYNTHESIS
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        $onehot0(insert) && !(valid_q[j] && |insert));
`endif
  end

  // Block slots beyond the ordered capacity only need the block write port.
  for (genvar b = 0; b < BlockDepth; b++) begin : gen_block
    if (Len5Cfg.BB_COMMIT_EN) begin : gen_enabled
      assign block_read_o[b] = {1'b0, checkpoint_q[b]};

      if (b >= Depth) begin : gen_extra
        always_ff @(posedge clk_i) begin : save_block
          if (block_mode_i && block_we_i[b]) checkpoint_q[b] <= block_write_i[b][PayloadWidth-1:0];
        end
      end
    end else begin : gen_disabled
      logic unused_block;

      assign unused_block    = ^{block_mode_i, block_we_i[b], block_write_i[b]};
      assign block_read_o[b] = '0;
    end
  end

  always_comb begin : checkpoint_mux
    resolved_o = '0;
    retired_o  = '0;

    for (int j = 0; j < Depth; j++) begin
      if (resolve_match[j]) resolved_o = {1'b1, checkpoint_q[j]};
      if (retire_match[j]) retired_o = {1'b1, checkpoint_q[j]};
    end
  end

`ifndef SYNTHESIS
  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      $onehot0(resolve_match) && $onehot0(retire_match));

  if (Len5Cfg.BB_COMMIT_EN) begin : gen_check_mode
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        block_mode_i |-> !(|valid_q) && !(|issue_valid_i));
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        !block_mode_i |-> !(|block_we_i));
  end
`endif
endmodule
