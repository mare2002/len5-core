// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// FPGA predictor SRAM. Each mask bit enables one independent memory.
module sram_1r1w #(
  parameter int unsigned Depth      = 256,
  parameter int unsigned Columns    = 1,
  parameter int unsigned ColumnBits = 2,
  localparam int unsigned AddrBits = Depth > 1 ? $clog2(Depth) : 1
) (
  input  logic                               clk_i,
  // Lookup
  input  logic                               read_en_i,
  input  logic [AddrBits-1:0]                read_addr_i,
  output logic [Columns-1:0][ColumnBits-1:0] read_data_o,
  // Update
  input  logic                               write_en_i,
  input  logic [AddrBits-1:0]                write_addr_i,
  input  logic [Columns-1:0][ColumnBits-1:0] write_data_i,
  input  logic [Columns-1:0]                 write_mask_i
);

  for (genvar col = 0; col < Columns; col++) begin : gen_column
    (* ram_style = "distributed" *) logic [ColumnBits-1:0] mem[Depth];
    logic [ColumnBits-1:0] data_q;

    always_ff @(posedge clk_i) begin
      if (write_en_i && write_mask_i[col]) mem[write_addr_i] <= write_data_i[col];
    end

    // A coincident lookup samples the old data. A stalled lookup holds it.
    always_ff @(posedge clk_i) begin
      if (read_en_i) data_q <= mem[read_addr_i];
    end

    assign read_data_o[col] = data_q;
  end
endmodule
