`include "len5_typedef.svh"
// Copyright 2021 Politecnico di Torino.
// Copyright and related rights are licensed under the Solderpad Hardware
// License, Version 2.0 (the "License"); you may not use this file except in
// compliance with the License.  You may obtain a copy of the License at
// http://solderpad.org/licenses/SHL-2.0. Unless required by applicable law
// or agreed to in writing, software, hardware and materials distributed under
// this License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR
// CONDITIONS OF ANY KIND, either express or implied. See the License for the
// specific language governing permissions and limitations under the License.
//
// File: branch_unit.sv
// Author: Michele Caon
// Date: 17/11/2021

module branch_unit #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type branch_exec_t = `LEN5_BRANCH_EXEC_T(Len5Cfg),
  localparam type cdb_data_t = `LEN5_CDB_DATA_T(Len5Cfg),
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type bb_idx_t = `LEN5_BB_IDX_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type branch_writeback_t = `LEN5_BRANCH_WRITEBACK_T(rob_idx_t),
  localparam type rs_idx_t = logic [$clog2(Len5Cfg.BU_RS_DEPTH)-1:0],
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

  // Frontend
  input  logic                                        fe_pcgen_ready_i,
  output logic                                        fe_bpu_valid_o,
  output logic                                        fe_pcgen_valid_o,
  output cfi_id_t                                     fe_restart_cfi_o,
  output branch_exec_t                                branch_exec_o,
  output branch_writeback_t                           branch_writeback_o,
  output fetch_pkg::resolution_t                      fe_res_o,
  output logic                                        fe_call_confirm_o,
  output logic                                        fe_ret_confirm_o,
  output logic                   [len5_pkg::ALEN-1:0] fe_link_addr_o,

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
  output logic                                                              issue_mis_o,

  // CDB
  input  logic                            cdb_ready_i,
  output logic                            cdb_valid_o,
  output cdb_data_t                       cdb_data_o,
  input  logic      [Len5Cfg.NUM_CDB-1:0] cdb_valid_i,
  input  cdb_data_t [Len5Cfg.NUM_CDB-1:0] cdb_data_i
);

  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;
  import fetch_pkg::resolution_t;

  // ----------------
  // INTERNAL SIGNALS
  // ----------------

  // Execution unit interface
  // ------------------------
  logic        [XLEN-1:0] rs_bu_rs1;
  logic        [XLEN-1:0] rs_bu_rs2;
  logic        [XLEN-1:0] rs_bu_imm;
  logic        [XLEN-1:0] rs_bu_curr_pc;
  logic                   rs_bu_pred_taken;
  branch_ctl_t            rs_bu_branch_type;

  // Branch logic <--> reservation station
  // -------------------------------------
  logic                   bu_rs_ready;
  logic                   result_spill_ready, execute_enabled, execute_accept;
  logic                   bu_rs_valid;
  logic                   rs_bu_valid;
  logic                   rs_bu_ready;
  rob_idx_t               rs_bu_rob_idx;
  rs_idx_t                rs_bu_slot;
  cfi_id_t                rs_bu_cfi_id;

  // Branch logic
  // ------------
  logic                   res_taken;
  logic                   wrong_taken;
  logic                   wrong_target;
  logic                   res_mispredicted;
  logic [XLEN-1:0] link_addr, link_addr_q;
  logic [XLEN-1:0] res_target;
  logic [XLEN-1:0] adder_op;
  logic [XLEN-1:0] adder_out;
  logic            res_lsb;
  logic            except_raised;

  // Branch logic output register
  // ----------------------------
  typedef struct packed {
    rs_idx_t         slot;
    logic            res_mispredicted;
    logic [XLEN-1:0] link_addr;
    logic            except_raised;
  } bu_out_reg_t;

  bu_out_reg_t bu_outreg_in, bu_outreg_out;

  // Resolution register
  // -------------------
  logic        cu_res_reg_en;
  logic        cu_confirm_en;
  resolution_t res_q;
  cfi_id_t     restart_cfi_q;
  logic call_confirm_d, call_confirm_q;
  logic ret_confirm_d, ret_confirm_q;

  // ------------
  // BRANCH LOGIC
  // ------------

  // Branch taken detection
  // ----------------------
  always_comb begin
    case (rs_bu_branch_type)
      BU_BEQ:  res_taken = (rs_bu_rs1 == rs_bu_rs2);
      BU_BNE:  res_taken = (rs_bu_rs1 != rs_bu_rs2);
      BU_BLT:  res_taken = ($signed(rs_bu_rs1) < $signed(rs_bu_rs2));
      BU_BGE:  res_taken = ($signed(rs_bu_rs1) >= $signed(rs_bu_rs2));
      BU_BLTU: res_taken = (rs_bu_rs1 < rs_bu_rs2);
      BU_BGEU: res_taken = (rs_bu_rs1 >= rs_bu_rs2);
      BU_JAL:  res_taken = 1'b1;
      BU_JALR: res_taken = 1'b1;
      BU_CALL: res_taken = 1'b1;
      BU_RET:  res_taken = 1'b1;
      default: res_taken = 1'b0;
    endcase
  end

  // Call and return confirmation
  // ----------------------------
  // Faulting jumps must not update the confirmed recovery stack.
  assign call_confirm_d = rs_bu_valid & !except_raised & (rs_bu_branch_type == BU_CALL);
  assign ret_confirm_d  = rs_bu_valid & !except_raised & (rs_bu_branch_type == BU_RET);

  // Branch target computation
  // -------------------------
  // Adder operand multiplexer
  always_comb begin : adder_op_mux
    unique case (rs_bu_branch_type)
      BU_JALR, BU_RET: begin
        // NOTE: set the target LSB to zero as per JAL/JALR specs
        adder_op = rs_bu_rs1;
        res_lsb  = 1'b0;
      end
      default: begin
        adder_op = rs_bu_curr_pc;
        res_lsb  = adder_out[0];
      end
    endcase
  end

  assign adder_out                     = rs_bu_imm + adder_op;
  assign res_target                    = {adder_out[XLEN-1:1], res_lsb};

  // Link address adder
  // ------------------
  assign link_addr                     = rs_bu_curr_pc + {32'b0, (ILEN >> 3)};

  // Prediction check
  // ----------------
  // Predecode derives direct targets from the same instruction immediate and PC.
  assign wrong_target                  = (rs_bu_branch_type inside {BU_JALR, BU_RET}) && rs_bu_rs2 != res_target;
  assign wrong_taken                   = rs_bu_pred_taken != res_taken;
  assign res_mispredicted              = wrong_taken | (rs_bu_pred_taken & wrong_target);

  // Exception control
  // -----------------
  // NOTE: as per specs, only instruction address misaligned can be generated
  // when the target address is not aligned on 4 bytes and the branch is
  // taken.
  assign except_raised                 = !Len5Cfg.LEN5_C_EN && res_taken && res_target[1];

  // Branch logic output register
  // ----------------------------
  assign bu_outreg_in.slot             = rs_bu_slot;
  assign bu_outreg_in.res_mispredicted = res_mispredicted;
  assign bu_outreg_in.link_addr        = link_addr;
  assign bu_outreg_in.except_raised    = except_raised;

  assign execute_enabled = cu_res_reg_en && !flush_i;
  assign bu_rs_ready = result_spill_ready && execute_enabled;
  assign execute_accept = rs_bu_valid && bu_rs_ready;

  spill_cell_flush #(
    .DATA_T(bu_out_reg_t),
    .SKIP  (Len5Cfg.BU_SPILL_SKIP)
  ) u_bu_out_reg (
    .clk_i  (clk_i),
    .rst_ni (rst_ni),
    .flush_i  (flush_i),
    .valid_i(rs_bu_valid && execute_enabled),
    .ready_i(rs_bu_ready),
    .valid_o(bu_rs_valid),
    .ready_o(result_spill_ready),
    .data_i (bu_outreg_in),
    .data_o (bu_outreg_out)
  );

  // Resolution register
  // -------------------
  always_ff @(posedge clk_i or negedge rst_ni) begin : res_reg
    if (!rst_ni) begin
      res_q         <= '0;
      restart_cfi_q <= '0;
    end else if (flush_i) begin
      res_q         <= '0;
      restart_cfi_q <= '0;
    end else if (execute_accept) begin
      res_q.pc         <= rs_bu_curr_pc;
      res_q.target     <= res_target;
      res_q.taken      <= res_taken;
      res_q.mispredict <= res_mispredicted;
      restart_cfi_q    <= rs_bu_cfi_id;
      call_confirm_q   <= call_confirm_d;
      ret_confirm_q    <= ret_confirm_d;
      link_addr_q      <= link_addr;
    end
  end

  // -------------------
  // BRANCH CONTROL UNIT
  // -------------------
  branch_cu u_branch_cu (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .flush_i         (flush_i),
    .valid_i         (execute_accept && !(Len5Cfg.BB_COMMIT_EN && block_mode_i)),
    .misprediction_i (res_mispredicted),
    .fe_pcgen_ready_i(fe_pcgen_ready_i),
    .fe_bpu_valid_o  (fe_bpu_valid_o),
    .fe_pcgen_valid_o(fe_pcgen_valid_o),
    .issue_mis_o     (issue_mis_o),
    .bu_mis_reg_en_o (cu_res_reg_en),
    .bu_confirm_en_o (cu_confirm_en)
  );

  // -------------------------------
  // BRANCH UNIT RESERVATION STATION
  // -------------------------------
  branch_rs #(
    .Len5Cfg(Len5Cfg)
  ) u_branch_rs (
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
    .issue_rs1_i         (issue_rs1_i),
    .issue_rs2_i         (issue_rs2_i),
    .issue_imm_value_i   (issue_imm_value_i),
    .issue_dest_rob_idx_i(issue_dest_rob_idx_i),
    .issue_cfi_id_i      (issue_cfi_id_i),
    .issue_curr_pc_i     (issue_curr_pc_i),
    .issue_pred_taken_i  (issue_pred_taken_i),
    .cdb_ready_i         (cdb_ready_i),
    .cdb_valid_i         (cdb_valid_i),
    .cdb_valid_o         (cdb_valid_o),
    .cdb_data_i          (cdb_data_i),
    .cdb_data_o          (cdb_data_o),
    .branch_writeback_o  (branch_writeback_o),
    .bu_valid_i          (bu_rs_valid),
    .bu_ready_i          (bu_rs_ready),
    .bu_valid_o          (rs_bu_valid),
    .bu_ready_o          (rs_bu_ready),
    .bu_rs_idx_i         (bu_outreg_out.slot),
    .bu_rs_idx_o         (rs_bu_slot),
    .bu_res_mis_i        (bu_outreg_out.res_mispredicted),
    .bu_link_addr_i      (bu_outreg_out.link_addr),
    .bu_except_raised_i  (bu_outreg_out.except_raised),
    .bu_target_i         (res_target),
    .bu_taken_i          (res_taken),
    .bu_rob_idx_o        (rs_bu_rob_idx),
    .bu_cfi_id_o         (rs_bu_cfi_id),
    .bu_rs1_o            (rs_bu_rs1),
    .bu_rs2_o            (rs_bu_rs2),
    .bu_imm_o            (rs_bu_imm),
    .bu_curr_pc_o        (rs_bu_curr_pc),
    .bu_pred_taken_o     (rs_bu_pred_taken),
    .bu_branch_type_o    (rs_bu_branch_type)
  );

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Branch execution
  // ----------------
  assign branch_exec_o = '{
    valid: execute_accept,
    fault: except_raised,
    conditional: rs_bu_branch_type inside {BU_BEQ, BU_BNE, BU_BLT, BU_BGE, BU_BLTU, BU_BGEU},
    rob_idx: rs_bu_rob_idx,
    taken: res_taken
  };

  // Frontend recovery and confirmation
  // ----------------------------------
  assign fe_restart_cfi_o  = restart_cfi_q;
  assign fe_res_o          = res_q;
  assign fe_call_confirm_o = call_confirm_q & cu_confirm_en;
  assign fe_ret_confirm_o  = ret_confirm_q & cu_confirm_en;
  assign fe_link_addr_o    = link_addr_q;

  // ----------
  // ASSERTIONS
  // ----------
`ifndef SYNTHESIS
  assert property (@(posedge clk_i) disable iff (!rst_ni || flush_i)
      fe_pcgen_valid_o && !fe_pcgen_ready_i |=>
      fe_pcgen_valid_o && $stable({restart_cfi_q, res_q}));
`endif
endmodule
