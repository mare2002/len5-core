`include "len5_typedef.svh"
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0. See http://solderpad.org/licenses/SHL-2.0.

module operand_forwarding #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Channels = Len5Cfg.NUM_CDB,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg)
) (
  input logic     [Width-1:0][2:0]                     mapped_i,
  input logic     [Width-1:0][2:0]                     pending_i,
  input rob_idx_t [Width-1:0][2:0]                     rob_idx_i,
  input logic     [Width-1:0][2:0][len5_pkg::XLEN-1:0] data_i,

  input logic     [Channels-1:0]                      cdb_valid_i,
  input rob_idx_t [Channels-1:0]                      cdb_rob_idx_i,
  input logic     [Channels-1:0][len5_pkg::XLEN-1:0]  cdb_value_i,

  input logic     [Channels-1:0]                      wb_valid_i,
  input rob_idx_t [Channels-1:0]                      wb_rob_idx_i,
  input logic     [Channels-1:0][len5_pkg::XLEN-1:0]  wb_value_i,

  output op_data_t [Width-1:0][2:0] src_o
);
  for (genvar i = 0; i < Width; i++) begin : gen_lanes
    for (genvar j = 0; j < 3; j++) begin : gen_source
      logic [Channels-1:0] live_match, registered_match;
      logic [len5_pkg::XLEN-1:0] forwarded;

      // A newly inserted consumer can miss the live broadcast by one cycle.
      // Each source has one exact producer across both sets of channels.
      for (genvar k = 0; k < Channels; k++) begin : gen_match
        assign live_match[k]       = cdb_valid_i[k] && cdb_rob_idx_i[k] == rob_idx_i[i][j];
        assign registered_match[k] = wb_valid_i[k] && wb_rob_idx_i[k] == rob_idx_i[i][j];
      end

      always_comb begin : bypass
        forwarded = '0;

        for (int k = 0; k < Channels; k++) begin
          forwarded |= live_match[k] ? cdb_value_i[k] : '0;
          forwarded |= registered_match[k] ? wb_value_i[k] : '0;
        end
      end

      assign src_o[i][j].rob_idx = rob_idx_i[i][j];
      assign src_o[i][j].ready   = !mapped_i[i][j] || !pending_i[i][j] || |live_match || |registered_match;

      always_comb begin : operand_mux
        if (!mapped_i[i][j]) src_o[i][j].value = '0;
        else if (!pending_i[i][j]) src_o[i][j].value = data_i[i][j];
        else src_o[i][j].value = forwarded;
      end
    end
  end
endmodule
