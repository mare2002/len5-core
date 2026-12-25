// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"

// Each accepted producer has a distinct ROB tag. A waiting operand can
// therefore select its value with a one-hot reduction across the CDBs.
module cdb_operand #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam int unsigned Channels = Len5Cfg.NUM_CDB
) (
  input  logic      [Channels-1:0]  cdb_valid_i,
  input  cdb_data_t [Channels-1:0]  cdb_data_i,
  input  rob_idx_t                  rob_idx_i,
  output logic                      valid_o,
  output logic [len5_pkg::XLEN-1:0] value_o
);
  import len5_pkg::XLEN;

  logic [Channels-1:0] hit;

  for (genvar k = 0; k < Channels; k++) begin : gen_match
    logic unused_metadata;

    assign hit[k]          = cdb_valid_i[k] && cdb_data_i[k].rob_idx == rob_idx_i;
    assign unused_metadata = ^{cdb_data_i[k].except_raised, cdb_data_i[k].except_code, cdb_data_i[k].flags};
  end

  assign valid_o = |hit;

  if (Channels == 1) begin : gen_single
    assign value_o = cdb_data_i[0].res_value;
  end else begin : gen_multi
    always_comb begin : select_operand
      value_o = '0;

      for (int k = 0; k < Channels; k++) begin
        value_o |= {XLEN{hit[k]}} & cdb_data_i[k].res_value;
      end
    end
  end
endmodule
