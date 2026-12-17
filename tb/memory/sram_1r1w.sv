// Copyright 2026 Politecnico di Torino.
// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// One synchronous read and one masked write. A collision returns the old row.
module sram_1r1w #(
  parameter int unsigned Depth = 256,
  parameter int unsigned Columns = 1,
  parameter int unsigned ColumnBits = 2,
  localparam type idx_t = logic [(Depth > 1 ? $clog2(Depth) : 1)-1:0],
  localparam type row_t = logic [Columns-1:0][ColumnBits-1:0]
) (
  input  logic               clk_i,
  input  logic               read_en_i,
  input  idx_t               read_addr_i,
  output row_t               read_data_o,
  input  logic               write_en_i,
  input  idx_t               write_addr_i,
  input  row_t               write_data_i,
  input  logic [Columns-1:0] write_mask_i
);
  row_t rows[Depth];

  always_ff @(posedge clk_i) begin
    if (read_en_i) read_data_o <= rows[read_addr_i];
    if (write_en_i) begin
      for (int column = 0; column < Columns; column++) begin
        if (write_mask_i[column]) rows[write_addr_i][column] <= write_data_i[column];
      end
    end
  end
endmodule
