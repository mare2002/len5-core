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
// File: fetch_pkg.sv
// Author: Michele Caon
// Date: 04/08/2022

`ifndef FETCH_PKG_SVH_
`define FETCH_PKG_SVH_

package fetch_pkg;

  import len5_pkg::XLEN;
  import len5_pkg::ILEN;
  import len5_pkg::except_code_t;
  export len5_pkg::except_code_t;

  // ----------
  // DATA TYPES
  // ----------

  // Control flow types
  // ------------------
  typedef enum logic [1:0] {
    CF_NONE,
    CF_BRANCH,
    CF_JAL,
    CF_JALR
  } cfi_kind_t;

  typedef enum logic [1:0] {
    BTQ_BRANCH,
    BTQ_LOCAL_JUMP,
    BTQ_FAR_JAL,
    BTQ_FAR_JALR
  } btq_class_t;

  typedef enum logic [1:0] {
    RAS_NONE     = 2'b00,
    RAS_PUSH     = 2'b01,
    RAS_POP      = 2'b10,
    RAS_POP_PUSH = 2'b11
  } ras_action_t;

  // Target training and prediction
  // ------------------------------
  typedef struct packed {
    logic valid;
    cfi_kind_t kind;
    logic [XLEN-1:0] pc;
    logic taken;
    logic [XLEN-1:0] target;
  } target_training_t;

  typedef logic [XLEN-len5_pkg::ILEN_BIT_SUFF-1:0] aligned_pc_t;
  typedef logic [len5_config_pkg::BP_TARGET_OFFSET_BITS-len5_pkg::ILEN_BIT_SUFF-1:0] short_offset_t;

  typedef struct packed {
    logic valid;
    cfi_kind_t kind;
    logic [XLEN-1:0] pc;
    logic taken;
    logic aligned;
    logic short_fit;
    short_offset_t offset;
    aligned_pc_t absolute_target;
  } compact_training_t;

  typedef enum logic [1:0] {
    FIRST_SHORT_ALT_FULL, FIRST_FULL_ALT_SHORT, FIRST_SHORT_ALT_SHORT, FIRST_FULL_NO_ALT
  } target_format_t;

  typedef struct packed {
    logic hit;
    logic taken;
    cfi_kind_t kind;
    short_offset_t offset;
  } short_prediction_t;

  // --------------------
  // DIRECTION PREDICTION
  // --------------------

  // Direction counters and selectors
  // --------------------------------
  // BPU G-share predictor counter values and initial value
  typedef enum logic [1:0] {  // 2-bit counter
    SNT,  // strong not-taken
    WNT,  // weak not-taken
    WT,   // weak taken
    ST    // strong taken
  } c2b_t;

  // instruction selector enums
  typedef enum logic [1:0] {
    current_pc = 'h0,
    prev_pc = 'h1,
    line_pc = 'h2
  } pc_src_t;
  typedef enum logic [1:0] {
    cache_out = 'h0,
    line_reg  = 'h1,
    line_bak  = 'h2
  } line_src_t;

  // Prediction and resolution
  // -------------------------
  typedef struct packed {
    logic [XLEN-1:0] pc;
    logic            hit;
    logic [XLEN-1:0] target;
    logic            taken;
  } prediction_t;

  // resolution structure
  typedef struct packed {
    logic [XLEN-1:0] pc;
    logic            mispredict;
    logic            taken;
    logic [XLEN-1:0] target;
  } resolution_t;

  // ----------
  // PARAMETERS
  // ----------
  // Low instruction address bits omitted from the table index
  localparam int unsigned OFFSET = $clog2(ILEN / 8);

endpackage

`endif  /* FETCH_PKG_SVH_ */

