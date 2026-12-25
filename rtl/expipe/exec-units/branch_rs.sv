`include "len5_typedef.svh"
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
// File: branch_rs.sv
// Author: Michele Caon
// Date: 08/11/2019

module branch_rs #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type bb_idx_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type branch_writeback_t = `LEN5_BRANCH_WRITEBACK_T(rob_idx_t),
  localparam int unsigned DEPTH = Len5Cfg.BU_RS_DEPTH,
  localparam int unsigned RsIdxLen = $clog2(DEPTH),
  localparam type rs_idx_t = logic [RsIdxLen-1:0],
  localparam type cfi_id_t = `LEN5_CFI_ID_T(Len5Cfg)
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

  // Issue Stage
  input  logic                [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_valid_i,
  output logic                [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_ready_o,
  input  expipe_pkg::eu_ctl_t [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_eu_ctl_i,
  input  op_data_t            [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs1_i,
  input  op_data_t            [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_rs2_i,
  input  logic                [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_imm_value_i,
  input  rob_idx_t            [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_dest_rob_idx_i,
  input  cfi_id_t             [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_cfi_id_i,
  input  logic                [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] issue_curr_pc_i,
  input  logic                [Len5Cfg.ISSUE_WIDTH-1:0]                     issue_pred_taken_i,

  // Common Data Bus (CDB)
  input  logic                            cdb_ready_i,
  output logic                            cdb_valid_o,
  output cdb_data_t                       cdb_data_o,
  input  logic      [Len5Cfg.NUM_CDB-1:0] cdb_valid_i,
  input  cdb_data_t [Len5Cfg.NUM_CDB-1:0] cdb_data_i,
  output branch_writeback_t               branch_writeback_o,

  // Branch unit
  input  logic                                         bu_valid_i,
  input  logic                                         bu_ready_i,
  output logic                                         bu_valid_o,
  output logic                                         bu_ready_o,
  input  rs_idx_t                                      bu_rs_idx_i,
  input  logic                                         bu_res_mis_i,        // misprediction result
  input  logic                    [len5_pkg::XLEN-1:0] bu_link_addr_i,      // computed link address
  input  logic                                         bu_except_raised_i,
  input  logic                    [len5_pkg::XLEN-1:0] bu_target_i,
  input  logic                                         bu_taken_i,
  output rs_idx_t                                      bu_rs_idx_o,
  output rob_idx_t                                     bu_rob_idx_o,
  output cfi_id_t                                      bu_cfi_id_o,
  output logic                    [len5_pkg::XLEN-1:0] bu_rs1_o,
  output logic                    [len5_pkg::XLEN-1:0] bu_rs2_o,
  output logic                    [len5_pkg::XLEN-1:0] bu_imm_o,
  output logic                    [len5_pkg::XLEN-1:0] bu_curr_pc_o,
  output logic                                         bu_pred_taken_o,
  output expipe_pkg::branch_ctl_t                      bu_branch_type_o
);

  // ---------------
  // ALLOCATION FIFO
  // ---------------
  // Allocation buffering does not change reservation-station scheduling.
  localparam int unsigned IssueWidth = Len5Cfg.BU_ISSUE_WIDTH;

  logic                    [IssueWidth-1:0]                     alloc_valid;
  logic                    [IssueWidth-1:0]                     alloc_ready;
  expipe_pkg::branch_ctl_t [IssueWidth-1:0]                     alloc_branch_type;
  op_data_t                [IssueWidth-1:0]                     alloc_rs1;
  op_data_t                [IssueWidth-1:0]                     alloc_rs2;
  logic                    [IssueWidth-1:0][len5_pkg::XLEN-1:0] alloc_imm_value;
  rob_idx_t                [IssueWidth-1:0]                     alloc_dest_rob_idx;
  cfi_id_t                 [IssueWidth-1:0]                     alloc_cfi_id;
  logic                    [IssueWidth-1:0][len5_pkg::XLEN-1:0] alloc_curr_pc;
  logic                    [IssueWidth-1:0]                     alloc_pred_taken;

  typedef struct packed {
    expipe_pkg::branch_ctl_t   issue_branch_type;
    logic [len5_pkg::XLEN-1:0] issue_imm_value;
    rob_idx_t                  issue_dest_rob_idx;
    cfi_id_t                   cfi_id;
    logic [len5_pkg::XLEN-1:0] issue_curr_pc;
    logic                      issue_pred_taken;
  } alloc_payload_t;

  bb_idx_t [IssueWidth-1:0] alloc_block;
  alloc_payload_t [IssueWidth-1:0] fifo_payload_in, fifo_payload_out;
  op_data_t [IssueWidth-1:0][2-1:0] fifo_operands_in, fifo_operands_out;

  for (genvar k = 0; k < IssueWidth; k++) begin : gen_fifo_payload
    assign fifo_payload_in[k].issue_branch_type  = issue_eu_ctl_i[k].bu;
    assign alloc_branch_type[k]                  = fifo_payload_out[k].issue_branch_type;
    assign fifo_payload_in[k].issue_imm_value    = issue_imm_value_i[k];
    assign alloc_imm_value[k]                    = fifo_payload_out[k].issue_imm_value;
    assign fifo_payload_in[k].issue_dest_rob_idx = issue_dest_rob_idx_i[k];
    assign alloc_dest_rob_idx[k]                 = fifo_payload_out[k].issue_dest_rob_idx;
    assign fifo_payload_in[k].cfi_id             = issue_cfi_id_i[k];
    assign alloc_cfi_id[k]                       = fifo_payload_out[k].cfi_id;
    assign fifo_payload_in[k].issue_curr_pc      = issue_curr_pc_i[k];
    assign alloc_curr_pc[k]                      = fifo_payload_out[k].issue_curr_pc;
    assign fifo_payload_in[k].issue_pred_taken   = issue_pred_taken_i[k];
    assign alloc_pred_taken[k]                   = fifo_payload_out[k].issue_pred_taken;
    assign fifo_operands_in[k][0]                = issue_rs1_i[k];
    assign alloc_rs1[k]                          = fifo_operands_out[k][0];
    assign fifo_operands_in[k][1]                = issue_rs2_i[k];
    assign alloc_rs2[k]                          = fifo_operands_out[k][1];
  end

  for (genvar k = IssueWidth; k < Len5Cfg.ISSUE_WIDTH; k++) begin : gen_unused_allocation
    logic unused_inputs;

    assign unused_inputs = ^{issue_block_i[k], issue_cfi_id_i[k], issue_eu_ctl_i[k], issue_curr_pc_i[k], issue_dest_rob_idx_i[k],
                              issue_imm_value_i[k], issue_pred_taken_i[k],
                              issue_rs1_i[k], issue_rs2_i[k], issue_valid_i[k]};
    assign issue_ready_o[k] = 1'b0;
  end

  rs_alloc_fifo #(
    .Len5Cfg(Len5Cfg),
    .EU     (expipe_pkg::EU_BRANCH_UNIT)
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
    .valid_o     (alloc_valid),
    .ready_i     (alloc_ready),
    .payload_i   (fifo_payload_in),
    .payload_o   (fifo_payload_out),
    .operands_i  (fifo_operands_in),
    .operands_o  (fifo_operands_out)
  );

  import len5_pkg::*;
  import expipe_pkg::*;

  // ----------
  // DATA TYPES
  // ----------

  // Branch unit status
  // ------------------
  typedef enum logic [2:0] {
    BU_S_EMPTY,         // empty
    BU_S_RS1_PENDING,   // waiting for rs1 forwarding
    BU_S_RS2_PENDING,   // waiting for rs2 forwarding
    BU_S_RS12_PENDING,  // waiting for rs1 and rs2 forwarding
    BU_S_EX_REQ,        // requesting execution to BU logic
    BU_S_EX_WAIT,       // waiting for the execution result
    BU_S_COMPLETED,     // ready to write the result on the CDB
    BU_S_DISCARD        // hold the slot until a canceled result drains
  } bu_state_t;

  // Branch unit reservation station data
  // ------------------------------------
  typedef struct packed {
    branch_ctl_t     branch_type;    // Branch type for the branch unit
    logic [XLEN-1:0] curr_pc;
    rob_idx_t        rs1_rob_idx;    // The entry of the rob that will contain the required operand
    logic [XLEN-1:0] rs1_value;      // First operand, then the resolved target
    rob_idx_t        rs2_rob_idx;    // The entry of the rob that will contain the required operand
    logic [XLEN-1:0] rs2_value;      // Second operand or predicted target, then the link address
    logic [XLEN-1:0] imm_value;      // Immediate value
    rob_idx_t        dest_rob_idx;   // The entry of the ROB where the result will be stored
    cfi_id_t         cfi_id;
    logic            taken;         // Predicted direction, then the actual direction
    logic            mispredicted;
    logic            except_raised;
  } bu_data_t;

  // Branch unit operations
  // ----------------------
  typedef enum logic [2:0] {
    BU_OP_NONE,
    BU_OP_INSERT,
    BU_OP_SAVE_RS12,
    BU_OP_SAVE_RS1,
    BU_OP_SAVE_RS2,
    BU_OP_SAVE_RES,
    BU_OP_SAVE_EXEC,
    BU_OP_SAVE_EXEC_RES
  } bu_op_t;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  localparam int unsigned LaneWidth = IssueWidth > 1 ? $clog2(IssueWidth) : 1;
  typedef logic [LaneWidth-1:0] lane_t;

  bu_data_t  data[DEPTH];
  bu_state_t curr_state[DEPTH], next_state[DEPTH];
  bu_op_t    bu_op[DEPTH];

  logic pop, save_res, block_mode;
  logic [DEPTH-1:0] empty, killed, waiting, busy, insert;
  logic [DEPTH-1:0] ex_request, cdb_request, dispatched, transferred;
  logic [DEPTH-1:0] older_q[DEPTH], older_insert[DEPTH];
  logic [IssueWidth-1:0] free_valid;
  rs_idx_t [IssueWidth-1:0] free_idx;
  lane_t   [DEPTH-1:0] insert_lane;
  rs_idx_t ex_idx, cdb_idx;
  logic fwd_rs1[DEPTH], fwd_rs2[DEPTH];

  // ---------------------------
  // RESERVATION STATION CONTROL
  // ---------------------------

  assign block_mode = Len5Cfg.BB_COMMIT_EN && block_mode_i;
  assign pop        = cdb_valid_o && cdb_ready_i;
  assign save_res   = bu_valid_i && bu_ready_o;

  // Entry allocation
  // ----------------
  prio_enc_multi #(
    .N          (DEPTH),
    .NUM_RESULTS(IssueWidth)
  ) u_new_sel (
    .lines_i(empty),
    .enc_o  (free_idx),
    .valid_o(free_valid)
  );

  assign alloc_ready = free_valid & {IssueWidth{!flush_i}};

  always_comb begin : insert_demux
    insert      = '0;
    insert_lane = '0;

    foreach (older_insert[i]) older_insert[i] = '0;

    for (int k = 0; k < IssueWidth; k++) begin
      if (alloc_valid[k] && alloc_ready[k]) begin
        older_insert[free_idx[k]] = insert;
        insert_lane[free_idx[k]]  = lane_t'(k);
        insert[free_idx[k]]       = 1'b1;
      end
    end
  end

  // Ordering and recovery
  // ---------------------
  for (genvar i = 0; i < DEPTH; i++) begin : gen_entries
    bb_idx_t incoming;

    assign incoming   = alloc_block[insert_lane[i]];
    assign empty[i]   = curr_state[i] == BU_S_EMPTY;
    assign busy[i]    = !empty[i] && !killed[i] && (!Len5Cfg.BB_COMMIT_EN || curr_state[i] != BU_S_DISCARD);
    assign waiting[i] = busy[i] && !(curr_state[i] inside {BU_S_EX_WAIT, BU_S_COMPLETED});

    // The conventional predictor consumes resolutions and results in order.
    // Each newly occupied slot remembers which other slots precede it.
    always_ff @(posedge clk_i) begin : order_update
      if (insert[i]) older_q[i] <= (busy | older_insert[i]) & ~transferred;
      else if (pop) older_q[i] <= older_q[i] & ~transferred;
    end

    // The BU returns the slot index, so retagging also covers a buffered
    // response without modifying a stalled transfer.
    if (Len5Cfg.BB_COMMIT_EN) begin : gen_block_owner
      bb_idx_t block_q;

      assign killed[i] = block_mode && !empty[i] && curr_state[i] != BU_S_DISCARD && kill_i[block_q];

      always_ff @(posedge clk_i) begin : block_update
        if (insert[i]) begin
          if (merge_i && incoming == absorbed_i) block_q <= survivor_i;
          else block_q <= incoming;
        end else if (merge_i && block_q == absorbed_i) block_q <= survivor_i;
      end
    end else begin : gen_ordered
      logic unused_block;

      assign unused_block = ^{kill_i, merge_i, absorbed_i, survivor_i, incoming};
      assign killed[i]    = 1'b0;
    end

    assign ex_request[i] = !flush_i && !killed[i] && curr_state[i] == BU_S_EX_REQ &&
        (block_mode || !(|(older_q[i] & waiting)));
    assign cdb_request[i] = !flush_i && !killed[i] && curr_state[i] == BU_S_COMPLETED &&
        (block_mode || !(|(older_q[i] & busy)));
  end

  // Independent execution and result grants
  // ---------------------------------------
  rr_arbiter #(
    .N             (DEPTH),
    .HOLD_GRANT    (1'b1),
    .FIXED_PRIORITY(!Len5Cfg.BU_EX_RR_ARBITER)
  ) u_ex_sel (
    .clk_i   (clk_i),
    .rst_ni  (rst_ni),
    .flush_i (flush_i),
    .valid_i (ex_request),
    .ready_o (dispatched),
    .valid_o (bu_valid_o),
    .ready_i (bu_ready_i),
    .served_o(ex_idx)
  );

  rr_arbiter #(
    .N             (DEPTH),
    .HOLD_GRANT    (1'b1),
    .FIXED_PRIORITY(!Len5Cfg.BU_CDB_RR_ARBITER)
  ) u_cdb_sel (
    .clk_i   (clk_i),
    .rst_ni  (rst_ni),
    .flush_i (flush_i),
    .valid_i (cdb_request),
    .ready_o (transferred),
    .valid_o (cdb_valid_o),
    .ready_i (cdb_ready_i),
    .served_o(cdb_idx)
  );

  // Operand forwarding control
  // --------------------------
  logic [DEPTH-1:0][XLEN-1:0] cdb_rs1, cdb_rs2;

  for (genvar i = 0; i < DEPTH; i++) begin : gen_forward
    cdb_operand #(
      .Len5Cfg(Len5Cfg)
    ) u_rs1 (
      .cdb_valid_i(cdb_valid_i),
      .cdb_data_i (cdb_data_i),
      .rob_idx_i  (data[i].rs1_rob_idx),
      .valid_o    (fwd_rs1[i]),
      .value_o    (cdb_rs1[i])
    );

    cdb_operand #(
      .Len5Cfg(Len5Cfg)
    ) u_rs2 (
      .cdb_valid_i(cdb_valid_i),
      .cdb_data_i (cdb_data_i),
      .rob_idx_i  (data[i].rs2_rob_idx),
      .valid_o    (fwd_rs2[i]),
      .value_o    (cdb_rs2[i])
    );
  end

  // State progression
  // -----------------
  // NOTE: Mealy to avoid resampling data
  always_comb begin : p_state_prog
    // Default operation (no operation)
    foreach (bu_op[i]) bu_op[i] = BU_OP_NONE;

    foreach (curr_state[i]) begin
      case (curr_state[i])
        BU_S_EMPTY: begin  // push a new instruction
          if (insert[i]) begin
            if (alloc_rs1[insert_lane[i]].ready && alloc_rs2[insert_lane[i]].ready) begin
              next_state[i] = BU_S_EX_REQ;
              bu_op[i]      = BU_OP_INSERT;
            end else if (!alloc_rs1[insert_lane[i]].ready && alloc_rs2[insert_lane[i]].ready) begin
              next_state[i] = BU_S_RS1_PENDING;
              bu_op[i]      = BU_OP_INSERT;
            end else if (alloc_rs1[insert_lane[i]].ready && !alloc_rs2[insert_lane[i]].ready) begin
              next_state[i] = BU_S_RS2_PENDING;
              bu_op[i]      = BU_OP_INSERT;
            end else begin
              next_state[i] = BU_S_RS12_PENDING;
              bu_op[i]      = BU_OP_INSERT;
            end
          end else next_state[i] = BU_S_EMPTY;
        end
        BU_S_RS12_PENDING: begin  // save rs1 and/or rs2 value from CDB
          if (fwd_rs1[i] && fwd_rs2[i]) begin
            bu_op[i]      = BU_OP_SAVE_RS12;
            next_state[i] = BU_S_EX_REQ;
          end else if (fwd_rs1[i]) begin
            bu_op[i]      = BU_OP_SAVE_RS1;
            next_state[i] = BU_S_RS2_PENDING;
          end else if (fwd_rs2[i]) begin
            bu_op[i]      = BU_OP_SAVE_RS2;
            next_state[i] = BU_S_RS1_PENDING;
          end else next_state[i] = BU_S_RS12_PENDING;
        end
        BU_S_RS1_PENDING: begin  // save rs1 value from CDB
          if (fwd_rs1[i]) begin
            bu_op[i]      = BU_OP_SAVE_RS1;
            next_state[i] = BU_S_EX_REQ;
          end else next_state[i] = BU_S_RS1_PENDING;
        end
        BU_S_RS2_PENDING: begin  // save rs2 value from CDB
          if (fwd_rs2[i]) begin
            bu_op[i]      = BU_OP_SAVE_RS2;
            next_state[i] = BU_S_EX_REQ;
          end else next_state[i] = BU_S_RS2_PENDING;
        end
        BU_S_EX_REQ: begin
          next_state[i] = BU_S_EX_REQ;

          // With the BU spill bypassed the result returns on acceptance.
          if (dispatched[i]) begin
            if (save_res && bu_rs_idx_i == rs_idx_t'(i)) begin
              bu_op[i]      = BU_OP_SAVE_EXEC_RES;
              next_state[i] = BU_S_COMPLETED;
            end else begin
              bu_op[i]      = BU_OP_SAVE_EXEC;
              next_state[i] = BU_S_EX_WAIT;
            end
          end
        end
        BU_S_EX_WAIT: begin
          if (save_res && bu_rs_idx_i == rs_idx_t'(i)) begin
            bu_op[i]      = BU_OP_SAVE_RES;
            next_state[i] = BU_S_COMPLETED;
          end else next_state[i] = BU_S_EX_WAIT;
        end
        BU_S_COMPLETED: begin
          if (transferred[i]) next_state[i] = BU_S_EMPTY;
          else next_state[i] = BU_S_COMPLETED;
        end
        BU_S_DISCARD: begin
          if (save_res && bu_rs_idx_i == rs_idx_t'(i)) next_state[i] = BU_S_EMPTY;
          else next_state[i] = BU_S_DISCARD;
        end
        default: next_state[i] = BU_S_EMPTY;
      endcase

      if (killed[i]) begin
        bu_op[i] = BU_OP_NONE;

        if (curr_state[i] == BU_S_EX_WAIT && !(save_res && bu_rs_idx_i == rs_idx_t'(i)))
          next_state[i] = BU_S_DISCARD;
        else next_state[i] = BU_S_EMPTY;
      end
    end
  end

  // State update
  // ------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : p_state_update
    if (!rst_ni) foreach (curr_state[i]) curr_state[i] <= BU_S_EMPTY;
    else if (flush_i) foreach (curr_state[i]) curr_state[i] <= BU_S_EMPTY;
    else curr_state <= next_state;
  end

  // --------------------------
  // RESERVATION STATION UPDATE
  // --------------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : p_bu_update
    if (!rst_ni) begin
      foreach (data[i]) begin
        data[i] <= '0;
      end
    end else begin
      // Performed the required action for each instruction
      foreach (bu_op[i]) begin
        case (bu_op[i])
          BU_OP_INSERT: begin
            data[i].branch_type  <= alloc_branch_type[insert_lane[i]];
            data[i].curr_pc      <= alloc_curr_pc[insert_lane[i]];
            data[i].cfi_id       <= alloc_cfi_id[insert_lane[i]];
            data[i].rs1_rob_idx  <= alloc_rs1[insert_lane[i]].rob_idx;
            data[i].rs1_value    <= alloc_rs1[insert_lane[i]].value;
            data[i].rs2_rob_idx  <= alloc_rs2[insert_lane[i]].rob_idx;
            data[i].rs2_value    <= alloc_rs2[insert_lane[i]].value;
            data[i].imm_value    <= alloc_imm_value[insert_lane[i]];
            data[i].dest_rob_idx <= alloc_dest_rob_idx[insert_lane[i]];
            data[i].taken        <= alloc_pred_taken[insert_lane[i]];
          end
          BU_OP_SAVE_RS12: begin
            data[i].rs1_value <= cdb_rs1[i];
            data[i].rs2_value <= cdb_rs2[i];
          end
          BU_OP_SAVE_RS1: begin
            data[i].rs1_value <= cdb_rs1[i];
          end
          BU_OP_SAVE_RS2: begin
            data[i].rs2_value <= cdb_rs2[i];
          end
          BU_OP_SAVE_EXEC: begin
            data[i].rs1_value <= bu_target_i;
            data[i].taken     <= bu_taken_i;
          end
          BU_OP_SAVE_RES: begin
            data[i].rs2_value     <= bu_link_addr_i;
            data[i].mispredicted  <= bu_res_mis_i;
            data[i].except_raised <= bu_except_raised_i;
          end
          BU_OP_SAVE_EXEC_RES: begin
            data[i].rs1_value     <= bu_target_i;
            data[i].rs2_value     <= bu_link_addr_i;
            data[i].taken         <= bu_taken_i;
            data[i].mispredicted  <= bu_res_mis_i;
            data[i].except_raised <= bu_except_raised_i;
          end
          default: ;
        endcase
      end
    end
  end

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // CDB and branch writeback
  // ------------------------
  // A misaligned target takes priority over a prediction miss. The trap
  // needs the target for mtval and suppresses the link write.
  logic target_fault;

  assign target_fault             = !Len5Cfg.LEN5_C_EN && data[cdb_idx].except_raised;
  assign cdb_data_o.rob_idx       = data[cdb_idx].dest_rob_idx;
  assign cdb_data_o.res_value     = target_fault ? data[cdb_idx].rs1_value : data[cdb_idx].rs2_value;
  assign cdb_data_o.except_raised = target_fault;
  assign cdb_data_o.except_code   = data[cdb_idx].mispredicted && !target_fault ? E_MISPREDICTION : E_I_ADDR_MISALIGNED;
  assign cdb_data_o.flags.raw     = '0;

  assign branch_writeback_o = '{
    valid: pop && !flush_i,
    rob_idx: data[cdb_idx].dest_rob_idx,
    pc: data[cdb_idx].curr_pc,
    target: data[cdb_idx].rs1_value,
    taken: data[cdb_idx].taken
  };

`ifndef SYNTHESIS
  cfi_id_t writeback_cfi_id;

  assign writeback_cfi_id = data[cdb_idx].cfi_id;

  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      cdb_valid_o && !cdb_ready_i |=> killed[$past(cdb_idx)] || (cdb_valid_o &&
      $stable({cdb_data_o, writeback_cfi_id, branch_writeback_o.rob_idx, branch_writeback_o.pc,
               branch_writeback_o.target, branch_writeback_o.taken})));
