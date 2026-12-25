// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
// Type expressions, evaluated in each module with its selected Len5Cfg.
`ifndef LEN5_TYPEDEF_SVH_
`define LEN5_TYPEDEF_SVH_

// --------
// FRONTEND
// --------

// Prediction and target selection
// -------------------------------
`define LEN5_L1_WAY_T(Cfg) logic [(Cfg.BP.L1_EN && Cfg.BP.L1_WAYS > 1 ? $clog2(Cfg.BP.L1_WAYS) : 1)-1:0]
`define LEN5_FETCH_PRED_T(Cfg) struct packed { \
  logic [len5_pkg::XLEN-1:0] first_pc; \
  fetch_pkg::aligned_pc_t indirect_target; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0] taken; \
}

`define LEN5_FETCH_TARGETS_T(Cfg) struct packed { \
  fetch_pkg::aligned_pc_t wide_data; \
  fetch_pkg::short_offset_t short_data; \
  logic [(Cfg.LEN5_MULTIPLE_ISSUES > 1 ? Cfg.LEN5_MULTIPLE_ISSUES_BITS : 1)-1:0] alternate_slot; \
  fetch_pkg::target_format_t format; \
}

`define LEN5_FETCH_STEERING_T(Cfg, TargetsT) struct packed { \
  TargetsT targets; \
  logic [(Cfg.LEN5_MULTIPLE_ISSUES > 1 ? Cfg.LEN5_MULTIPLE_ISSUES_BITS : 1)-1:0] first_slot; \
  logic first_taken; \
  logic first_indirect; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0] branch_taken; \
}

  // Memory interface response
  // -------------------------
`define LEN5_MEM_IF_ANS_REG_T(Cfg, SteeringT) struct packed { \
  logic [len5_pkg::XLEN-1:0] bundle_pc; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0][len5_pkg::ILEN-1:0] instr; \
  SteeringT steering; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0] l1_saved_valid; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0][1:0] l1_saved_counter; \
  `LEN5_L1_WAY_T(Cfg) l1_saved_way; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_raised; \
  len5_pkg::except_code_t [Cfg.LEN5_MULTIPLE_ISSUES-1:0] except_code; \
  logic [Cfg.LEN5_MULTIPLE_ISSUES-1:0] valid_instr; \
}

// ----------------
// PIPELINE INDICES
// ----------------

// ROB and issue queue indices
// ---------------------------
// Physical block slots are independent of program order and ROB addresses.
`define LEN5_BB_IDX_T(Cfg) logic [(Cfg.BB_DEPTH > 1 ? $clog2(Cfg.BB_DEPTH) : 1)-1:0]
`define LEN5_BB_COUNT_T(Cfg) logic [$clog2(Cfg.BB_MAX_INSTR * (Cfg.BB_MERGE_MODE == len5_config_pkg::BB_MERGE_OFF ? 1 : Cfg.BB_DEPTH) + 1)-1:0]
`define LEN5_BB_EVENT_T(Cfg) struct packed { \
  logic active; \
  logic publish; \
  `LEN5_BB_IDX_T(Cfg) head; \
  logic redirect; \
  `LEN5_BB_IDX_T(Cfg) restart; \
  logic [Cfg.BB_DEPTH-1:0] kill; \
  logic reclaim; \
  `LEN5_BB_IDX_T(Cfg) released; \
  logic combine; \
  `LEN5_BB_IDX_T(Cfg) absorbed; \
  `LEN5_BB_IDX_T(Cfg) survivor; \
}

`define LEN5_ROB_IDX_T(Cfg) logic [Cfg.ROB_IDX_LEN-1:0]

`define LEN5_ISSUE_COUNT_T(Cfg) logic [(Cfg.ISSUE_WIDTH > 0 ? $clog2(Cfg.ISSUE_WIDTH + 1) : 1)-1:0]

`define LEN5_IQ_IDX_T(Cfg) logic [(Cfg.IQ_IDX_LEN > 0 ? Cfg.IQ_IDX_LEN : 1)-1:0]

`define LEN5_IQ_DEP_T(Cfg) struct packed { \
logic valid; \
`LEN5_IQ_IDX_T(Cfg) idx; \
}

// -----------------
// BRANCH PREDICTION
// -----------------

// Control flow IDs and history
// ----------------------------
`define LEN5_CFI_ID_T(Cfg) logic [Cfg.CFI_ID_BITS-1:0]
`define LEN5_BP_HISTORY_T(Cfg) logic [(Cfg.BP.DIR_PRED != len5_config_pkg::BP_OFF ? Cfg.BP.HISTORY_BITS : 1)-1:0]
`define LEN5_BP_PTR_T(Cfg) logic [(Cfg.BP.DIR_PRED != len5_config_pkg::BP_OFF && Cfg.BP.HISTORY_CAPACITY > 1 ? $clog2(Cfg.BP.HISTORY_CAPACITY) : 1)-1:0]
`define LEN5_BP_RESOLVE_T(Cfg) struct packed { \
  logic valid; \
  `LEN5_BP_PTR_T(Cfg) ptr; \
  logic taken; \
}
`define LEN5_BP_COUNTER_T(Cfg) logic [(Cfg.BP.DIR_PRED != len5_config_pkg::BP_OFF ? Cfg.BP.DIR_CTR_BITS : 1)-1:0]

// Return address stack
// --------------------
`define LEN5_RAS_SP_T(Cfg) logic [(Cfg.BP.RAS_EN && Cfg.RAS_DEPTH > 1 ? $clog2(Cfg.RAS_DEPTH) : 1)-1:0]
`define LEN5_RAS_COUNT_T(Cfg) logic [(Cfg.BP.RAS_EN ? $clog2(Cfg.RAS_DEPTH+1) : 1)-1:0]
`define LEN5_RAS_CHECKPOINT_T(Cfg) struct packed { \
  logic action; \
  `LEN5_RAS_SP_T(Cfg) sp; \
  `LEN5_RAS_COUNT_T(Cfg) count; \
  logic [((Cfg.BP.RAS_EN) ? len5_pkg::ALEN : 1)-1:0] top; \
  logic top_valid; \
  logic committed; \
  logic [(Cfg.BP.RAS_EN ? Cfg.CFI_ID_BITS : 1)-1:0] writer; \
}

