// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0. See http://solderpad.org/licenses/SHL-2.0.

module physical_reg_file #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam int unsigned Width = Len5Cfg.ISSUE_WIDTH,
  localparam type phys_idx_t = logic [$clog2(Len5Cfg.PHYS_REGS)-1:0]
) (
  input logic clk_i,

  // Synchronous write ports
  input logic      [Width-1:0]                     write_valid_i,
  input phys_idx_t [Width-1:0]                     write_phys_i,
  input logic      [Width-1:0][len5_pkg::XLEN-1:0] write_data_i,

  // Asynchronous operand ports
  input  phys_idx_t [Width-1:0][2:0]                     src_phys_i,
  output logic      [Width-1:0][2:0][len5_pkg::XLEN-1:0] src_data_o
);

  logic [len5_pkg::XLEN-1:0] rf_data[Len5Cfg.PHYS_REGS];

  // Unmapped sources read zero in operand_forwarding, so data needs no reset.
  always_ff @(posedge clk_i) begin : write_ports
    for (int i = 0; i < Width; i++) begin
      if (write_valid_i[i]) rf_data[write_phys_i[i]] <= write_data_i[i];
    end
  end

  for (genvar i = 0; i < Width; i++) begin : gen_sources
    for (genvar j = 0; j < 3; j++) begin : gen_operand
      assign src_data_o[i][j] = rf_data[src_phys_i[i][j]];
    end
  end

`ifndef SYNTHESIS
  always @(posedge clk_i) begin : check_writes
    for (int i = 0; i < Width; i++) begin
      if (write_valid_i[i]) begin
        assert (int'(write_phys_i[i]) < Len5Cfg.PHYS_REGS);

        for (int j = 0; j < i; j++) begin
          assert (!write_valid_i[j] || write_phys_i[i] != write_phys_i[j]);
        end
      end
    end
  end
`endif

endmodule