`endif

  // Branch unit request
  // -------------------
  assign bu_rs_idx_o      = ex_idx;
  assign bu_ready_o       = 1'b1;
  assign bu_rs1_o         = data[ex_idx].rs1_value;
  assign bu_rs2_o         = data[ex_idx].rs2_value;
  assign bu_imm_o         = data[ex_idx].imm_value;
  assign bu_curr_pc_o     = data[ex_idx].curr_pc;
  assign bu_pred_taken_o  = data[ex_idx].taken;
  assign bu_branch_type_o = data[ex_idx].branch_type;
  assign bu_rob_idx_o     = data[ex_idx].dest_rob_idx;
  assign bu_cfi_id_o      = data[ex_idx].cfi_id;

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      bu_valid_o && !bu_ready_i |=> killed[$past(ex_idx)] ||
      (bu_valid_o && $stable({ex_idx, bu_rob_idx_o, bu_cfi_id_o, bu_curr_pc_o, bu_rs1_o, bu_rs2_o, bu_imm_o})));

  always @(posedge clk_i) begin : check_ownership
    if (rst_ni && !flush_i) begin
      assert ($countones(insert) == $countones(alloc_valid & alloc_ready));
      assert (!(|(insert & ~empty)));
      assert (!(bu_valid_o && bu_ready_i) || ex_request[ex_idx]);
      assert (!pop || cdb_request[cdb_idx]);
      assert (!save_res || curr_state[bu_rs_idx_i] inside {BU_S_EX_WAIT, BU_S_DISCARD} ||
              dispatched[bu_rs_idx_i]);
    end
  end
`endif
endmodule
