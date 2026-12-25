`include "len5_typedef.svh"
// Copyright 2019 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License.  You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: cdb.sv
// Author: Michele Caon
// Date: 11/11/2019

module cdb #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam int unsigned Inputs = expipe_pkg::CDB_SOURCE_COUNT * Len5Cfg.CDB_PORTS,
  localparam int unsigned Channels = Len5Cfg.NUM_CDB
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  input  logic      [Inputs-1:0] rs_valid_i,
  output logic      [Inputs-1:0] rs_ready_o,
  input  cdb_data_t [Inputs-1:0] rs_data_i,

  input  logic      [Channels-1:0] rob_ready_i,
  output logic      [Channels-1:0] valid_o,
  output cdb_data_t [Channels-1:0] data_o
);
  import len5_config_pkg::*;
  import expipe_pkg::CDB_SOURCE_COUNT;

  if (!check_cdb(Len5Cfg)) begin : gen_invalid_configuration
    $fatal(1, "Invalid CDB configuration");
  end

  // -----------------------
  // STATIC PORT CONNECTIONS
  // -----------------------
  // Only the winning rank varies at run time. Each populated rank has
  // one wire from its source and one return wire to the same source.
  for (genvar k = 0; k < Channels; k++) begin : gen_channel
    logic      [CDB_RANKS-1:0] request, accept;
    rob_idx_t  [CDB_RANKS-1:0] tag;
    cdb_data_t [CDB_RANKS-1:0] payload;
    logic [$clog2(CDB_RANKS)-1:0] selected;

    for (genvar r = 0; r < CDB_RANKS; r++) begin : gen_rank
      localparam cdb_pair_t Pair = Len5Cfg.CDB_ROWS[k][r];
      localparam int unsigned Source = 32'(Pair[7:3]) * CDB_SOURCE_COUNT + 32'(Pair[2:0]) - 1;

      if (Pair != CDB_NONE && Source < Inputs) begin : gen_source
        assign request[r]         = rs_valid_i[Source];
        assign payload[r]         = rs_data_i[Source];
        assign rs_ready_o[Source] = accept[r];
      end else begin : gen_none
        logic unused_accept;

        assign request[r]    = 1'b0;
        assign payload[r]    = '0;
        assign unused_accept = accept[r];
      end

      assign tag[r] = payload[r].rob_idx;
    end

    cdb_arbiter #(
      .Inputs  (CDB_RANKS),
      .TagWidth($bits(rob_idx_t))
    ) u_cdb_arbiter (
      .clk_i      (clk_i),
      .rst_ni     (rst_ni),
      .flush_i    (flush_i),
      .valid_i    (request),
      .tag_i      (tag),
      .ready_o    (accept),
      .rob_ready_i(rob_ready_i[k]),
      .rob_valid_o(valid_o[k]),
      .served_o   (selected)
    );

    assign data_o[k] = valid_o[k] ? payload[selected] : '0;
  end

  for (genvar s = 0; s < Inputs; s++) begin : gen_port
    if (!Len5Cfg.CDB_OUTPUTS[s%CDB_SOURCE_COUNT][s/CDB_SOURCE_COUNT]) begin : gen_unused
      logic unused_input;

      assign rs_ready_o[s] = 1'b0;
      assign unused_input  = ^{rs_valid_i[s], rs_data_i[s]};
    end
  end
endmodule