// Predictor training metadata
// ---------------------------
`define LEN5_BP_TAGE_N_T(Cfg) logic [(Cfg.BP.DIR_PRED == len5_config_pkg::BP_TAGE && Cfg.BP.TAGE_N > 1 ? $clog2(Cfg.BP.TAGE_N) : 1)-1:0]
`define LEN5_BP_META_T(Cfg) struct packed { \
  logic l1_valid; \
  logic [1:0] l1_counter; \
  `LEN5_L1_WAY_T(Cfg) l1_way; \
  logic dir_valid; \
  `LEN5_BP_COUNTER_T(Cfg) dir_counter; \
  logic tage_provider_valid; \
  logic tage_alloc_valid; \
  logic tage_direction; \
  logic tage_alternate_differs; \
  `LEN5_BP_TAGE_N_T(Cfg) tage_provider; \
  `LEN5_BP_TAGE_N_T(Cfg) tage_alloc; \
  logic [len5_config_pkg::tage_training_width(Cfg.BP.DIR_PRED, Cfg.BP.TAGE_N, Cfg.BP.TAGE_TABLES, len5_config_pkg::TAGE_COUNTER)-1:0] tage_counter; \
  logic [len5_config_pkg::tage_training_width(Cfg.BP.DIR_PRED, Cfg.BP.TAGE_N, Cfg.BP.TAGE_TABLES, len5_config_pkg::TAGE_USEFUL)-1:0] tage_useful; \
}

// ------------------
// EXECUTION PIPELINE
// ------------------

// Branch execution and writeback
// ------------------------------
`define LEN5_BRANCH_EXEC_T(Cfg) struct packed { \
  logic valid; \
  logic fault; \
  logic conditional; \
  `LEN5_ROB_IDX_T(Cfg) rob_idx; \
  logic taken; \
}
// The writeback ROB tag follows the elaborated ROB index type.
`define LEN5_BRANCH_WRITEBACK_T(RobIdxT) struct packed { \
  logic valid; \
  RobIdxT rob_idx; \
  logic [len5_pkg::ALEN-1:0] pc; \
  logic [len5_pkg::ALEN-1:0] target; \
  logic taken; \
}

// Common data bus and operands
// ----------------------------
`define LEN5_CDB_DATA_T(Cfg) struct packed { \
`LEN5_ROB_IDX_T(Cfg)        rob_idx; \
logic [len5_pkg::XLEN-1:0] res_value; \
logic            except_raised; \
len5_pkg::except_code_t    except_code; \
expipe_pkg::flags_t          flags; \
}

`define LEN5_OP_DATA_T(Cfg) struct packed { \
logic            ready; \
`LEN5_ROB_IDX_T(Cfg)        rob_idx; \
logic [len5_pkg::XLEN-1:0] value; \
}

// ----------------
// MEMORY INTERFACE
// ----------------

// Address generation
// ------------------
`define LEN5_ADDER_REQ_T(Cfg) struct packed { \
logic [Cfg.BUFF_IDX_LEN-1:0] tag; \
expipe_pkg::ldst_width_t             ls_type; \
logic [len5_pkg::XLEN-1:0]         base; \
logic [len5_pkg::XLEN-1:0]         offs; \
}

`define LEN5_ADDER_ANS_T(Cfg) struct packed { \
logic [Cfg.BUFF_IDX_LEN-1:0] tag; \
logic [len5_pkg::XLEN-1:0]         result; \
logic                    except_raised; \
len5_pkg::except_code_t            except_code; \
}

// Memory requests and responses
// -----------------------------
`define LEN5_MEM_REQ_T(Cfg) struct packed { \
logic [Cfg.BUFF_IDX_LEN-1:0]   tag; \
memory_pkg::mem_acc_t acc_type; \
expipe_pkg::ldst_width_t               ls_type; \
logic [len5_pkg::XLEN-1:0] addr; \
logic [len5_pkg::XLEN-1:0] value; \
}

`define LEN5_MEM_ANS_T(Cfg) struct packed { \
logic [Cfg.BUFF_IDX_LEN-1:0]   tag; \
memory_pkg::mem_acc_t acc_type; \
logic [len5_pkg::XLEN-1:0] addr; \
logic [len5_pkg::XLEN-1:0] value; \
logic                      except_raised; \
len5_pkg::except_code_t              except_code; \
}

`endif
