`include "len5_typedef.svh"
// Copyright 2022 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License. You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//

module fetch_mem_if #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  parameter bit L1Enabled = 1'b0,
  parameter bit BypassAnswer = Len5Cfg.FETCH_ANS_SPILL_SKIP,
  // Raw bus exercisers supply a byte address and independent lane enables.
  parameter bit RawRequests = 1'b0,
  localparam int unsigned Width = Len5Cfg.LEN5_MULTIPLE_ISSUES,
  localparam int unsigned RequestBits = RawRequests ? len5_pkg::XLEN + Width : $bits(fetch_pkg::aligned_pc_t),
  localparam type request_t = logic [RequestBits-1:0],
  localparam type targets_t = `LEN5_FETCH_TARGETS_T(Len5Cfg),
  localparam type steering_t = `LEN5_FETCH_STEERING_T(Len5Cfg, targets_t),
  localparam type l1_way_t = `LEN5_L1_WAY_T(Len5Cfg),
  localparam type mem_if_ans_reg_t = `LEN5_MEM_IF_ANS_REG_T(Len5Cfg, steering_t),
  localparam int unsigned MAX_MEM_OUTSTANDING_REQUESTS = Len5Cfg.FETCH_MEMIF_FIFO_DEPTH,
  localparam bit DRAIN_ON_FLUSH = Len5Cfg.FETCH_MEM_DRAIN_ON_FLUSH
) (
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,
  input logic discard_younger_i,
  input logic delayed_valid_i,
  input steering_t steering_i,
  input logic hold_prediction_i,
  output logic head_reply_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] delayed_snapshot_valid_i,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][1:0] delayed_counter_i,
  input l1_way_t delayed_way_i,

  // Fetch unit (BPU and PC generator)
  input logic fetch_valid_i,
  output logic fetch_ready_o,
  input request_t fetch_request_i,

  // Issue stage
  output logic issue_valid_o,
  input logic issue_ready_i,
  output mem_if_ans_reg_t issue_bundle_o,

  // Memory
  input logic instr_valid_i,
  input logic instr_ready_i,
  output logic instr_ready_o,
  output logic instr_valid_o,
  output logic instr_we_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][len5_pkg::ILEN-1:0] instr_rdata_i,
  output logic [len5_pkg::XLEN-1:0] instr_addr_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_raised_i,
  input len5_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_code_i
);

  import len5_pkg::ILEN;
  import len5_config_pkg::*;

  localparam int unsigned SlotBits = $clog2(Width);
  localparam int unsigned BundleBits = SlotBits + len5_pkg::ILEN_BIT_SUFF;
  localparam int unsigned MetadataBits = RequestBits + (L1Enabled ? 0 : $bits(steering_t));

  typedef logic [MetadataBits-1:0] fetch_metadata_t;

  typedef struct packed {
    logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][ILEN-1:0] instr;
    logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_raised;
    len5_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_code;
  } fetch_result_t;

  typedef struct packed {
    steering_t steering;
    logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] snapshot_valid;
    logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][1:0] counter;
    l1_way_t way;
  } bundle_prediction_t;

  bundle_prediction_t response_prediction, delayed_prediction;
  fetch_metadata_t fetch_metadata, request_metadata, response_metadata;
  fetch_result_t memory_result, response_result;
  mem_if_ans_reg_t ans_reg_in, ans_reg_out;
  logic response_valid, response_ready;

  // -------------
  // FETCH REQUEST
  // -------------

  // Prediction metadata
  // -------------------
  assign delayed_prediction.steering = steering_i;
  assign delayed_prediction.snapshot_valid = delayed_snapshot_valid_i;
  assign delayed_prediction.counter = delayed_counter_i;
  assign delayed_prediction.way = delayed_way_i;

  // Without L1 the request carries steering. With L1 the reply supplies it.
  if (L1Enabled) begin : gen_delayed_steering
    assign fetch_metadata      = fetch_request_i;
    assign ans_reg_in.steering = response_prediction.steering;
  end else begin : gen_launch_steering
    assign fetch_metadata      = {steering_i, fetch_request_i};
    assign ans_reg_in.steering = response_metadata[RequestBits+:$bits(steering_t)];
  end

  // Fetch address and active slots
  // ------------------------------
  if (RawRequests) begin : gen_raw_request
    assign instr_addr_o = request_metadata[len5_pkg::XLEN-1:0];
    assign ans_reg_in.bundle_pc = response_metadata[len5_pkg::XLEN-1:0];
    assign ans_reg_in.valid_instr = response_metadata[len5_pkg::XLEN+:Width];
  end else begin : gen_bundle_request
    // The low word-address bits select the first active instruction in the bundle.
    assign instr_addr_o = {request_metadata[RequestBits-1:SlotBits], {BundleBits{1'b0}}};
    assign ans_reg_in.bundle_pc = {response_metadata[RequestBits-1:SlotBits], {BundleBits{1'b0}}};
    assign ans_reg_in.valid_instr[Width-1] = 1'b1;

    for (genvar i = 0; i < Width-1; i++) begin : gen_active
      assign ans_reg_in.valid_instr[i] = response_metadata[SlotBits-1:0] <= SlotBits'(i);
    end
  end

  // --------------
  // FETCH PIPELINE
  // --------------

  // Request queue
  // -------------
  assign memory_result.instr = instr_rdata_i;
  assign memory_result.except_raised = instr_except_raised_i;
  assign memory_result.except_code = instr_except_code_i;

  fetch_request_queue #(
    .REQUEST_T        (fetch_metadata_t),
    .RESULT_T         (fetch_result_t),
    .PREDICTION_T     (bundle_prediction_t),
    .Depth            (MAX_MEM_OUTSTANDING_REQUESTS),
    .BypassSend       (Len5Cfg.FETCH_REQ_SPILL_SKIP),
    .DrainOnFlush     (DRAIN_ON_FLUSH),
    .WaitForPrediction(L1Enabled)
  ) u_response_queue (
    .clk_i              (clk_i),
    .rst_ni             (rst_ni),
    .flush_i            (flush_i),
    .discard_younger_i  (discard_younger_i),
    .launch_valid_i     (fetch_valid_i),
    .launch_ready_o     (fetch_ready_o),
    .launch_request_i   (fetch_metadata),
    .request_valid_o    (instr_valid_o),
    .request_ready_i    (instr_ready_i),
    .request_o          (request_metadata),
    .result_valid_i     (instr_valid_i),
    .result_ready_o     (instr_ready_o),
    .result_i           (memory_result),
    .prediction_valid_i (delayed_valid_i),
    .prediction_i       (delayed_prediction),
    .head_reply_o       (head_reply_o),
    .hold_prediction_i  (hold_prediction_i),
    .bundle_valid_o     (response_valid),
    .bundle_ready_i     (response_ready),
    .bundle_request_o   (response_metadata),
    .bundle_result_o    (response_result),
    .bundle_prediction_o(response_prediction)
  );

  // Response spill register
  // -----------------------
  assign ans_reg_in.instr         = response_result.instr;
  assign ans_reg_in.l1_saved_valid = response_prediction.snapshot_valid;
  assign ans_reg_in.l1_saved_counter = response_prediction.counter;
  assign ans_reg_in.l1_saved_way = response_prediction.way;
  assign ans_reg_in.except_raised = response_result.except_raised;
  assign ans_reg_in.except_code   = response_result.except_code;

  // Keep the elastic answer boundary for frontend backpressure.
  spill_cell_flush #(
    .DATA_T(mem_if_ans_reg_t),
    .SKIP  (BypassAnswer)
  ) u_ans_reg (
    .clk_i  (clk_i),
    .rst_ni (rst_ni),
    .flush_i(flush_i || discard_younger_i),
    .valid_i(response_valid),
    .ready_i(issue_ready_i),
    .valid_o(issue_valid_o),
    .ready_o(response_ready),
    .data_i (ans_reg_in),
    .data_o (ans_reg_out)
  );

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Memory outputs
  // --------------
  // Only read from mem
  assign instr_we_o   = 1'b0;

  logic unused_request_metadata;

  assign unused_request_metadata = ^request_metadata;
  assign issue_bundle_o = ans_reg_out;
endmodule
