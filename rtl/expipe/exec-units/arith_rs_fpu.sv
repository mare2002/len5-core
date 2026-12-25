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
// File: arith_rs_fpu.sv
// Author: Flavia Guella
// Date: 27/04/2024

module arith_rs_fpu #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type bb_idx_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam int unsigned DEPTH = Len5Cfg.FPU_RS_DEPTH,
  localparam int unsigned EU_CTL_LEN = expipe_pkg::FPU_CTL_LEN,
  localparam bit RR_ARBITER = Len5Cfg.FPU_RR_ARBITER,
  localparam int unsigned NUM_UNITS = Len5Cfg.FPU_NUM_UNITS > 0 ? Len5Cfg.FPU_NUM_UNITS : 1,
  localparam int unsigned UnitIdxLen = NUM_UNITS > 1 ? $clog2(NUM_UNITS) : 1,
  localparam int unsigned RsIdxLen = DEPTH > 1 ? $clog2(DEPTH) : 1,
  localparam type rs_idx_t = logic [RsIdxLen-1:0]
) (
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

  // Ordered insertion prefix; readiness reports the available free-entry prefix.
  input  logic     [Len5Cfg.ISSUE_WIDTH-1:0]                            issue_valid_i,
  output logic     [Len5Cfg.ISSUE_WIDTH-1:0]                            issue_ready_o,
  input  logic     [Len5Cfg.ISSUE_WIDTH-1:0][           EU_CTL_LEN-1:0] issue_eu_ctl_i,
  input  logic     [Len5Cfg.ISSUE_WIDTH-1:0][csr_pkg::FCSR_FRM_LEN-1:0] issue_frm_i,
  input  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0]                            issue_rs1_i,
  input  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0]                            issue_rs2_i,
  input  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0]                            issue_rs3_i,
  input  rob_idx_t [Len5Cfg.ISSUE_WIDTH-1:0]                            issue_dest_rob_idx_i,

  // CDB
  input  logic      [Len5Cfg.CDB_PORTS-1:0] cdb_ready_i,
  output logic      [Len5Cfg.CDB_PORTS-1:0] cdb_valid_o,
  output cdb_data_t [Len5Cfg.CDB_PORTS-1:0] cdb_data_o,
  input  logic      [Len5Cfg.NUM_CDB-1:0]   cdb_valid_i,
  input  cdb_data_t [Len5Cfg.NUM_CDB-1:0]   cdb_data_i,

  // Execution unit
  input logic [NUM_UNITS-1:0] eu_ready_i,
  input logic [NUM_UNITS-1:0] eu_valid_i,
  output logic [NUM_UNITS-1:0] eu_valid_o,
  output logic [NUM_UNITS-1:0] eu_ready_o,
  input rs_idx_t [NUM_UNITS-1:0] eu_rs_idx_i,
  input logic [NUM_UNITS-1:0][len5_pkg::XLEN-1:0] eu_result_i,
  input logic [NUM_UNITS-1:0] eu_except_raised_i,
  input len5_pkg::except_code_t [NUM_UNITS-1:0] eu_except_code_i,
  input csr_pkg::fcsr_fflags_t [NUM_UNITS-1:0] eu_fflags_i,
  output logic [NUM_UNITS-1:0][EU_CTL_LEN-1:0] eu_ctl_o,
  output logic [NUM_UNITS-1:0][csr_pkg::FCSR_FRM_LEN-1:0] eu_frm_o,  //rounding mode
  output logic [NUM_UNITS-1:0][len5_pkg::XLEN-1:0] eu_rs1_o,
  output logic [NUM_UNITS-1:0][len5_pkg::XLEN-1:0] eu_rs2_o,
  output logic [NUM_UNITS-1:0][len5_pkg::XLEN-1:0] eu_rs3_o,
  output rs_idx_t [NUM_UNITS-1:0] eu_rs_idx_o
);

  // Allocation buffering does not change reservation-station scheduling.
  localparam int unsigned IssueWidth = Len5Cfg.FPU_ISSUE_WIDTH;
  logic     [Len5Cfg.ISSUE_WIDTH-1:0]                            fifo_valid;
  logic     [Len5Cfg.ISSUE_WIDTH-1:0]                            alloc_ready;
  logic     [Len5Cfg.ISSUE_WIDTH-1:0][           EU_CTL_LEN-1:0] alloc_eu_ctl;
  logic     [Len5Cfg.ISSUE_WIDTH-1:0][csr_pkg::FCSR_FRM_LEN-1:0] alloc_frm;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0]                            alloc_rs1;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0]                            alloc_rs2;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0]                            alloc_rs3;
  rob_idx_t [Len5Cfg.ISSUE_WIDTH-1:0]                            alloc_dest_rob_idx;
  typedef struct packed {
    logic [EU_CTL_LEN-1:0]            issue_eu_ctl;
    logic [csr_pkg::FCSR_FRM_LEN-1:0] issue_frm;
    rob_idx_t                         issue_dest_rob_idx;
  } alloc_payload_t;
  bb_idx_t [IssueWidth-1:0] alloc_block;
  alloc_payload_t [IssueWidth-1:0] fifo_payload_in, fifo_payload_out;
  op_data_t [IssueWidth-1:0][3-1:0] fifo_operands_in, fifo_operands_out;

  for (genvar k = 0; k < IssueWidth; k++) begin : gen_fifo_payload
    assign fifo_payload_in[k].issue_eu_ctl       = issue_eu_ctl_i[k];
    assign alloc_eu_ctl[k]                       = fifo_payload_out[k].issue_eu_ctl;
    assign fifo_payload_in[k].issue_frm          = issue_frm_i[k];
    assign alloc_frm[k]                          = fifo_payload_out[k].issue_frm;
    assign fifo_payload_in[k].issue_dest_rob_idx = issue_dest_rob_idx_i[k];
    assign alloc_dest_rob_idx[k]                 = fifo_payload_out[k].issue_dest_rob_idx;
    assign fifo_operands_in[k][0]                = issue_rs1_i[k];
    assign alloc_rs1[k]                          = fifo_operands_out[k][0];
    assign fifo_operands_in[k][1]                = issue_rs2_i[k];
    assign alloc_rs2[k]                          = fifo_operands_out[k][1];
    assign fifo_operands_in[k][2]                = issue_rs3_i[k];
    assign alloc_rs3[k]                          = fifo_operands_out[k][2];
  end

  for (genvar k = IssueWidth; k < Len5Cfg.ISSUE_WIDTH; k++) begin : gen_unused_allocation
    logic unused_inputs;

    assign unused_inputs = ^{issue_block_i[k], issue_dest_rob_idx_i[k], issue_eu_ctl_i[k], issue_frm_i[k],
                             issue_rs1_i[k], issue_rs2_i[k], issue_rs3_i[k], issue_valid_i[k]};
    assign fifo_valid[k] = '0;
    assign issue_ready_o[k] = '0;
    assign alloc_eu_ctl[k] = '0;
    assign alloc_frm[k] = '0;
    assign alloc_dest_rob_idx[k] = '0;
    assign alloc_rs1[k] = '0;
    assign alloc_rs2[k] = '0;
    assign alloc_rs3[k] = '0;
  end

  rs_alloc_fifo #(
    .Len5Cfg(Len5Cfg),
    .EU     (expipe_pkg::EU_FPU)
  ) u_alloc_fifo (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .flush_i     (flush_i),
    .block_mode_i(block_mode_i),
    .kill_i      (kill_i),
    .merge_i     (merge_i),
    .absorbed_i  (absorbed_i),
    .survivor_i  (survivor_i),
    .block_i     (issue_block_i[IssueWidth-1:0]),
    .block_o     (alloc_block),
    .cdb_valid_i (cdb_valid_i),
    .cdb_data_i  (cdb_data_i),
    .valid_i     (issue_valid_i[IssueWidth-1:0]),
    .ready_o     (issue_ready_o[IssueWidth-1:0]),
    .valid_o     (fifo_valid[IssueWidth-1:0]),
    .ready_i     (alloc_ready[IssueWidth-1:0]),
    .payload_i   (fifo_payload_in),
    .payload_o   (fifo_payload_out),
    .operands_i  (fifo_operands_in),
    .operands_o  (fifo_operands_out)
  );

  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;

  // DATA TYPES
  // ----------
  // Generic arithmetic reservation station content
  typedef struct packed {
    logic [EU_CTL_LEN-1:0] eu_ctl;  // Control signals for the EU
    logic [csr_pkg::FCSR_FRM_LEN-1:0] frm_value;  // Rounding mode signal for the EU
    rob_idx_t rs1_rob_idx;  // The entry of the rob that will contain the required operand.
    logic [XLEN-1:0] rs1_value;  // First operand until execution completes, then result
    rob_idx_t rs2_rob_idx;  // The entry of the rob that will contain the required operand.
    logic [XLEN-1:0] rs2_value;  // Second operand, then the result group
    rob_idx_t rs3_rob_idx;  // The entry of the rob that will contain the required operand.
    logic [XLEN-1:0] rs3_value;  // The value of the third operand
    rob_idx_t dest_rob_idx;  // The entry of the ROB where the result will be stored
    logic except_raised;
    except_code_t except_code;
    csr_pkg::fcsr_fflags_t fflags;
  } arith_rs_data_t;

  // TODO: rewrite control of rs to handle three operands ops.
  // Arithmetic unit state
  typedef enum logic [3:0] {
    ARITH_S_EMPTY,          // empty
    ARITH_S_RS1_PENDING,    // waiting for rs1 forwarding, rs2-3 ready
    ARITH_S_RS2_PENDING,    // waiting for rs2 forwarding, rs1-3 ready
    ARITH_S_RS3_PENDING,    // waiting for rs3 forwarding, rs1-2 ready
    ARITH_S_RS12_PENDING,   // waiting for rs1 and rs2 forwarding
    ARITH_S_RS13_PENDING,   // waiting for rs1 and rs3 forwarding
    ARITH_S_RS23_PENDING,   // waiting for rs2 and rs3 forwarding
    ARITH_S_RS123_PENDING,  // waiting for rs1, rs2 and rs3 forwarding
    ARITH_S_EX_REQ,         // requesting execution to execution unit
    ARITH_S_EX_WAIT,        // waiting for the execution result
    ARITH_S_COMPLETED,      // ready to write the result on the CDB
    ARITH_S_DISCARD,       // consume a killed operation's late response
    ARITH_S_HALT           // for debug
  } arith_state_t;

  // Arithmetic unit operations
  typedef enum logic [3:0] {
    ARITH_OP_NONE,
    ARITH_OP_INSERT,
    ARITH_OP_SAVE_RS123,  // save rs1, rs2, rs3 values from CDB or EU
    ARITH_OP_SAVE_RS12,
    ARITH_OP_SAVE_RS13,
    ARITH_OP_SAVE_RS23,   //TODO: check if 123 requred
    ARITH_OP_SAVE_RS1,
    ARITH_OP_SAVE_RS2,
    ARITH_OP_SAVE_RS3,
    ARITH_OP_SAVE_RES
  } arith_op_t;

  // INTERNAL SIGNALS
  // ----------------
  // Result output connections
  localparam cdb_source_t Station = CDB_FPU;
  localparam int unsigned ResultPolicy = Len5Cfg.FPU_RESULT_POLICY;
  localparam logic [7:0] Outputs = Len5Cfg.CDB_OUTPUTS[Station];
  localparam int unsigned Groups = |Outputs ? $countones(Outputs) : 1;
  localparam int unsigned GroupBits = Groups > 1 ? $clog2(Groups) : 1;

  logic    [NUM_UNITS-1:0][GroupBits-1:0] unit_group;
  logic    [DEPTH-1:0][GroupBits-1:0]     result_group;
  rs_idx_t [Len5Cfg.CDB_PORTS-1:0]        cdb_idx;

  logic [NUM_UNITS-1:0][RsIdxLen-1:0] ex_idx;
  logic [NUM_UNITS-1:0]               ex_valid;
  logic [NUM_UNITS-1:0] selected_valid, selected_accepted;
  logic [          NUM_UNITS-1:0][RsIdxLen-1:0] selected_idx;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][RsIdxLen-1:0] new_idx;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] alloc_valid, issue_accept;
  logic [DEPTH-1:0][           EU_CTL_LEN-1:0] insert_eu_ctl;
  logic [DEPTH-1:0][csr_pkg::FCSR_FRM_LEN-1:0] insert_frm;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_rs1_fwd, issue_rs2_fwd, issue_rs3_fwd;
  op_data_t [DEPTH-1:0] insert_rs1;
  op_data_t [DEPTH-1:0] insert_rs2;
  op_data_t [DEPTH-1:0] insert_rs3;
  rob_idx_t [DEPTH-1:0] insert_dest_rob_idx;
  logic [DEPTH-1:0] empty, ready_ex, ready_cdb, killed;
  bb_idx_t [DEPTH-1:0] insert_block;

  // Arithmetic reservation station data
  arith_rs_data_t [DEPTH-1:0] data;
  arith_state_t [DEPTH-1:0] curr_state, next_state;

  // Reservation station control
  logic [DEPTH-1:0] insert;
  logic [DEPTH-1:0] remove;
  logic [NUM_UNITS-1:0] ex_accepted, save_res, completion_valid;
  logic [DEPTH-1:0] dispatched, completed;
  logic     [    DEPTH-1:0][UnitIdxLen-1:0] completion_unit;
  rob_idx_t [NUM_UNITS-1:0]                 completion_rob_idx;
  logic [DEPTH-1:0] fwd_rs1_eu, fwd_rs2_eu, fwd_rs3_eu;
  logic [DEPTH-1:0] fwd_rs1_cdb, fwd_rs2_cdb, fwd_rs3_cdb;
  logic [DEPTH-1:0] fwd_rs1, fwd_rs2, fwd_rs3;
  logic [DEPTH-1:0][UnitIdxLen-1:0] fwd_rs1_unit, fwd_rs2_unit, fwd_rs3_unit;
  arith_op_t [DEPTH-1:0] arith_op;

  // The same slot owns the operation through execution and CDB acceptance.
  // Retagging never changes readiness, captured data or execution state.
  for (genvar i = 0; i < DEPTH; i++) begin : gen_entries
    assign empty[i]     = curr_state[i] == ARITH_S_EMPTY;
    assign ready_ex[i]  = curr_state[i] == ARITH_S_EX_REQ && !killed[i];
    assign ready_cdb[i] = curr_state[i] == ARITH_S_COMPLETED && !killed[i];

    if (Len5Cfg.BB_COMMIT_EN) begin : gen_block_owner
      bb_idx_t block_q;

      assign killed[i] = block_mode_i && !empty[i] && curr_state[i] != ARITH_S_DISCARD && kill_i[block_q];

      always_ff @(posedge clk_i) begin : block_update
        if (insert[i]) begin
          if (merge_i && insert_block[i] == absorbed_i) block_q <= survivor_i;
          else block_q <= insert_block[i];
        end else if (merge_i && block_q == absorbed_i) block_q <= survivor_i;
      end
    end else begin : gen_ordered
      logic unused_block;

      assign unused_block = ^{block_mode_i, kill_i, merge_i, absorbed_i, survivor_i, insert_block[i]};
      assign killed[i]    = 1'b0;
    end
  end

  // -------------------------------------------
  // ARITHMETIC RESERVATION STATION CONTROL UNIT
  // -------------------------------------------

  // Control signals
  for (genvar k = 0; k < Len5Cfg.ISSUE_WIDTH; k++) begin : gen_accept
    assign alloc_ready[k] = k < IssueWidth ? alloc_valid[k] : 1'b0;
    assign issue_accept[k] = fifo_valid[k] && alloc_ready[k];
  end

  // Issue operands already include CDB forwarding; retain any ready value.
  always_comb begin : p_insert_fwd
    issue_rs1_fwd = alloc_rs1;
    issue_rs2_fwd = alloc_rs2;
    issue_rs3_fwd = alloc_rs3;
    foreach (issue_rs1_fwd[k]) begin
      for (int u = 0; u < NUM_UNITS; u++) begin
        if (!alloc_rs1[k].ready && completion_valid[u] && completion_rob_idx[u] == alloc_rs1[k].rob_idx) begin
          issue_rs1_fwd[k].ready = 1'b1;
          issue_rs1_fwd[k].value = eu_result_i[u];
        end
        if (!alloc_rs2[k].ready && completion_valid[u] && completion_rob_idx[u] == alloc_rs2[k].rob_idx) begin
          issue_rs2_fwd[k].ready = 1'b1;
          issue_rs2_fwd[k].value = eu_result_i[u];
        end
        if (!alloc_rs3[k].ready && completion_valid[u] && completion_rob_idx[u] == alloc_rs3[k].rob_idx) begin
          issue_rs3_fwd[k].ready = 1'b1;
          issue_rs3_fwd[k].value = eu_result_i[u];
        end
      end
    end
  end

  always_comb begin : gen_insert
    insert              = '0;
    insert_block        = '0;
    insert_eu_ctl       = '0;
    insert_frm          = '0;
    insert_rs1          = '0;
    insert_rs2          = '0;
    insert_rs3          = '0;
    insert_dest_rob_idx = '0;

    // Unused encoder outputs may repeat a valid entry's index.
    for (int k = 0; k < IssueWidth; k++) begin
      if (alloc_valid[k]) begin
        insert[new_idx[k]]              = issue_accept[k];
        insert_block[new_idx[k]]        = alloc_block[k];
        insert_eu_ctl[new_idx[k]]       = alloc_eu_ctl[k];
        insert_frm[new_idx[k]]          = alloc_frm[k];
        insert_rs1[new_idx[k]]          = issue_rs1_fwd[k];
        insert_rs2[new_idx[k]]          = issue_rs2_fwd[k];
        insert_rs3[new_idx[k]]          = issue_rs3_fwd[k];
        insert_dest_rob_idx[new_idx[k]] = alloc_dest_rob_idx[k];
      end
    end
  end
  assign ex_accepted = eu_valid_o & eu_ready_i;
  assign save_res    = eu_valid_i & eu_ready_o;

  always_comb begin : p_dispatch_demux
    dispatched = '0;
    for (int u = 0; u < NUM_UNITS; u++) begin
      if (ex_accepted[u]) dispatched[ex_idx[u]] = 1'b1;
    end
  end

  // Returned RS indices route all accepted completions, including zero-latency ones.
  always_comb begin : p_completion_demux
    completed          = '0;
    completion_unit    = '0;
    completion_valid   = '0;
    completion_rob_idx = '0;
    for (int u = 0; u < NUM_UNITS; u++) begin
      if (save_res[u]) begin
        completed[eu_rs_idx_i[u]]       = 1'b1;
        completion_unit[eu_rs_idx_i[u]] = UnitIdxLen'(u);
        completion_valid[u]             = !Len5Cfg.BB_COMMIT_EN ||
            (!killed[eu_rs_idx_i[u]] && curr_state[eu_rs_idx_i[u]] != ARITH_S_DISCARD);
        completion_rob_idx[u]           = data[eu_rs_idx_i[u]].dest_rob_idx;
      end
    end
  end

  // Every operand selects its forwarding source independently.
  always_comb begin : p_fwd_rs_eu
    foreach (data[i]) begin
      fwd_rs1_eu[i]   = 1'b0;
      fwd_rs2_eu[i]   = 1'b0;
      fwd_rs3_eu[i]   = 1'b0;
      fwd_rs1_unit[i] = '0;
      fwd_rs2_unit[i] = '0;
      fwd_rs3_unit[i] = '0;
      for (int u = 0; u < NUM_UNITS; u++) begin
        if (completion_valid[u] && completion_rob_idx[u] == data[i].rs1_rob_idx) begin
          fwd_rs1_eu[i]   = 1'b1;
          fwd_rs1_unit[i] = UnitIdxLen'(u);
        end
        if (completion_valid[u] && completion_rob_idx[u] == data[i].rs2_rob_idx) begin
          fwd_rs2_eu[i]   = 1'b1;
          fwd_rs2_unit[i] = UnitIdxLen'(u);
        end
        if (completion_valid[u] && completion_rob_idx[u] == data[i].rs3_rob_idx) begin
          fwd_rs3_eu[i]   = 1'b1;
          fwd_rs3_unit[i] = UnitIdxLen'(u);
        end
      end
    end
  end

  logic [DEPTH-1:0][XLEN-1:0] cdb_rs1, cdb_rs2, cdb_rs3;

  for (genvar i = 0; i < DEPTH; i++) begin : gen_forward
    cdb_operand #(
      .Len5Cfg(Len5Cfg)
    ) u_rs1 (
      .cdb_valid_i(cdb_valid_i),
      .cdb_data_i (cdb_data_i),
      .rob_idx_i  (data[i].rs1_rob_idx),
      .valid_o    (fwd_rs1_cdb[i]),
      .value_o    (cdb_rs1[i])
    );

    cdb_operand #(
      .Len5Cfg(Len5Cfg)
    ) u_rs2 (
      .cdb_valid_i(cdb_valid_i),
      .cdb_data_i (cdb_data_i),
      .rob_idx_i  (data[i].rs2_rob_idx),
      .valid_o    (fwd_rs2_cdb[i]),
      .value_o    (cdb_rs2[i])
    );

    cdb_operand #(
      .Len5Cfg(Len5Cfg)
    ) u_rs3 (
      .cdb_valid_i(cdb_valid_i),
      .cdb_data_i (cdb_data_i),
      .rob_idx_i  (data[i].rs3_rob_idx),
      .valid_o    (fwd_rs3_cdb[i]),
      .value_o    (cdb_rs3[i])
    );
  end

  assign fwd_rs1 = fwd_rs1_eu | fwd_rs1_cdb;
  assign fwd_rs2 = fwd_rs2_eu | fwd_rs2_cdb;
  assign fwd_rs3 = fwd_rs3_eu | fwd_rs3_cdb;

  // State progression
  // NOTE: Mealy to avoid resampling data
  always_comb begin : p_state_prog
    // Default operation (no operation)
    foreach (arith_op[i]) arith_op[i] = ARITH_OP_NONE;

    foreach (curr_state[i]) begin
      unique case (curr_state[i])
        ARITH_S_EMPTY: begin  // insert a new instruction
          if (insert[i]) begin
            arith_op[i] = ARITH_OP_INSERT;
            case ({
              insert_rs1[i].ready, insert_rs2[i].ready, insert_rs3[i].ready
            })
              3'b111:  next_state[i] = ARITH_S_EX_REQ;
              3'b011:  next_state[i] = ARITH_S_RS1_PENDING;
              3'b101:  next_state[i] = ARITH_S_RS2_PENDING;
              3'b110:  next_state[i] = ARITH_S_RS3_PENDING;
              3'b001:  next_state[i] = ARITH_S_RS12_PENDING;
              3'b010:  next_state[i] = ARITH_S_RS13_PENDING;
              3'b100:  next_state[i] = ARITH_S_RS23_PENDING;
              default: next_state[i] = ARITH_S_RS123_PENDING;
            endcase
          end else next_state[i] = ARITH_S_EMPTY;
        end
        ARITH_S_RS123_PENDING: begin  // save rs1 and/or rs2 and/or r3 value from CDB
          if (fwd_rs1[i] && fwd_rs2[i] && fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS123;
            next_state[i] = ARITH_S_EX_REQ;
          end else if (fwd_rs1[i] && fwd_rs2[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS12;
            next_state[i] = ARITH_S_RS3_PENDING;
          end else if (fwd_rs1[i] && fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS13;
            next_state[i] = ARITH_S_RS2_PENDING;
          end else if (fwd_rs2[i] && fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS23;
            next_state[i] = ARITH_S_RS1_PENDING;
          end else if (fwd_rs1[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS1;
            next_state[i] = ARITH_S_RS23_PENDING;
          end else if (fwd_rs2[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS2;
            next_state[i] = ARITH_S_RS13_PENDING;
          end else if (fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS3;
            next_state[i] = ARITH_S_RS12_PENDING;
          end else next_state[i] = ARITH_S_RS123_PENDING;
        end
        ARITH_S_RS12_PENDING: begin  // save rs1 and/or rs2 value from CDB
          if (fwd_rs1[i] && fwd_rs2[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS12;
            next_state[i] = ARITH_S_EX_REQ;
          end else if (fwd_rs1[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS1;
            next_state[i] = ARITH_S_RS2_PENDING;
          end else if (fwd_rs2[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS2;
            next_state[i] = ARITH_S_RS1_PENDING;
          end else next_state[i] = ARITH_S_RS12_PENDING;
        end
        ARITH_S_RS13_PENDING: begin  // save rs1 and/or rs3 value from CDB
          if (fwd_rs1[i] && fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS13;
            next_state[i] = ARITH_S_EX_REQ;
          end else if (fwd_rs1[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS1;
            next_state[i] = ARITH_S_RS3_PENDING;
          end else if (fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS3;
            next_state[i] = ARITH_S_RS1_PENDING;
          end else next_state[i] = ARITH_S_RS13_PENDING;
        end
        ARITH_S_RS23_PENDING: begin  // save rs2 and/or rs3 value from CDB
          if (fwd_rs2[i] && fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS23;
            next_state[i] = ARITH_S_EX_REQ;
          end else if (fwd_rs2[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS2;
            next_state[i] = ARITH_S_RS3_PENDING;
          end else if (fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS3;
            next_state[i] = ARITH_S_RS2_PENDING;
          end else next_state[i] = ARITH_S_RS23_PENDING;
        end
        ARITH_S_RS1_PENDING: begin  // save rs2 value from CDB
          if (fwd_rs1[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS1;
            next_state[i] = ARITH_S_EX_REQ;
          end else next_state[i] = ARITH_S_RS1_PENDING;
        end
        ARITH_S_RS2_PENDING: begin  // save rs2 value from CDB
          if (fwd_rs2[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS2;
            next_state[i] = ARITH_S_EX_REQ;
          end else next_state[i] = ARITH_S_RS2_PENDING;
        end
        ARITH_S_RS3_PENDING: begin  // save rs3 value from CDB
          if (fwd_rs3[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RS3;
            next_state[i] = ARITH_S_EX_REQ;
          end else next_state[i] = ARITH_S_RS3_PENDING;
        end
        ARITH_S_EX_REQ: begin  // request execution to EU
          if (completed[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RES;
            next_state[i] = ARITH_S_COMPLETED;
          end else if (dispatched[i]) next_state[i] = ARITH_S_EX_WAIT;
          else next_state[i] = ARITH_S_EX_REQ;
        end
        ARITH_S_EX_WAIT: begin  // wait for execution completion
          if (completed[i]) begin
            arith_op[i]   = ARITH_OP_SAVE_RES;
            next_state[i] = ARITH_S_COMPLETED;
          end else next_state[i] = ARITH_S_EX_WAIT;
        end
        ARITH_S_COMPLETED: begin
          if (remove[i]) next_state[i] = ARITH_S_EMPTY;
          else next_state[i] = ARITH_S_COMPLETED;
        end
        ARITH_S_DISCARD: next_state[i] = completed[i] ? ARITH_S_EMPTY : ARITH_S_DISCARD;
        default: next_state[i] = ARITH_S_HALT;
      endcase

      // The EU returns an RS index. Reserve just that slot until its
      // response drains, even if the old ROB and block tags are reused.
      if (killed[i]) begin
        arith_op[i] = ARITH_OP_NONE;

        if (curr_state[i] == ARITH_S_EX_WAIT && !completed[i]) next_state[i] = ARITH_S_DISCARD;
        else next_state[i] = ARITH_S_EMPTY;
      end
    end
  end

  // State update
  always_ff @(posedge clk_i or negedge rst_ni) begin : p_state_update
    if (!rst_ni) foreach (curr_state[i]) curr_state[i] <= ARITH_S_EMPTY;
    else if (flush_i) foreach (curr_state[i]) curr_state[i] <= ARITH_S_EMPTY;
    else curr_state <= next_state;
  end

  // ------------------
  // ARITH UNIT BUFFER
  // ------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : p_rs_update
    if (!rst_ni) begin
      foreach (data[i]) begin
        data[i] <= '0;
      end
    end else begin
      // Performed the required action for each instruction
      foreach (arith_op[i]) begin
        unique case (arith_op[i])
          ARITH_OP_INSERT: begin
            data[i].eu_ctl       <= insert_eu_ctl[i];
            data[i].frm_value    <= insert_frm[i];
            data[i].rs1_rob_idx  <= insert_rs1[i].rob_idx;
            data[i].rs1_value    <= insert_rs1[i].value[XLEN-1:0];
            data[i].rs2_rob_idx  <= insert_rs2[i].rob_idx;
            data[i].rs2_value    <= insert_rs2[i].value[XLEN-1:0];
            data[i].rs3_rob_idx  <= insert_rs3[i].rob_idx;
            data[i].rs3_value    <= insert_rs3[i].value[XLEN-1:0];
            data[i].dest_rob_idx <= insert_dest_rob_idx[i];
          end
          ARITH_OP_SAVE_RS123: begin
            if (fwd_rs1_eu[i]) begin
              data[i].rs1_value <= eu_result_i[fwd_rs1_unit[i]];
            end else begin
              data[i].rs1_value <= cdb_rs1[i];
            end
            if (fwd_rs2_eu[i]) begin
              data[i].rs2_value <= eu_result_i[fwd_rs2_unit[i]];
            end else begin
              data[i].rs2_value <= cdb_rs2[i];
            end
            if (fwd_rs3_eu[i]) begin
              data[i].rs3_value <= eu_result_i[fwd_rs3_unit[i]];
            end else begin
              data[i].rs3_value <= cdb_rs3[i];
            end
          end
          ARITH_OP_SAVE_RS12: begin
            if (fwd_rs1_eu[i]) begin
              data[i].rs1_value <= eu_result_i[fwd_rs1_unit[i]];
            end else begin
              data[i].rs1_value <= cdb_rs1[i];
            end
            if (fwd_rs2_eu[i]) begin
              data[i].rs2_value <= eu_result_i[fwd_rs2_unit[i]];
            end else begin
              data[i].rs2_value <= cdb_rs2[i];
            end
          end
          ARITH_OP_SAVE_RS13: begin
            if (fwd_rs1_eu[i]) begin
              data[i].rs1_value <= eu_result_i[fwd_rs1_unit[i]];
            end else begin
              data[i].rs1_value <= cdb_rs1[i];
            end
            if (fwd_rs3_eu[i]) begin
              data[i].rs3_value <= eu_result_i[fwd_rs3_unit[i]];
            end else begin
              data[i].rs3_value <= cdb_rs3[i];
            end
          end
          ARITH_OP_SAVE_RS23: begin
            if (fwd_rs2_eu[i]) begin
              data[i].rs2_value <= eu_result_i[fwd_rs2_unit[i]];
            end else begin
              data[i].rs2_value <= cdb_rs2[i];
            end
            if (fwd_rs3_eu[i]) begin
              data[i].rs3_value <= eu_result_i[fwd_rs3_unit[i]];
            end else begin
              data[i].rs3_value <= cdb_rs3[i];
            end
          end
          ARITH_OP_SAVE_RS1: begin
            if (fwd_rs1_eu[i]) begin
              data[i].rs1_value <= eu_result_i[fwd_rs1_unit[i]];
            end else begin
              data[i].rs1_value <= cdb_rs1[i];
            end
          end
          ARITH_OP_SAVE_RS2: begin
            if (fwd_rs2_eu[i]) begin
              data[i].rs2_value <= eu_result_i[fwd_rs2_unit[i]];
            end else begin
              data[i].rs2_value <= cdb_rs2[i];
            end
          end
          ARITH_OP_SAVE_RS3: begin
            if (fwd_rs3_eu[i]) begin
              data[i].rs3_value <= eu_result_i[fwd_rs3_unit[i]];
            end else begin
              data[i].rs3_value <= cdb_rs3[i];
            end
          end
          ARITH_OP_SAVE_RES: begin
            // Only unit-based routing needs to remember the returning unit's
            // group. The second operand is dead after execution.
            if (ResultPolicy == EU_STATIC && Groups > 1) begin
              data[i].rs2_value[GroupBits-1:0] <= unit_group[completion_unit[i]];
            end

            data[i].rs1_value     <= eu_result_i[completion_unit[i]];
            data[i].except_raised <= eu_except_raised_i[completion_unit[i]];
            data[i].except_code   <= eu_except_code_i[completion_unit[i]];
            data[i].fflags        <= eu_fflags_i[completion_unit[i]];
          end
          default: ;
        endcase
      end
    end
  end

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Only EU_STATIC uses the result group stored in the completed entry.
  for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_group
    assign unit_group[u] = GroupBits'(u % Groups);
  end

  for (genvar i = 0; i < DEPTH; i++) begin : gen_result_group
    assign result_group[i] = data[i].rs2_value[GroupBits-1:0];
  end

  arith_result #(
    .DEPTH        (DEPTH),
    .PORTS        (Len5Cfg.CDB_PORTS),
    .OUTPUTS      (Outputs),
    .RESULT_POLICY(ResultPolicy),
    .RR_ARBITER   (RR_ARBITER)
  ) u_result (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .flush_i    (flush_i),
    .valid_i    (ready_cdb),
    .group_i    (result_group),
    .remove_o   (remove),
    .cdb_ready_i(cdb_ready_i),
    .cdb_valid_o(cdb_valid_o),
    .cdb_idx_o  (cdb_idx)
  );

  for (genvar p = 0; p < Len5Cfg.CDB_PORTS; p++) begin : gen_cdb
    if (Outputs[p]) begin : gen_connected
      assign cdb_data_o[p].rob_idx       = data[cdb_idx[p]].dest_rob_idx;
      assign cdb_data_o[p].res_value     = data[cdb_idx[p]].rs1_value;
      assign cdb_data_o[p].except_raised = data[cdb_idx[p]].except_raised;
      assign cdb_data_o[p].except_code   = data[cdb_idx[p]].except_code;
      assign cdb_data_o[p].flags.fflags  = data[cdb_idx[p]].fflags;

`ifndef SYNTHESIS
      assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
          cdb_valid_o[p] && !cdb_ready_i[p] |=> killed[$past(cdb_idx[p])] ||
          (cdb_valid_o[p] && $stable(cdb_data_o[p])));
`endif
    end else begin : gen_unused
      logic unused_index;

      assign unused_index  = ^cdb_idx[p];
      assign cdb_data_o[p] = '0;
    end
  end

  // Execution unit request interfaces.
  assign eu_ready_o               = {NUM_UNITS{!flush_i && rst_ni}};
  assign eu_valid_o               = ex_valid;
  for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_requests
    assign eu_ctl_o[u]    = data[ex_idx[u]].eu_ctl;
    assign eu_rs1_o[u]    = data[ex_idx[u]].rs1_value;
    assign eu_rs2_o[u]    = data[ex_idx[u]].rs2_value;
    assign eu_rs3_o[u]    = data[ex_idx[u]].rs3_value;
    assign eu_frm_o[u]    = data[ex_idx[u]].frm_value;
    assign eu_rs_idx_o[u] = ex_idx[u];
  end

  // ---------------
  // ENTRY SELECTORS
  // ---------------
  // NOTE: round-robin arbiters mitigate starvation at increased area cost

  // Free-entry allocation preserves the ordered insertion prefix.
  prio_enc_multi #(
    .N          (DEPTH),
    .NUM_RESULTS(Len5Cfg.ISSUE_WIDTH)
  ) new_sel (
    .lines_i(empty),
    .enc_o  (new_idx),
    .valid_o(alloc_valid)
  );

  generate
    if (NUM_UNITS == 1) begin : gen_single_unit_match
      // Present valid independently of operation-dependent unit readiness.
      always_comb begin : request_mux
        ex_valid = '0;
        ex_idx   = '0;
        if (selected_valid[0] && !flush_i) begin
          ex_valid[0] = 1'b1;
          ex_idx[0]   = selected_idx[0];
        end
      end
      assign selected_accepted[0] = ex_accepted[0];
    end else begin : gen_multi_unit_match
      logic [NUM_UNITS-1:0]                ex_ready;
      logic [NUM_UNITS-1:0][NUM_UNITS-1:0] ready_channel;
      logic [NUM_UNITS-1:0][NUM_UNITS-1:0] channel_select;

      assign ex_ready = eu_ready_i;

      // Ready units get the first channels, regardless of their physical position.
      always_comb begin : ready_channel_assignment
        ready_channel    = '0;
        ready_channel[0] = NUM_UNITS'(1);
        for (int u = 1; u < NUM_UNITS; u++) begin
          ready_channel[u] = ex_ready[u-1] ? ready_channel[u-1] << 1 : ready_channel[u-1];
        end
      end

      always_comb begin : channel_select_mux
        channel_select = '0;
        for (int u = 0; u < NUM_UNITS; u++) begin
          if (ex_ready[u]) channel_select[u] = ready_channel[u];
        end
      end

      for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_unit_routes
        always_comb begin : request_valid
          ex_valid[u] = 1'b0;
          if (ex_ready[u]) ex_valid[u] = |(channel_select[u] & selected_valid);
        end

        always_comb begin : request_index_mux
          ex_idx[u] = '0;
          for (int k = 0; k < NUM_UNITS; k++) begin
            ex_idx[u] |= selected_idx[k] & {RsIdxLen{channel_select[u][k] && selected_valid[k]}};
          end
        end
      end

      // Return each physical unit's acceptance to its assigned selection channel.
      for (genvar k = 0; k < NUM_UNITS; k++) begin : gen_acceptance
        logic [NUM_UNITS-1:0] unit_select;

        always_comb begin : acceptance_mux
          unit_select = '0;
          for (int u = 0; u < NUM_UNITS; u++) begin
            unit_select[u] = channel_select[u][k];
          end
        end

        assign selected_accepted[k] = |(unit_select & ex_accepted);
      end
    end

    if (Len5Cfg.BB_COMMIT_EN && NUM_UNITS == 1) begin : gen_held_request
      // A selective kill may withdraw a stalled request. All other grants
      // remain stable through backpressure, including a merge.
      rr_arbiter #(
        .N             (DEPTH),
        .HOLD_GRANT    (1'b1),
        .FIXED_PRIORITY(!RR_ARBITER)
      ) u_ex_sel (
        .clk_i   (clk_i),
        .rst_ni  (rst_ni),
        .flush_i (flush_i),
        .valid_i (ready_ex & {DEPTH{!flush_i}}),
        .ready_o (),
        .valid_o (selected_valid[0]),
        .ready_i (selected_accepted[0]),
        .served_o(selected_idx[0])
      );
    end else if (RR_ARBITER) begin : gen_rr_arbiters
      // The arbiter selects RS entries; this station assigns physical units.
      rr_arbiter_multi #(
        .N          (DEPTH),
        .NUM_OUTPUTS(NUM_UNITS)
      ) u_ex_sel (
        .clk_i   (clk_i),
        .rst_ni  (rst_ni),
        .flush_i (flush_i),
        .valid_i (ready_ex),
        .ready_o (),
        .valid_o (selected_valid),
        .ready_i (selected_accepted),
        .served_o(selected_idx)
      );
    end else begin : gen_prio_arbiters
      logic unused_acceptance;

      assign unused_acceptance = ^selected_accepted;

      prio_enc_multi #(
        .N          (DEPTH),
        .NUM_RESULTS(NUM_UNITS)
      ) u_ex_sel (
        .lines_i(ready_ex),
        .enc_o  (selected_idx),
        .valid_o(selected_valid)
      );
    end
  endgenerate

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  if (NUM_UNITS > 1) begin : gen_routing_assertions
    for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_unit
      assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i) $onehot0(
          gen_multi_unit_match.channel_select[u]
      ));
    end
    for (genvar k = 0; k < NUM_UNITS; k++) begin : gen_channel
      assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i) $onehot0(
          gen_multi_unit_match.gen_acceptance[k].unit_select
      ));
    end
  end

  for (genvar i = 0; i < DEPTH; i++) begin : gen_state_assertions
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      curr_state[i] != ARITH_S_HALT);
  end

  for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_request_assertions
    for (genvar v = u + 1; v < NUM_UNITS; v++) begin : gen_distinct
      assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        ex_valid[u] && ex_valid[v] |-> ex_idx[u] != ex_idx[v]);
    end
  end

  for (genvar u = 0; u < NUM_UNITS; u++) begin : gen_completion_assertions
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      save_res[u] |-> int'(eu_rs_idx_i[u]) < DEPTH);
    assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      save_res[u] && int'(eu_rs_idx_i[u]) < DEPTH |->
      curr_state[eu_rs_idx_i[u]] inside {ARITH_S_EX_WAIT, ARITH_S_DISCARD} ||
      (curr_state[eu_rs_idx_i[u]] == ARITH_S_EX_REQ && dispatched[eu_rs_idx_i[u]]));
    for (genvar v = u + 1; v < NUM_UNITS; v++) begin : gen_distinct_completions
      assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
        save_res[u] && save_res[v] |-> eu_rs_idx_i[u] != eu_rs_idx_i[v]);
    end
  end
`endif

endmodule
