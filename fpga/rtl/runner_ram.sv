// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1

// One word per edge. Split depth explicitly at the UltraRAM primitive boundary.
// The read and write ports never access the same word on the same edge.
module runner_ram #(
  parameter int unsigned Width = 64,
  parameter int unsigned Bytes = 262144,
  localparam int unsigned AddrBits = $clog2(Bytes / (Width / 8))
) (
  input  logic                 clk_i,
  input  logic                 read_i,
  input  logic [AddrBits-1:0]  raddr_i,
  output logic [Width-1:0]     rdata_o,
  input  logic                 write_i,
  input  logic [AddrBits-1:0]  waddr_i,
  input  logic [Width-1:0]     wdata_i,
  input  logic [Width/8-1:0]   be_i
);
  localparam int unsigned RowBits = AddrBits > 12 ? 12 : AddrBits;
  localparam int unsigned Banks = 1 << (AddrBits - RowBits);
  localparam int unsigned LaneBits = Width < 64 ? Width : 64;
  localparam int unsigned BankBits = Banks > 1 ? $clog2(Banks) : 1;

  logic [BankBits-1:0] read_bank, write_bank, bank_q;
  logic [Width-1:0] data[Banks];

  assign read_bank  = BankBits'(raddr_i >> RowBits);
  assign write_bank = BankBits'(waddr_i >> RowBits);
  always_ff @(posedge clk_i) begin
    if (read_i) bank_q <= read_bank;
  end
  assign rdata_o = data[bank_q];

  for (genvar bank = 0; bank < Banks; bank++) begin : gen_bank
    for (genvar lane = 0; lane < Width / LaneBits; lane++) begin : gen_lane
      localparam int unsigned First = lane * LaneBits;
      (* ram_style = "ultra" *) logic [LaneBits-1:0] mem[1 << RowBits];
      logic [LaneBits-1:0] result_q;

      always_ff @(posedge clk_i) begin
        if (read_i && read_bank == BankBits'(bank)) result_q <= mem[raddr_i[RowBits-1:0]];
        if (write_i && write_bank == BankBits'(bank)) begin
          for (int b = 0; b < LaneBits/8; b++) begin
            if (be_i[First/8+b]) mem[waddr_i[RowBits-1:0]][8*b+:8] <= wdata_i[First+8*b+:8];
          end
        end
      end
      assign data[bank][First+:LaneBits] = result_q;
    end
  end
endmodule
