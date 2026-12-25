`include "len5_typedef.svh"
// Copyright 2024 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: fpu_unit.sv
// Author: Flavia Guella
// Date: 27/04/2024

module fpu_unit #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type bb_idx_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam int unsigned RsIdxLen = Len5Cfg.FPU_RS_DEPTH > 1 ? $clog2(Len5Cfg.FPU_RS_DEPTH) : 1,
  localparam type rs_idx_t = logic [RsIdxLen-1:0],
  localparam int unsigned NUM_UNITS = Len5Cfg.FPU_NUM_UNITS > 0 ? Len5Cfg.FPU_NUM_UNITS : 1,
  localparam int unsigned EU_CTL_LEN = expipe_pkg::FPU_CTL_LEN
) (
  // Clock, reset, and flush
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // Selective recovery and block association
  input logic                              block_mode_i,
  input bb_idx_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_block_i,
  input logic    [Len5Cfg.BB_DEPTH-1:0]    kill_i,
  input logic                              merge_i,
  input bb_idx_t                           absorbed_i,
  input bb_idx_t                           survivor_i,

  // Issue stage
  input logic [Len5Cfg.ISSUE_WIDTH-1:0] issue_valid_i,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0] issue_ready_o,
  input expipe_pkg::fpu_ctl_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_eu_ctl_i,
  input logic [Len5Cfg.ISSUE_WIDTH-1:0][csr_pkg::FCSR_FRM_LEN-1:0] issue_frm_i,
  input op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_rs1_i,
  input op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_rs2_i,
  input op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_rs3_i,
  input rob_idx_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_dest_rob_idx_i,

  // CSR frm
  input logic [csr_pkg::FCSR_FRM_LEN-1:0] csr_frm_i,
  // CDB
  input  logic      [Len5Cfg.CDB_PORTS-1:0] cdb_ready_i,
  output logic      [Len5Cfg.CDB_PORTS-1:0] cdb_valid_o,
  output cdb_data_t [Len5Cfg.CDB_PORTS-1:0] cdb_data_o,
  input  logic      [Len5Cfg.NUM_CDB-1:0]   cdb_valid_i,
  input  cdb_data_t [Len5Cfg.NUM_CDB-1:0]   cdb_data_i
);

  import len5_pkg::*;
  import expipe_pkg::*;
  import len5_config_pkg::*;

  // FPU handshaking
  logic                  [NUM_UNITS-1:0]                            rs_fpu_valid;
  logic                  [NUM_UNITS-1:0]                            rs_fpu_ready;
  logic                  [NUM_UNITS-1:0]                            fpu_rs_valid;
  logic                  [NUM_UNITS-1:0]                            fpu_rs_ready;

  // Data from/to the execution unit
  rs_idx_t               [NUM_UNITS-1:0]                            rs_fpu_idx;
  logic                  [NUM_UNITS-1:0][           EU_CTL_LEN-1:0] rs_fpu_ctl;
  logic                  [NUM_UNITS-1:0][csr_pkg::FCSR_FRM_LEN-1:0] rs_fpu_rm;
  logic                  [NUM_UNITS-1:0][csr_pkg::FCSR_FRM_LEN-1:0] fpu_rm;
  logic                  [NUM_UNITS-1:0][                 XLEN-1:0] rs_fpu_rs1_value;
  logic                  [NUM_UNITS-1:0][                 XLEN-1:0] rs_fpu_rs2_value;
  logic                  [NUM_UNITS-1:0][                 XLEN-1:0] rs_fpu_rs3_value;
  rs_idx_t               [NUM_UNITS-1:0]                            fpu_rs_idx;
  logic                  [NUM_UNITS-1:0][                 XLEN-1:0] fpu_rs_result;
  logic                  [NUM_UNITS-1:0]                            fpu_rs_except_raised;
  except_code_t          [NUM_UNITS-1:0]                            fpu_rs_except_code;
  csr_pkg::fcsr_fflags_t [NUM_UNITS-1:0]                            fpu_rs_flags;

  // DIV reservation station
  // -----------------------
  arith_rs_fpu #(
    .Len5Cfg(Len5Cfg)
  ) u_fpu_rs (
    .clk_i               (clk_i),
    .rst_ni              (rst_ni),
    .flush_i             (flush_i),
    .block_mode_i        (block_mode_i),
    .issue_block_i       (issue_block_i),
    .kill_i              (kill_i),
    .merge_i             (merge_i),
    .absorbed_i          (absorbed_i),
    .survivor_i          (survivor_i),
    .issue_valid_i       (issue_valid_i),
    .issue_ready_o       (issue_ready_o),
    .issue_eu_ctl_i      (issue_eu_ctl_i),
    .issue_frm_i         (issue_frm_i),
    .issue_rs1_i         (issue_rs1_i),
    .issue_rs2_i         (issue_rs2_i),
    .issue_rs3_i         (issue_rs3_i),
    .issue_dest_rob_idx_i(issue_dest_rob_idx_i),
    .cdb_ready_i         (cdb_ready_i),
    .cdb_valid_i         (cdb_valid_i),
    .cdb_valid_o         (cdb_valid_o),
    .cdb_data_i          (cdb_data_i),
    .cdb_data_o          (cdb_data_o),
    .eu_ready_i          (fpu_rs_ready),
    .eu_valid_i          (fpu_rs_valid),
    .eu_valid_o          (rs_fpu_valid),
    .eu_ready_o          (rs_fpu_ready),
    .eu_rs_idx_i         (fpu_rs_idx),
    .eu_result_i         (fpu_rs_result),
    .eu_except_raised_i  (fpu_rs_except_raised),
    .eu_except_code_i    (fpu_rs_except_code),
    .eu_fflags_i         (fpu_rs_flags),
    .eu_ctl_o            (rs_fpu_ctl),
    .eu_frm_o            (rs_fpu_rm),
    .eu_rs1_o            (rs_fpu_rs1_value),
    .eu_rs2_o            (rs_fpu_rs2_value),
    .eu_rs3_o            (rs_fpu_rs3_value),
    .eu_rs_idx_o         (rs_fpu_idx)
  );

  // Resolve the rounding mode for the currently selected instruction.
  for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_rounding_mode
    assign fpu_rm[u] = rs_fpu_rm[u] == '1 ? csr_frm_i : rs_fpu_rm[u];
  end

  // FPU wrapper
  for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_fpu_wrapper
    fpu_wrapper #(
      .Len5Cfg(Len5Cfg)
    ) u_fpu_wrapper (
      .clk_i          (clk_i),
      .rst_ni         (rst_ni),
      .flush_i        (flush_i),
      .valid_i        (rs_fpu_valid[u]),
      .ready_i        (rs_fpu_ready[u]),
      .ready_o        (fpu_rs_ready[u]),
      .valid_o        (fpu_rs_valid[u]),
      .ctl_i          (rs_fpu_ctl[u]),
      .rm_i           (fpu_rm[u]),
      .rs_idx_i       (rs_fpu_idx[u]),
      .rs1_value_i    (rs_fpu_rs1_value[u]),
      .rs2_value_i    (rs_fpu_rs2_value[u]),
      .rs3_value_i    (rs_fpu_rs3_value[u]),
      .rs_idx_o       (fpu_rs_idx[u]),
      .result_o       (fpu_rs_result[u]),
      .except_raised_o(fpu_rs_except_raised[u]),
      .except_code_o  (fpu_rs_except_code[u]),
      .fflags_o       (fpu_rs_flags[u])
    );
  end

endmodule
