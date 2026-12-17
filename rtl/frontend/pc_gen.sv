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
// File: pc_gen.sv
// Author: Marco Andorno
// Date: 03/10/2019

module pc_gen #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam logic [len5_pkg::XLEN-1:0] BOOT_PC = Len5Cfg.BOOT_PC
) (
  input  logic                                        clk_i,
  input  logic                                        rst_ni,
  input  logic                                        comm_except_raised_i,
  input  logic                   [len5_pkg::XLEN-1:0] comm_except_pc_i,
  input  logic                                        bu_res_valid_i,
  input  fetch_pkg::resolution_t                      bu_res_i,

  // Predicted target operands and the final predecode successor
  input  logic                       l0_taken_i,
  input  logic [len5_pkg::XLEN-1:0]  l0_pc_i,
  input  logic [len5_pkg::XLEN-1:0]  l0_offset_i,
  input  logic                       l1_redirect_i,
  input  logic [len5_pkg::XLEN-1:0]  l1_pc_i,
  input  logic [len5_pkg::XLEN-1:0]  l1_offset_i,
  input  logic                       predecode_redirect_i,
  input  logic [len5_pkg::XLEN-1:0]  predecode_pc_i,

  input  logic                       mem_ready_i,
  output fetch_pkg::aligned_pc_t     fetch_target_o,
  output logic                       valid_o,
  output logic                       bu_ready_o,
  output logic [len5_pkg::XLEN-1:0]  pc_o
);

  import len5_pkg::*;

  localparam int unsigned BundleBytes = ILEN_BYTE * Len5Cfg.LEN5_MULTIPLE_ISSUES;

  logic [XLEN-1:0] next_pc, add_base, add_offset, adder_out;
  logic            recover, redirect;

  // -------------
  // PC GENERATION
  // -------------

  // Redirect control
  // ----------------
  assign recover  = bu_res_valid_i && bu_res_i.mispredict;
  assign redirect = comm_except_raised_i || recover || predecode_redirect_i || l1_redirect_i;

  // Target adder
  // ------------
  // L0 and L1 share the address adder with sequential fetch and branch fall-through.
  // For an extended target, L1 supplies the absolute address and a zero offset.
  always_comb begin : tgt_addr_op_mux
    if (recover) begin
      add_base   = bu_res_i.pc;
      add_offset = XLEN'(ILEN_BYTE);
    end else if (l1_redirect_i) begin
      add_base   = l1_pc_i;
      add_offset = l1_offset_i;
    end else if (l0_taken_i) begin
      add_base   = l0_pc_i;
      add_offset = l0_offset_i;
    end else begin
      add_base   = pc_o & ~XLEN'(BundleBytes - 1);
      add_offset = XLEN'(BundleBytes);
    end
  end

  assign adder_out = add_base + add_offset;
  // Sampled on an accepted fetch or L1 redirect for the corresponding request.
  assign fetch_target_o = adder_out[XLEN-1:ILEN_BIT_SUFF];

  // Next PC selection
  // -----------------
  // Next PC priority, highest first
  // 1) Commit exception PC
  // 2) Branch misprediction (resolved target if taken, branch PC + 4 otherwise)
  // 3) Final predecode correction
  // 4) L1 correction to the successor followed at fetch
  // 5) Taken L0 prediction
  // 6) Start of the next aligned fetch bundle
  always_comb begin : pc_priority_enc
    if (comm_except_raised_i) next_pc = comm_except_pc_i;
    else if (recover && bu_res_i.taken) next_pc = bu_res_i.target;
    else if (!recover && predecode_redirect_i) next_pc = predecode_pc_i;
    else next_pc = adder_out;
  end

  // PC register
  // -----------
  // A redirect suppresses the current fetch and loads the new PC even if memory is stalled.
  always_ff @(posedge clk_i or negedge rst_ni) begin : pc_reg
    if (!rst_ni) pc_o <= BOOT_PC;
    else if (mem_ready_i || redirect) pc_o <= next_pc;
  end

  assign valid_o    = rst_ni && !redirect;
  assign bu_ready_o = 1'b1;
endmodule
