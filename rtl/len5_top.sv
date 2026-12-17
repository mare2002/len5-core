`include "len5_typedef.svh"
// Copyright (c) 2026 EPFL.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: len5_top.sv
// Author(s):
//   Michele Caon <michele.caon@epfl.ch>
//   Marko Spremic <marko.spremic@epfl.ch>
// Date: 04/11/2026
// Description: LEN5 top-level module

module len5_top #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG
) (
  // Clock and reset
  input logic clk_i,
  input logic rst_ni,

  output logic mem_flush_o,

  // ----------------------------
  // INSTRUCTION MEMORY INTERFACE
  // ----------------------------
  output logic instr_req_o,
  input logic instr_gnt_i,
  input logic instr_rvalid_i,
  output logic instr_rready_o,
  output logic instr_we_o,
  output logic [len5_pkg::XLEN-1:0] instr_addr_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][len5_pkg::ILEN-1:0] instr_rdata_i,
  // manca instr_be_o perchè è sempre LWORD
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_raised_i,
  input len5_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_code_i,

  // ---------------------
  // DATA MEMORY INTERFACE
  // ---------------------

  // Load interface
  // --------------
  // Invalidate speculative loads when the backend reuses its load-buffer tags.
  output logic                                              data_load_flush_o,
  output logic                                              data_load_req_o,
  input  logic                                              data_load_gnt_i,
  input  logic                                              data_load_rvalid_i,
  output logic                                              data_load_rready_o,
  output logic                                              data_load_we_o,
  output logic                   [      len5_pkg::XLEN-1:0] data_load_addr_o,
  output logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] data_load_tag_o,
  output logic                   [                     7:0] data_load_be_o,
  input  logic                   [      len5_pkg::XLEN-1:0] data_load_rdata_i,
  input  logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] data_load_tag_i,
  input  logic                                              data_load_except_raised_i,
  input  len5_pkg::except_code_t                            data_load_except_code_i,

  // Store interface
  // ---------------
  output logic                                              data_store_req_o,
  input  logic                                              data_store_gnt_i,
  input  logic                                              data_store_rvalid_i,
  output logic                                              data_store_rready_o,
  output logic                                              data_store_we_o,
  output logic                   [      len5_pkg::XLEN-1:0] data_store_addr_o,
  output logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] data_store_tag_o,
  output logic                   [                     7:0] data_store_be_o,
  output logic                   [      len5_pkg::XLEN-1:0] data_store_wdata_o,
  input  logic                   [Len5Cfg.BUFF_IDX_LEN-1:0] data_store_tag_i,
  input  logic                                              data_store_except_raised_i,
  input  len5_pkg::except_code_t                            data_store_except_code_i,

  // Interrupt inputs ---> TODO: implement
  input  logic [31:0] irq_i,      // CLINT interrupts + CLINT extension interrupts
  output logic        irq_ack_o,  //
  output logic [ 4:0] irq_id_o,

  // CPU Control Signals ---> TODO: implement
  input  logic fetch_enable_i,
  output logic core_sleep_o
);

  import len5_pkg::*;
  import memory_pkg::*;
  import fetch_pkg::*;
  import csr_pkg::csr_priv_t;

  if (!len5_config_pkg::check_build(Len5Cfg)) begin : gen_invalid_configuration
    $fatal(1, "Invalid LEN5 configuration");
  end

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  // Frontend <--> backend
  // ---------------------
  typedef `LEN5_RAS_CHECKPOINT_T(Len5Cfg) ras_checkpoint_t;
  typedef `LEN5_BP_META_T(Len5Cfg) bp_meta_t;

  logic                                                      fe_be_valid;
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0]           fe_be_valid_instr;
  logic                                                      be_fe_ready;
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][ILEN-1:0] fe_be_instr;
  `LEN5_FETCH_PRED_T(Len5Cfg) fe_be_pred;
  `LEN5_CFI_ID_T(Len5Cfg) fe_be_cfi_base, be_fe_cfi_cut;
  logic                         be_fe_cfi_restart;
  fetch_pkg::compact_training_t target_train;
  logic l1_train_valid, bp_dir_train_valid, bp_dir_train_ready;
  ras_checkpoint_t fe_be_ras_checkpoint, restore_ras_checkpoint;
  `LEN5_CFI_ID_T(Len5Cfg) safe_frontier;
  bp_meta_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fe_be_bp_meta;
  bp_meta_t                                    bp_train_meta;
  `LEN5_BP_PTR_T(Len5Cfg) restore_history_ptr, fe_history_ptr, bp_train_history_ptr;
  `LEN5_BP_RESOLVE_T(Len5Cfg) history_resolve;
  logic         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0]           fe_be_except_raised;
  except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0]           fe_be_except_code;
  logic                                                      be_fe_mis_flush;
  logic                                                      be_fe_except_flush;
  logic                                                      unused_be_fe_bpu_valid;
  logic                                                      be_fe_pcgen_valid;
  resolution_t                                               be_fe_res;
  logic                                                      unused_be_fe_call_confirm;
  logic                                                      unused_be_fe_ret_confirm;
  logic         [                        ALEN-1:0]           unused_be_fe_link_addr;
  logic                                                      be_fe_except_raised;
  logic         [                        XLEN-1:0]           be_fe_except_pc;
  logic                                                      fe_be_bu_pcgen_ready;

  // ------------------
  // PROCESSOR PIPELINE
  // ------------------

  // Frontend
  // --------
  fetch_stage #(
    .Len5Cfg(Len5Cfg)
  ) u_fetch_stage (
    .clk_i                   (clk_i),
    .rst_ni                  (rst_ni),
    .flush_i                 (be_fe_mis_flush | be_fe_except_flush),
    .instr_valid_i           (instr_rvalid_i),
    .instr_ready_i           (instr_gnt_i),
    .instr_ready_o           (instr_rready_o),
    .instr_valid_o           (instr_req_o),
    .instr_we_o              (instr_we_o),
    .instr_rdata_i           (instr_rdata_i),
    .instr_addr_o            (instr_addr_o),
    .instr_except_raised_i   (instr_except_raised_i),
    .instr_except_code_i     (instr_except_code_i),
    .issue_ready_i           (be_fe_ready),
    .issue_valid_o           (fe_be_valid),
    .issue_valid_instr_o     (fe_be_valid_instr),
    .issue_instr_o           (fe_be_instr),
    .issue_pred_o            (fe_be_pred),
    .issue_ras_checkpoint_o  (fe_be_ras_checkpoint),
    .restore_ras_checkpoint_i(restore_ras_checkpoint),
    .safe_frontier_i         (safe_frontier),
    .issue_bp_meta_o         (fe_be_bp_meta),
    .bp_train_meta_i         (bp_train_meta),
    .bp_dir_train_valid_i    (bp_dir_train_valid),
    .bp_dir_train_ready_o    (bp_dir_train_ready),
    .restore_history_ptr_i   (restore_history_ptr),
    .history_resolve_i       (history_resolve),
    .bp_train_history_ptr_i  (bp_train_history_ptr),
    .issue_history_ptr_o     (fe_history_ptr),
    .issue_cfi_base_o        (fe_be_cfi_base),
    .cfi_restart_i           (be_fe_cfi_restart),
    .cfi_cut_i               (be_fe_cfi_cut),
    .target_train_i          (target_train),
    .l1_train_valid_i        (l1_train_valid),
    .issue_except_raised_o   (fe_be_except_raised),
    .issue_except_code_o     (fe_be_except_code),
    .bu_pcgen_ready_o        (fe_be_bu_pcgen_ready),
    .bu_pcgen_valid_i        (be_fe_pcgen_valid),
    .bu_res_i                (be_fe_res),
    .comm_except_raised_i    (be_fe_except_raised),
    .comm_except_pc_i        (be_fe_except_pc)
  );

  // Backend
  // -------
  backend #(
    .Len5Cfg(Len5Cfg)
  ) u_backend (
    .mem_load_flush_o(data_load_flush_o),
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),

    .fetch_valid_i                 (fe_be_valid),
    .fetch_ready_o                 (be_fe_ready),
    .fetch_valid_instr_i           (fe_be_valid_instr),
    .fetch_instr_i                 (fe_be_instr),
    .fetch_pred_i                  (fe_be_pred),
    .fetch_ras_checkpoint_i        (fe_be_ras_checkpoint),
    .fetch_restore_ras_checkpoint_o(restore_ras_checkpoint),
    .fetch_safe_frontier_o         (safe_frontier),
    .fetch_bp_meta_i               (fe_be_bp_meta),
    .bp_train_meta_o               (bp_train_meta),
    .bp_dir_train_valid_o          (bp_dir_train_valid),
    .bp_dir_train_ready_i          (bp_dir_train_ready),
    .fetch_restore_history_ptr_o   (restore_history_ptr),
    .fetch_history_resolve_o       (history_resolve),
    .bp_train_history_ptr_o        (bp_train_history_ptr),
    .fetch_history_ptr_i           (fe_history_ptr),
    .fetch_cfi_base_i              (fe_be_cfi_base),
    .fetch_cfi_restart_o           (be_fe_cfi_restart),
    .fetch_cfi_cut_o               (be_fe_cfi_cut),
    .target_train_o                (target_train),
    .l1_train_valid_o              (l1_train_valid),
    .fetch_except_raised_i         (fe_be_except_raised),
    .fetch_except_code_i           (fe_be_except_code),
    .fetch_pcgen_ready_i           (fe_be_bu_pcgen_ready),
    .fetch_bpu_valid_o             (unused_be_fe_bpu_valid),
    .fetch_pcgen_valid_o           (be_fe_pcgen_valid),
    .fetch_mis_flush_o             (be_fe_mis_flush),
    .fetch_except_flush_o          (be_fe_except_flush),
    .fetch_res_o                   (be_fe_res),
    .fetch_call_confirm_o          (unused_be_fe_call_confirm),
    .fetch_ret_confirm_o           (unused_be_fe_ret_confirm),
    .fetch_link_addr_o             (unused_be_fe_link_addr),
    .fetch_except_raised_o         (be_fe_except_raised),
    .fetch_except_pc_o             (be_fe_except_pc),

    .mem_load_valid_o        (data_load_req_o),
    .mem_load_ready_i        (data_load_gnt_i),
    .mem_load_valid_i        (data_load_rvalid_i),
    .mem_load_ready_o        (data_load_rready_o),
    .mem_load_we_o           (data_load_we_o),
    .mem_load_addr_o         (data_load_addr_o),
    .mem_load_be_o           (data_load_be_o),
    .mem_load_tag_o          (data_load_tag_o),
    .mem_load_rdata_i        (data_load_rdata_i),
    .mem_load_tag_i          (data_load_tag_i),
    .mem_load_except_raised_i(data_load_except_raised_i),
    .mem_load_except_code_i  (data_load_except_code_i),

    .mem_store_valid_o        (data_store_req_o),
    .mem_store_ready_i        (data_store_gnt_i),
    .mem_store_valid_i        (data_store_rvalid_i),
    .mem_store_ready_o        (data_store_rready_o),
    .mem_store_we_o           (data_store_we_o),
    .mem_store_addr_o         (data_store_addr_o),
    .mem_store_be_o           (data_store_be_o),
    .mem_store_wdata_o        (data_store_wdata_o),
    .mem_store_tag_o          (data_store_tag_o),
    .mem_store_tag_i          (data_store_tag_i),
    .mem_store_except_raised_i(data_store_except_raised_i),
    .mem_store_except_code_i  (data_store_except_code_i)
  );

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Memory flush
  // ------------
  // Only the cancel-capable bus receives a blanket flush.
  assign mem_flush_o = !Len5Cfg.FETCH_MEM_DRAIN_ON_FLUSH && (be_fe_mis_flush || be_fe_except_flush);

endmodule
