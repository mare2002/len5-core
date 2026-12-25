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
// File: issue_stage.sv
// Author: Michele Caon, Flavia Guella
// Date: 17/11/2021

module issue_stage #(
  parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::DEFAULT_LEN5_CFG,
  localparam type fetch_pred_t = `LEN5_FETCH_PRED_T(Len5Cfg),
  localparam type op_data_t = `LEN5_OP_DATA_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  localparam type history_ptr_t = `LEN5_BP_PTR_T(Len5Cfg),
  localparam type bp_meta_t = `LEN5_BP_META_T(Len5Cfg),
  localparam type ras_checkpoint_t = `LEN5_RAS_CHECKPOINT_T(Len5Cfg),
  localparam type cfi_id_t = `LEN5_CFI_ID_T(Len5Cfg)
) (
  // Clock, reset, and flush
  input logic clk_i,
  input logic rst_ni,
  input logic flush_i,

  // Fetch unit
  input logic fetch_valid_i,
  output logic fetch_ready_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_valid_instr_i,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][len5_pkg::ILEN-1:0] fetch_instr_i,
  input fetch_pred_t fetch_pred_i,
  input cfi_id_t fetch_cfi_base_i,
  input ras_checkpoint_t fetch_ras_checkpoint_i,
  output ras_checkpoint_t [Len5Cfg.ISSUE_WIDTH-1:0] comm_ras_checkpoint_o,
  input bp_meta_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_bp_meta_i,
  input history_ptr_t fetch_history_ptr_i,
  output bp_meta_t [Len5Cfg.ISSUE_WIDTH-1:0] comm_bp_meta_o,
  output history_ptr_t [Len5Cfg.ISSUE_WIDTH-1:0] comm_history_ptr_o,
  output cfi_id_t [Len5Cfg.ISSUE_WIDTH-1:0] comm_cfi_id_o,
  input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_except_raised_i,
  input len5_pkg::except_code_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] fetch_except_code_i,
  output logic fetch_mis_flush_o,

  // Only a granted writer consumes a physical name.
  output expipe_pkg::arch_idx_t [Len5Cfg.ISSUE_WIDTH-1:0][2:0] src_arch_o,
  input  op_data_t              [Len5Cfg.ISSUE_WIDTH-1:0][2:0] src_i,
  output logic                  [Len5Cfg.ISSUE_WIDTH-1:0]      issue_write_o,
  output logic                  [len5_pkg::XLEN-1:0]           comm_operand_o,

  // Execution pipeline: candidate requests, per-lane readiness and granted payloads.
  input logic [Len5Cfg.ISSUE_WIDTH-1:0] ex_ready_i,
  input logic ex_mis_i,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0] ex_req_o,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0] ex_valid_o,
  output expipe_pkg::issue_eu_t [Len5Cfg.ISSUE_WIDTH-1:0] ex_assigned_eu_o,
  output expipe_pkg::eu_ctl_t [Len5Cfg.ISSUE_WIDTH-1:0] ex_eu_ctl_o,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0][csr_pkg::FCSR_FRM_LEN-1:0] ex_frm_o,
  output op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] ex_rs1_o,
  output op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] ex_rs2_o,
  output op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] ex_rs3_o,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] ex_imm_value_o,
  output rob_idx_t [Len5Cfg.ISSUE_WIDTH-1:0] ex_rob_idx_o,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0][len5_pkg::XLEN-1:0] ex_curr_pc_o,
  output logic [Len5Cfg.ISSUE_WIDTH-1:0] ex_pred_taken_o,

  // Commit stage
  input  logic [Len5Cfg.ISSUE_WIDTH-1:0] comm_ready_i,  // ROB, checkpoint and rename capacity
  output logic [Len5Cfg.ISSUE_WIDTH-1:0] comm_valid_o,  // final accepted prefix
  input logic comm_resume_i,  // resume after stall
  input rob_idx_t [Len5Cfg.ISSUE_WIDTH-1:0] comm_tail_idx_i,  // the entry of the ROB allocated for the new instr
  output expipe_pkg::rob_entry_t [Len5Cfg.ISSUE_WIDTH-1:0] comm_data_o,  // data to the ROB
  output len5_pkg::instr_t       [Len5Cfg.ISSUE_WIDTH-1:0] comm_instr_o,  // serialized instruction and trace

  // Shared CSR read port and ordered drains
  output logic serial_o,
  output logic csr_read_o,
  output logic [csr_pkg::CSR_ADDR_LEN-1:0] read_addr_o,
  input  logic [len5_pkg::XLEN-1:0] read_data_i,
  input  expipe_pkg::retirement_pending_t pending_i,
  input  logic csr_busy_i,

  // CSRs
  input csr_pkg::csr_priv_t csr_priv_mode_i,  // current privilege mode
  input logic               csr_fp_enabled_i
);

  import len5_config_pkg::*;
  import len5_pkg::*;
  import expipe_pkg::*;

  localparam type iq_idx_t = `LEN5_IQ_IDX_T(Len5Cfg);
  localparam type iq_dep_t = `LEN5_IQ_DEP_T(Len5Cfg);

  typedef struct packed {
    decoded_instr_t  data;
    bp_meta_t        bp_meta;
    history_ptr_t    history_ptr;
    ras_checkpoint_t ras_checkpoint;
    cfi_id_t         cfi_id;
    iq_dep_t         rs1_dep;
    iq_dep_t         rs2_dep;
    iq_dep_t         rs3_dep;
  } iq_entry_t;

  decoded_instr_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] decoded_instr;
  logic           [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] decoded_valid_instr;
  logic decoded_valid, decoded_ready;
  iq_entry_t      [Len5Cfg.ISSUE_WIDTH-1:0] iq_data_out;
  decoded_instr_t [Len5Cfg.ISSUE_WIDTH-1:0] issue_data;
  iq_dep_t [Len5Cfg.ISSUE_WIDTH-1:0] rs1_dep, rs2_dep, rs3_dep;
  iq_idx_t iq_head_idx;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] iq_valid, iq_accepted;
  logic iq_flush, cu_mis_flush, cu_issue_enable, cu_issue_special, cu_stall_pop;
  logic special_grant;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] csr_read, csr_hold;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] operand_serializing;
  // Operand fetch
  logic            [Len5Cfg.ISSUE_WIDTH-1:0]           issue_grant;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] rs1_base, rs2_base, rs3_base;
  logic [Len5Cfg.ISSUE_WIDTH-1:0] rs1_bundle, rs2_bundle, rs3_bundle;
  op_data_t [Len5Cfg.ISSUE_WIDTH-1:0] rs1_forwarded, rs2_forwarded, rs3_forwarded;

  // ----------------------
  // DECODE AND ISSUE QUEUE
  // ----------------------
  // FRONTEND -> INPUT SPILL -> DECODE -> OPTIONAL SPILL -> DECODED ISSUE QUEUE
  assign iq_flush = flush_i | cu_mis_flush;

  ras_checkpoint_t                                    decoded_ras_checkpoint;
  bp_meta_t        [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] decoded_bp_meta;
  cfi_id_t         [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] decoded_cfi_id;
  history_ptr_t                                       decoded_history_ptr;

  // Instruction decode
  // ------------------
  issue_decode #(
    .Len5Cfg(Len5Cfg)
  ) u_issue_decode (
    .clk_i                   (clk_i),
    .rst_ni                  (rst_ni),
    .flush_i                 (iq_flush),
    .fetch_valid_i           (fetch_valid_i),
    .fetch_ready_o           (fetch_ready_o),
    .fetch_valid_instr_i     (fetch_valid_instr_i),
    .fetch_instr_i           (fetch_instr_i),
    .fetch_pred_i            (fetch_pred_i),
    .fetch_cfi_base_i        (fetch_cfi_base_i),
    .fetch_ras_checkpoint_i  (fetch_ras_checkpoint_i),
    .decoded_ras_checkpoint_o(decoded_ras_checkpoint),
    .fetch_bp_meta_i         (fetch_bp_meta_i),
    .fetch_history_ptr_i     (fetch_history_ptr_i),
    .decoded_history_ptr_o   (decoded_history_ptr),
    .decoded_bp_meta_o       (decoded_bp_meta),
    .decoded_cfi_id_o        (decoded_cfi_id),
    .fetch_except_raised_i   (fetch_except_raised_i),
    .fetch_except_code_i     (fetch_except_code_i),
    .decoded_valid_o         (decoded_valid),
    .decoded_ready_i         (decoded_ready),
    .decoded_valid_instr_o   (decoded_valid_instr),
    .decoded_instr_o         (decoded_instr)
  );

  // Issue queue
  // -----------
  issue_queue #(
    .Len5Cfg   (Len5Cfg),
    .IQ_ENTRY_T(iq_entry_t)
  ) u_issue_queue (
    .clk_i              (clk_i),
    .rst_ni             (rst_ni),
    .flush_i            (iq_flush),
    .fetch_valid_i      (decoded_valid),
    .fetch_ready_o      (decoded_ready),
    .fetch_valid_instr_i(decoded_valid_instr),
    .push_instr_i       (decoded_instr),
    .push_cfi_id_i(decoded_cfi_id),
    .push_bp_meta_i(decoded_bp_meta),
    .push_history_ptr_i(decoded_history_ptr),
    .push_ras_checkpoint_i(decoded_ras_checkpoint),
    .issue_accepted_i   (iq_accepted),
    .issue_valid_o      (iq_valid),
    .pop_instr_o        (iq_data_out),
    .head_idx_o         (iq_head_idx)
  );

  // -------------
  // ISSUE CONTROL
  // -------------

  // Instruction legality
  // --------------------
  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_issue_checks
    logic privilege_illegal, fp_illegal;

    assign rs1_dep[i] = iq_data_out[i].rs1_dep;
    assign rs2_dep[i] = iq_data_out[i].rs2_dep;
    assign rs3_dep[i] = iq_data_out[i].rs3_dep;
    assign fp_illegal = iq_data_out[i].data.requires_fp && !csr_fp_enabled_i;

    // CSRRS/CSRRC and their immediate variants with zero source are
    // ordinary ALU moves from the CSR read port. CSRRW always serializes.
    assign csr_read[i] = iq_valid[i] && iq_data_out[i].data.issue_type == ISSUE_TYPE_CSR &&
                         iq_data_out[i].data.instr.raw[13] && iq_data_out[i].data.instr.r.rs1 == '0;

    // U < S < M; the reserved encoding is never a legal privilege level.
    always_comb begin : privilege_check
      case (csr_priv_mode_i)
        csr_pkg::PRIV_MODE_U, csr_pkg::PRIV_MODE_S, csr_pkg::PRIV_MODE_M:
        privilege_illegal = !(csr_priv_mode_i >= iq_data_out[i].data.required_priv) ||
            (iq_data_out[i].data.required_priv == csr_pkg::PRIV_MODE_R);
        default: privilege_illegal = 1'b1;
      endcase
    end

    always_comb begin : effective_instruction
      issue_data[i] = iq_data_out[i].data;

      if (csr_read[i]) begin
        issue_data[i].issue_type = ISSUE_TYPE_INT;
        issue_data[i].eu_ctl.alu = ALU_ADD;
        issue_data[i].rs1_sel    = RS1_SEL_NONE;
      end else if (iq_data_out[i].data.issue_type == ISSUE_TYPE_STALL) begin
        // FENCE and the platform's WFI hint retire as ordered instructions.
        issue_data[i].issue_type = ISSUE_TYPE_CSR;
      end

      // Fetch and decode faults take priority over runtime legality checks.
      if (iq_data_out[i].data.except_raised || fp_illegal || privilege_illegal) begin
        issue_data[i].except_raised = 1'b1;
        issue_data[i].issue_type    = ISSUE_TYPE_EXCEPT;
        issue_data[i].dispatch      = '0;

        if (!iq_data_out[i].data.except_raised) begin
          issue_data[i].except_code = E_ILLEGAL_INSTRUCTION;
        end else if (iq_data_out[i].data.ecall) begin
          case (csr_priv_mode_i)
            csr_pkg::PRIV_MODE_U: issue_data[i].except_code = E_ENV_CALL_UMODE;
            csr_pkg::PRIV_MODE_S: issue_data[i].except_code = E_ENV_CALL_SMODE;
            csr_pkg::PRIV_MODE_M: issue_data[i].except_code = E_ENV_CALL_MMODE;
            default:              issue_data[i].except_code = E_ILLEGAL_INSTRUCTION;
          endcase
        end
      end
    end
  end

  // One existing CSR read port serves the oldest requesting lane. Flag
  // and event-counter reads depend on the effects of earlier instructions.
  assign serial_o   = iq_valid[0] && issue_data[0].issue_type == ISSUE_TYPE_CSR;
  assign csr_read_o = |csr_read;

  always_comb begin : csr_port
    read_addr_o = '0;

    for (int i = Len5Cfg.ISSUE_WIDTH-1; i >= 0; i--) begin
      if (csr_read[i]) read_addr_o = iq_data_out[i].data.instr.i.imm11;
    end
  end

  always_comb begin : csr_interlock
    csr_effects_t older;
    logic selected, pending_value;

    older    = pending_i.effects;
    selected = 1'b0;

    // Only older effects on this CSR block its read. Unrelated traffic can
    // remain in flight, including earlier instructions of this issue bundle.
    for (int i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin
      unique case (iq_data_out[i].data.instr.i.imm11)
        instr_pkg::CSR_FFLAGS, instr_pkg::CSR_FCSR: pending_value = older.fp;
        instr_pkg::CSR_HPMCOUNTER3: pending_value = Len5Cfg.LEN5_CSR_HPMCOUNTERS_EN && older.jumps;
        instr_pkg::CSR_HPMCOUNTER4: pending_value = Len5Cfg.LEN5_CSR_HPMCOUNTERS_EN && older.branches;
        instr_pkg::CSR_HPMCOUNTER5: pending_value = Len5Cfg.LEN5_CSR_HPMCOUNTERS_EN && older.loads;
        instr_pkg::CSR_HPMCOUNTER6: pending_value = Len5Cfg.LEN5_CSR_HPMCOUNTERS_EN && older.stores;
        default: pending_value = 1'b0;
      endcase

      csr_hold[i] = csr_read[i] && (selected || csr_busy_i || pending_value);

      older.fp       |= comm_data_o[i].comm_type == COMM_TYPE_FP;
      older.jumps    |= comm_data_o[i].comm_type == COMM_TYPE_JUMP;
      older.branches |= comm_data_o[i].comm_type == COMM_TYPE_BRANCH;
      older.loads    |= comm_data_o[i].comm_type == COMM_TYPE_LOAD;
      older.stores   |= comm_data_o[i].comm_type == COMM_TYPE_STORE;

      selected |= csr_read[i];
    end
  end

  // Issue control unit
  // ------------------
  // The CU observes the registered queue head, never a next-head preview.
  issue_cu u_issue_cu (
    .clk_i              (clk_i),
    .rst_ni             (rst_ni),
    .flush_i            (flush_i),
    .mis_flush_o        (cu_mis_flush),
    .issue_type_i       (issue_data[0].issue_type),
    .issue_valid_i      (iq_valid[0]),
    .issue_accepted_i   (issue_grant[0]),
    .issue_rs1_ready_i  (rs1_forwarded[0].ready),
    .issue_enable_o     (cu_issue_enable),
    .issue_special_o    (cu_issue_special),
    .issue_stall_pop_o  (cu_stall_pop),
    .ex_mis_i           (ex_mis_i),
    .comm_resume_i      (comm_resume_i)
  );

  // A non-allocating stall token is consumed only by its own resume event.
  assign iq_accepted = issue_grant | {{(Len5Cfg.ISSUE_WIDTH-1){1'b0}}, cu_stall_pop && iq_valid[0]};

  // Issue grants
  // ------------
  // Only the head can use the CU's serialized dispatch path.
  assign special_grant = cu_issue_special && iq_valid[0] && comm_ready_i[0];

  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_grants
    logic older_accepted, offer, granted;

    // Each EU offer waits for all older grants, independently of its own ready.
    if (i == 0) begin : gen_head
      assign older_accepted = 1'b1;
      assign granted        = (offer && ex_ready_i[i]) || special_grant;
    end else begin : gen_younger
      assign older_accepted = gen_grants[i-1].granted;
      assign granted        = offer && ex_ready_i[i];
    end

    assign offer          = cu_issue_enable && ex_req_o[i] && comm_ready_i[i] && older_accepted && !csr_hold[i];
    assign ex_valid_o[i]  = offer;
    assign issue_grant[i] = granted;
  end

  // -------------
  // OPERAND FETCH
  // -------------
  // The IQ selects the youngest earlier accepted producer in the bundle.
  // Other sources use the pre-allocation map and both writeback bypasses.
  assign comm_valid_o = issue_grant;

  logic [Len5Cfg.ISSUE_WIDTH-1:0]           indirect_jump;
  logic [Len5Cfg.ISSUE_WIDTH-1:0][XLEN-1:0] issue_imm;

  // Operand lookup
  // --------------
  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_operand_lookup
    assign indirect_jump[i] = issue_data[i].assigned_eu == EU_BRANCH_UNIT &&
        issue_data[i].eu_ctl.bu inside {BU_JALR, BU_RET};
    assign issue_imm[i] = indirect_jump[i] ? XLEN'(signed'(issue_data[i].instr.i.imm11)) :
        issue_data[i].imm_value;

    assign operand_serializing[i] = issue_data[i].issue_type inside
        {ISSUE_TYPE_CSR, ISSUE_TYPE_STALL, ISSUE_TYPE_WFI, ISSUE_TYPE_EXCEPT};
    assign ex_req_o[i]      = iq_valid[i] && !operand_serializing[i];
    assign issue_write_o[i] = iq_valid[i] && (issue_data[i].dispatch.int_rd_write || issue_data[i].dispatch.fp_rd_write);

    assign src_arch_o[i][0] = {issue_data[i].rs1_sel == RS1_SEL_FP, issue_data[i].instr.r.rs1};
    assign src_arch_o[i][1] = {issue_data[i].rs2_sel == RS2_SEL_FP, issue_data[i].instr.r.rs2};
    assign src_arch_o[i][2] = {1'b1, issue_data[i].instr.r4.rs3};

    always_comb begin : select_sources
      rs1_base[i] = '{ready: 1'b1, default: '0};
      rs2_base[i] = '{ready: 1'b1, default: '0};
      rs3_base[i] = '{ready: 1'b1, default: '0};

      case (issue_data[i].rs1_sel)
        RS1_SEL_INT, RS1_SEL_FP: rs1_base[i] = src_i[i][0];
        RS1_SEL_PC: rs1_base[i].value = issue_data[i].curr_pc;
        default: ;
      endcase

      case (issue_data[i].rs2_sel)
        RS2_SEL_INT, RS2_SEL_FP: rs2_base[i] = src_i[i][1];
        RS2_SEL_IMM: rs2_base[i].value = issue_imm[i];
        default: ;
      endcase

      if (csr_read[i]) begin
        rs1_base[i].value = read_data_i;

        // All earlier lanes of a granted read are accepted on this edge.
        if (read_addr_o inside {instr_pkg::CSR_MINSTRET, instr_pkg::CSR_INSTRET}) begin
          rs1_base[i].value = read_data_i + XLEN'(pending_i.total) + XLEN'(i);
        end
      end

      if (issue_data[i].rs3_sel == RS3_SEL_FP) rs3_base[i] = src_i[i][2];
    end
  end

  // Operand dependencies and forwarding
  // -----------------------------------
  issue_dependencies #(
    .Len5Cfg(Len5Cfg)
  ) u_issue_dependencies (
    .head_idx_i      (iq_head_idx),
    .rs1_dep_i       (rs1_dep),
    .rs2_dep_i       (rs2_dep),
    .rs3_dep_i       (rs3_dep),
    .issue_valid_i   (iq_valid),
    .issue_grant_i   (issue_grant),
    .issue_rob_idx_i (comm_tail_idx_i),
    .rs1_i           (rs1_base),
    .rs2_i           (rs2_base),
    .rs3_i           (rs3_base),
    .rs1_o           (rs1_forwarded),
    .rs2_o           (rs2_forwarded),
    .rs3_o           (rs3_forwarded),
    .rs1_bundle_o    (rs1_bundle),
    .rs2_bundle_o    (rs2_bundle),
    .rs3_bundle_o    (rs3_bundle)
  );

  // Only register CSR operations consume this operand. Immediate CSR operations
  // use the rs1 field of the retiring instruction in the CSR file.
  assign comm_operand_o = rs1_forwarded[0].value;

  // -----------------
  // OUTPUT EVALUATION
  // -----------------

  // Dispatch data
  // -------------
  // Fetch stage
  assign fetch_mis_flush_o = cu_mis_flush;

  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_dispatch_data
    assign ex_assigned_eu_o[i] = issue_data[i].assigned_eu;
    assign ex_eu_ctl_o[i]      = issue_data[i].eu_ctl;
    assign ex_frm_o[i]         = issue_data[i].instr.r4.funct3;
    assign ex_rs1_o[i]         = rs1_forwarded[i];
    // Indirect branches use only rs1 and the decoded immediate to compute the actual target.
    assign ex_rs2_o[i]         = indirect_jump[i] ?
        '{ready: 1'b1, rob_idx: '0, value: issue_data[i].imm_value} : rs2_forwarded[i];
    assign ex_rs3_o[i]         = rs3_forwarded[i];
    assign ex_imm_value_o[i]   = issue_imm[i];
    assign ex_rob_idx_o[i]     = comm_tail_idx_i[i];
    assign ex_curr_pc_o[i]     = issue_data[i].curr_pc;
    assign ex_pred_taken_o[i]  = issue_data[i].pred_taken;
  end

  // ROB allocation
  // --------------
  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_commit_data
    comm_type_t comm_type;

    // Integer destinations of FP comparisons and conversions also accrue flags.
    // FCLASS and raw FP-to-integer moves retire as plain integer operations.
    always_comb begin : retirement_class
      unique case (issue_data[i].issue_type)
        ISSUE_TYPE_INT, ISSUE_TYPE_LUI, ISSUE_TYPE_FP: begin
          if (issue_data[i].assigned_eu == EU_LSU) comm_type = COMM_TYPE_LOAD;
          else if (issue_data[i].assigned_eu == EU_FPU &&
                   !(issue_data[i].eu_ctl.fpu inside {FPU_CLASS_S, FPU_CLASS_D, FPU_MV_X_W, FPU_MV_X_D}))
            comm_type = COMM_TYPE_FP;
          else comm_type = COMM_TYPE_INT_RF;
        end
        ISSUE_TYPE_STORE:  comm_type = COMM_TYPE_STORE;
        ISSUE_TYPE_BRANCH: comm_type = COMM_TYPE_BRANCH;
        ISSUE_TYPE_JUMP:   comm_type = COMM_TYPE_JUMP;
        ISSUE_TYPE_CSR: begin
          // MRET is the only serialized CSR operation with funct3 zero.
          if (iq_data_out[i].data.issue_type == ISSUE_TYPE_STALL) comm_type = COMM_TYPE_FENCE;
          else if (issue_data[i].instr.r.funct3 == '0) comm_type = COMM_TYPE_MRET;
          else comm_type = COMM_TYPE_CSR;
        end
        ISSUE_TYPE_EXCEPT: comm_type = COMM_TYPE_EXCEPT;
        default:           comm_type = COMM_TYPE_NONE;  // Non-allocating stall tokens.
      endcase
    end

    assign comm_instr_o[i]          = issue_data[i].instr;
    assign comm_ras_checkpoint_o[i] = iq_data_out[i].ras_checkpoint;
    assign comm_bp_meta_o[i]        = iq_data_out[i].bp_meta;
    assign comm_history_ptr_o[i]    = iq_data_out[i].history_ptr;
    assign comm_cfi_id_o[i]         = iq_data_out[i].cfi_id;

    assign comm_data_o[i].instr_pc  = issue_data[i].curr_pc;
    assign comm_data_o[i].rd_idx    = issue_data[i].instr.r.rd;
    assign comm_data_o[i].comm_type = comm_type;
    assign comm_data_o[i].res_ready = (i == 0) && cu_issue_special && iq_valid[0];
    assign comm_data_o[i].rd_upd    = issue_write_o[i];
    assign comm_data_o[i].rd_fp     = issue_data[i].dispatch.fp_rd_write;

    // Only faults carry a cause at allocation. Execution supplies FP flags later.
    assign comm_data_o[i].result.exception_or_redirect = issue_data[i].except_raised;
    assign comm_data_o[i].result.payload = issue_data[i].except_raised ? issue_data[i].except_code : '0;
  end

  // ------------
  // DEBUG CHECKS
  // ------------
`ifndef SYNTHESIS
  for (genvar i = 0; i < Len5Cfg.ISSUE_WIDTH; i++) begin : gen_check_dispatch
    always @(posedge clk_i) begin
      if (rst_ni) begin
        assert (!ex_valid_o[i] || (comm_ready_i[i] && !iq_flush && !ex_mis_i))
        else $error("execution offer without ROB capacity or during recovery");
        assert (!issue_grant[i] || (comm_ready_i[i] && !iq_flush && !ex_mis_i))
        else $error("dispatch without ROB capacity or during recovery");
        assert (!issue_grant[i] || ((!rs1_dep[i].valid || rs1_bundle[i]) &&
            (!rs2_dep[i].valid || rs2_bundle[i]) && (!rs3_dep[i].valid || rs3_bundle[i])))
        else $error("accepted queue dependency requires an older granted producer");
        assert ((ex_valid_o[i] && ex_ready_i[i]) ==
                  (issue_grant[i] && cu_issue_enable))
        else $error("execution acceptance and ROB allocation disagree");
      end
    end

    if (i > 0) begin : gen_check_prefix
      always @(posedge clk_i) begin
        if (rst_ni)
          assert (!ex_valid_o[i] || issue_grant[i-1])
          else $error("execution offer bypassed older lane");
        if (rst_ni) begin
          assert (!issue_grant[i] || issue_grant[i-1])
          else $error("younger instruction bypassed a blocked issue lane");
        end
      end
    end
  end
`endif  /* SYNTHESIS */

endmodule
