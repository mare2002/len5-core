// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"
// Public-port adapter for the production fetch prediction unit.
module early_jump_tb #(
    parameter logic [31:0] BOOT_PC_HI = 32'((0) >> 32),
    parameter logic [31:0] BOOT_PC_LO = 32'(0),
    parameter longint unsigned BOOT_PC = {BOOT_PC_HI, BOOT_PC_LO},
    parameter int unsigned BOOT_VM_MODE = int'(len5_config_pkg::DEFAULT_LEN5_CFG.BOOT_VM_MODE),
    parameter int unsigned LEN5_MULTIPLE_ISSUES = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_MULTIPLE_ISSUES,
    parameter int unsigned ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.ISSUE_WIDTH,
    parameter bit ISSUE_DECODE_SPILL_EN = len5_config_pkg::DEFAULT_LEN5_CFG.ISSUE_DECODE_SPILL_EN,
    parameter bit ALU_USE_FIFO = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_USE_FIFO,
    parameter int unsigned ALU_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_FIFO_DEPTH,
    parameter int unsigned ALU_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_ISSUE_WIDTH,
    parameter bit MULT_USE_FIFO = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_USE_FIFO,
    parameter int unsigned MULT_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_FIFO_DEPTH,
    parameter int unsigned MULT_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_ISSUE_WIDTH,
    parameter bit DIV_USE_FIFO = len5_config_pkg::DEFAULT_LEN5_CFG.DIV_USE_FIFO,
    parameter int unsigned DIV_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.DIV_FIFO_DEPTH,
    parameter int unsigned DIV_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.DIV_ISSUE_WIDTH,
    parameter bit FPU_USE_FIFO = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_USE_FIFO,
    parameter int unsigned FPU_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_FIFO_DEPTH,
    parameter int unsigned FPU_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_ISSUE_WIDTH,
    parameter bit BU_USE_FIFO = len5_config_pkg::DEFAULT_LEN5_CFG.BU_USE_FIFO,
    parameter int unsigned BU_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.BU_FIFO_DEPTH,
    parameter int unsigned BU_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.BU_ISSUE_WIDTH,
    parameter bit LSU_USE_FIFO = len5_config_pkg::DEFAULT_LEN5_CFG.LSU_USE_FIFO,
    parameter int unsigned LSU_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.LSU_FIFO_DEPTH,
    parameter int unsigned LSU_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.LSU_ISSUE_WIDTH,
    parameter int unsigned LDBUFF_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.LDBUFF_ISSUE_WIDTH,
    parameter int unsigned STBUFF_ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.STBUFF_ISSUE_WIDTH,
    parameter bit LEN5_M_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_M_EN,
    parameter bit LEN5_DIV_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_DIV_EN,
    parameter bit LEN5_F_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_F_EN,
    parameter bit LEN5_D_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_D_EN,
    parameter bit LEN5_C_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_C_EN,
    parameter bit LEN5_A_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_A_EN,
    parameter bit LEN5_STORE_LOAD_FWD_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_STORE_LOAD_FWD_EN,
    parameter int unsigned MAX_EU_N = len5_config_pkg::DEFAULT_LEN5_CFG.MAX_EU_N,
    parameter bit ONLY_DOUBLEWORD_MEM_ACCESSES = len5_config_pkg::DEFAULT_LEN5_CFG.ONLY_DOUBLEWORD_MEM_ACCESSES,
    parameter bit LEN5_CSR_HPMCOUNTERS_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_CSR_HPMCOUNTERS_EN,
    parameter logic [31:0] MMAP_MASK_HI = 32'((len5_config_pkg::DEFAULT_LEN5_CFG.MMAP_MASK) >> 32),
    parameter logic [31:0] MMAP_MASK_LO = 32'(len5_config_pkg::DEFAULT_LEN5_CFG.MMAP_MASK),
    parameter logic [63:0] MMAP_MASK = {MMAP_MASK_HI, MMAP_MASK_LO},
    parameter int unsigned BPU_HLEN = len5_config_pkg::DEFAULT_LEN5_CFG.BPU_HLEN,
    parameter int unsigned BPU_BTB_BITS = len5_config_pkg::DEFAULT_LEN5_CFG.BPU_BTB_BITS,
    parameter int unsigned RAS_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.RAS_DEPTH,
    parameter int unsigned FETCH_MEMIF_FIFO_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.FETCH_MEMIF_FIFO_DEPTH,
    parameter bit FETCH_MEM_DRAIN_ON_FLUSH = len5_config_pkg::DEFAULT_LEN5_CFG.FETCH_MEM_DRAIN_ON_FLUSH,
    parameter bit LOAD_BUFFER_DRAIN_ON_FLUSH = len5_config_pkg::DEFAULT_LEN5_CFG.LOAD_BUFFER_DRAIN_ON_FLUSH,
    parameter bit FETCH_REQ_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.FETCH_REQ_SPILL_SKIP,
    parameter bit FETCH_ANS_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.FETCH_ANS_SPILL_SKIP,
    parameter int unsigned IQ_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.IQ_DEPTH,
    parameter int unsigned LDBUFF_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.LDBUFF_DEPTH,
    parameter int unsigned STBUFF_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.STBUFF_DEPTH,
    parameter bit LSU_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.LSU_SPILL_SKIP,
    parameter bit LDBUFF_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.LDBUFF_RR_ARBITER,
    parameter bit LDBUFF_PIPE_DEP_EN = len5_config_pkg::DEFAULT_LEN5_CFG.LDBUFF_PIPE_DEP_EN,
    parameter int unsigned ALU_NUM_UNITS = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_NUM_UNITS,
    parameter int unsigned ALU_RS_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_RS_DEPTH,
    parameter bit ALU_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_SPILL_SKIP,
    parameter bit ALU_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.ALU_RR_ARBITER,
    parameter int unsigned MULT_NUM_UNITS = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_NUM_UNITS,
    parameter int unsigned MULT_RS_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_RS_DEPTH,
    parameter bit LEN5_MULT_SERIAL = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_MULT_SERIAL,
    parameter int unsigned MULT_PIPE_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_PIPE_DEPTH,
    parameter bit MULT_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.MULT_RR_ARBITER,
    parameter int unsigned DIV_NUM_UNITS = len5_config_pkg::DEFAULT_LEN5_CFG.DIV_NUM_UNITS,
    parameter int unsigned DIV_RS_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.DIV_RS_DEPTH,
    parameter bit DIV_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.DIV_RR_ARBITER,
    parameter int unsigned FPU_NUM_UNITS = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_NUM_UNITS,
    parameter int unsigned FPU_RS_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_RS_DEPTH,
    parameter bit FPU_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_RR_ARBITER,
    parameter int unsigned FPU_PIPE_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_PIPE_DEPTH,
    parameter int unsigned FPU_PIPE_CONFIG = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_PIPE_CONFIG,
    parameter bit FPU_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.FPU_SPILL_SKIP,
    parameter int unsigned BU_RS_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.BU_RS_DEPTH,
    parameter bit BU_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.BU_SPILL_SKIP,
    parameter bit BU_EX_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.BU_EX_RR_ARBITER,
    parameter bit BU_CDB_RR_ARBITER = len5_config_pkg::DEFAULT_LEN5_CFG.BU_CDB_RR_ARBITER,
    parameter bit BB_COMMIT_EN = len5_config_pkg::DEFAULT_LEN5_CFG.BB_COMMIT_EN,
    parameter int unsigned BB_MERGE_MODE = len5_config_pkg::DEFAULT_LEN5_CFG.BB_MERGE_MODE,
    parameter int unsigned BB_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.BB_DEPTH,
    parameter int unsigned BB_MAX_INSTR = len5_config_pkg::DEFAULT_LEN5_CFG.BB_MAX_INSTR,
    parameter int unsigned BB_MAX_STORES = len5_config_pkg::DEFAULT_LEN5_CFG.BB_MAX_STORES,
    parameter int unsigned PHYS_REGS = len5_config_pkg::DEFAULT_LEN5_CFG.PHYS_REGS,
    parameter int unsigned CHECKPOINT_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.CHECKPOINT_DEPTH,
    parameter int unsigned ROB_DEPTH = len5_config_pkg::DEFAULT_LEN5_CFG.ROB_DEPTH,
    parameter bit COMMIT_SPILL_SKIP = len5_config_pkg::DEFAULT_LEN5_CFG.COMMIT_SPILL_SKIP,
    parameter int unsigned BPU_INIT_C2B = int'(len5_config_pkg::DEFAULT_LEN5_CFG.BPU_INIT_C2B),
    parameter len5_config_pkg::len5_cfg Len5Cfg = len5_config_pkg::build_config(
        '{
            BOOT_VM_MODE: len5_config_pkg::boot_mode_t'(BOOT_VM_MODE),
            BOOT_PC: BOOT_PC,
            LEN5_MULTIPLE_ISSUES: LEN5_MULTIPLE_ISSUES,
            ISSUE_WIDTH: ISSUE_WIDTH,
            ISSUE_DECODE_SPILL_EN: ISSUE_DECODE_SPILL_EN,
            ALU_USE_FIFO: ALU_USE_FIFO,
            ALU_FIFO_DEPTH: ALU_FIFO_DEPTH,
            ALU_ISSUE_WIDTH: ALU_ISSUE_WIDTH,
            MULT_USE_FIFO: MULT_USE_FIFO,
            MULT_FIFO_DEPTH: MULT_FIFO_DEPTH,
            MULT_ISSUE_WIDTH: MULT_ISSUE_WIDTH,
            DIV_USE_FIFO: DIV_USE_FIFO,
            DIV_FIFO_DEPTH: DIV_FIFO_DEPTH,
            DIV_ISSUE_WIDTH: DIV_ISSUE_WIDTH,
            FPU_USE_FIFO: FPU_USE_FIFO,
            FPU_FIFO_DEPTH: FPU_FIFO_DEPTH,
            FPU_ISSUE_WIDTH: FPU_ISSUE_WIDTH,
            BU_USE_FIFO: BU_USE_FIFO,
            BU_FIFO_DEPTH: BU_FIFO_DEPTH,
            BU_ISSUE_WIDTH: BU_ISSUE_WIDTH,
            LSU_USE_FIFO: LSU_USE_FIFO,
            LSU_FIFO_DEPTH: LSU_FIFO_DEPTH,
            LSU_ISSUE_WIDTH: LSU_ISSUE_WIDTH,
            LDBUFF_ISSUE_WIDTH: LDBUFF_ISSUE_WIDTH,
            STBUFF_ISSUE_WIDTH: STBUFF_ISSUE_WIDTH,
            LEN5_M_EN: LEN5_M_EN,
            LEN5_DIV_EN: LEN5_DIV_EN,
            LEN5_F_EN: LEN5_F_EN,
            LEN5_D_EN: LEN5_D_EN,
            LEN5_C_EN: LEN5_C_EN,
            LEN5_A_EN: LEN5_A_EN,
            LEN5_STORE_LOAD_FWD_EN: LEN5_STORE_LOAD_FWD_EN,
            MAX_EU_N: MAX_EU_N,
            ONLY_DOUBLEWORD_MEM_ACCESSES: ONLY_DOUBLEWORD_MEM_ACCESSES,
            LEN5_CSR_HPMCOUNTERS_EN: LEN5_CSR_HPMCOUNTERS_EN,
            MMAP_MASK: MMAP_MASK,
            BPU_HLEN: BPU_HLEN,
            BPU_BTB_BITS: BPU_BTB_BITS,
            RAS_DEPTH: RAS_DEPTH,
            FETCH_MEMIF_FIFO_DEPTH: FETCH_MEMIF_FIFO_DEPTH,
            FETCH_MEM_DRAIN_ON_FLUSH: FETCH_MEM_DRAIN_ON_FLUSH,
            LOAD_BUFFER_DRAIN_ON_FLUSH: LOAD_BUFFER_DRAIN_ON_FLUSH,
            FETCH_REQ_SPILL_SKIP: FETCH_REQ_SPILL_SKIP,
            FETCH_ANS_SPILL_SKIP: FETCH_ANS_SPILL_SKIP,
            IQ_DEPTH: IQ_DEPTH,
            LDBUFF_DEPTH: LDBUFF_DEPTH,
            STBUFF_DEPTH: STBUFF_DEPTH,
            LSU_SPILL_SKIP: LSU_SPILL_SKIP,
            LDBUFF_RR_ARBITER: LDBUFF_RR_ARBITER,
            LDBUFF_PIPE_DEP_EN: LDBUFF_PIPE_DEP_EN,
            NUM_CDB: len5_config_pkg::DEFAULT_LEN5_USER_CFG.NUM_CDB,
            ALU_RESULT_POLICY: len5_config_pkg::DEFAULT_LEN5_USER_CFG.ALU_RESULT_POLICY,
            MULT_RESULT_POLICY: len5_config_pkg::DEFAULT_LEN5_USER_CFG.MULT_RESULT_POLICY,
            DIV_RESULT_POLICY: len5_config_pkg::DEFAULT_LEN5_USER_CFG.DIV_RESULT_POLICY,
            FPU_RESULT_POLICY: len5_config_pkg::DEFAULT_LEN5_USER_CFG.FPU_RESULT_POLICY,
            CDB_ROWS: len5_config_pkg::DEFAULT_LEN5_USER_CFG.CDB_ROWS,
            ALU_NUM_UNITS: ALU_NUM_UNITS,
            ALU_RS_DEPTH: ALU_RS_DEPTH,
            ALU_SPILL_SKIP: ALU_SPILL_SKIP,
            ALU_RR_ARBITER: ALU_RR_ARBITER,
            MULT_NUM_UNITS: MULT_NUM_UNITS,
            MULT_RS_DEPTH: MULT_RS_DEPTH,
            LEN5_MULT_SERIAL: LEN5_MULT_SERIAL,
            MULT_PIPE_DEPTH: MULT_PIPE_DEPTH,
            MULT_RR_ARBITER: MULT_RR_ARBITER,
            DIV_NUM_UNITS: DIV_NUM_UNITS,
            DIV_RS_DEPTH: DIV_RS_DEPTH,
            DIV_RR_ARBITER: DIV_RR_ARBITER,
            FPU_NUM_UNITS: FPU_NUM_UNITS,
            FPU_RS_DEPTH: FPU_RS_DEPTH,
            FPU_RR_ARBITER: FPU_RR_ARBITER,
            FPU_PIPE_DEPTH: FPU_PIPE_DEPTH,
            FPU_PIPE_CONFIG: FPU_PIPE_CONFIG,
            FPU_SPILL_SKIP: FPU_SPILL_SKIP,
            BU_RS_DEPTH: BU_RS_DEPTH,
            BU_SPILL_SKIP: BU_SPILL_SKIP,
            BU_EX_RR_ARBITER: BU_EX_RR_ARBITER,
            BU_CDB_RR_ARBITER: BU_CDB_RR_ARBITER,
            BB_COMMIT_EN: BB_COMMIT_EN,
            BB_MERGE_MODE: BB_MERGE_MODE,
            BB_DEPTH: BB_DEPTH,
            BB_MAX_INSTR: BB_MAX_INSTR,
            BB_MAX_STORES: BB_MAX_STORES,
            BB_DMEM_BASE: len5_config_pkg::DEFAULT_LEN5_CFG.BB_DMEM_BASE,
            BB_DMEM_SIZE: len5_config_pkg::DEFAULT_LEN5_CFG.BB_DMEM_SIZE,
            BB_LEGACY_MEM: len5_config_pkg::DEFAULT_LEN5_CFG.BB_LEGACY_MEM,
            BB_SERIAL_ADDR: len5_config_pkg::DEFAULT_LEN5_CFG.BB_SERIAL_ADDR,
            BB_EXIT_ADDR: len5_config_pkg::DEFAULT_LEN5_CFG.BB_EXIT_ADDR,
            PHYS_REGS: PHYS_REGS,
            CHECKPOINT_DEPTH: CHECKPOINT_DEPTH,
            ROB_DEPTH: ROB_DEPTH,
            COMMIT_SPILL_SKIP: COMMIT_SPILL_SKIP,
            BPU_INIT_C2B: 2'(BPU_INIT_C2B),
            BP: len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG
        }
    )
) (
    input logic clk_i,
    rst_ni,
    flush_i,
    instr_valid_i,
    issue_ready_i,
    input logic call_confirm_i,
    ret_confirm_i,
    input logic [63:0] res_link_addr_i,
    early_jump_target_i,
    input logic [31:0] words_i[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input logic [63:0] pred_pc_i[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input logic [63:0] pred_target_i[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input fetch_pkg::cfi_kind_t pred_kind_i[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input `LEN5_CFI_ID_T(Len5Cfg) ras_action_id_i,
    input `LEN5_CFI_ID_T(Len5Cfg) ras_safe_frontier_i,
    input logic ras_restore_i,
    input `LEN5_RAS_SP_T(Len5Cfg) ras_restore_sp_i,
    input `LEN5_RAS_COUNT_T(Len5Cfg) ras_restore_count_i,
    input logic [63:0] ras_restore_top_i,
    input logic ras_restore_top_valid_i,
    input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] pred_hit_i,
    pred_taken_i,
    valid_instr_i,
    output logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] valid_instr_o,
    issue_hit_o,
    issue_taken_o,
    output logic [63:0] issue_pc_o[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [63:0] issue_target_o[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic redirect_valid_o,
    discard_younger_o,
    output logic [63:0] redirect_pc_o,
    output logic [31:0] config_issues_o,
    config_depth_o,
    config_xlen_o,
    config_alen_o,
    config_ilen_o
);
  len5_pkg::instr_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instructions;
  fetch_pkg::prediction_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] predictions, issue_predictions;
  fetch_pkg::cfi_kind_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] prediction_kinds;
  `LEN5_RAS_CHECKPOINT_T(Len5Cfg) unused_ras_checkpoint;
  `LEN5_RAS_CHECKPOINT_T(Len5Cfg) restore_checkpoint;
  assign restore_checkpoint = '{sp: ras_restore_sp_i, count: ras_restore_count_i,
      top: ras_restore_top_i, top_valid: ras_restore_top_valid_i, committed: 1'b1, default: '0};
  logic [$clog2(Len5Cfg.LEN5_MULTIPLE_ISSUES+1)-1:0] unused_history_count;
  logic unused_history_taken;
  fetch_pkg::short_prediction_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] compact_pred;
  logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] selected_taken;
  fetch_pkg::aligned_pc_t selected_indirect;
  for (genvar k = 0; k < Len5Cfg.LEN5_MULTIPLE_ISSUES; k++) begin : gen_lanes
    assign instructions[k].raw   = words_i[k];
    assign predictions[k].pc     = pred_pc_i[k];
    assign predictions[k].target = pred_target_i[k];
    assign prediction_kinds[k] = pred_kind_i[k];
    assign predictions[k].hit    = pred_hit_i[k];
    assign predictions[k].taken  = pred_taken_i[k];
    assign compact_pred[k] = '{hit: predictions[k].hit, taken: predictions[k].taken,
        kind: prediction_kinds[k],
        offset: fetch_pkg::short_offset_t'((predictions[k].target - predictions[k].pc) >> 2)};
    assign issue_predictions[k] = '{pc: pred_pc_i[0] + 64'(4*k),
        hit: selected_taken[k], taken: selected_taken[k], target: !selected_taken[k] ? '0 :
        tb_fetch_pkg::cfi_kind(instructions[k]) == fetch_pkg::CF_JALR ? {selected_indirect, 2'b0} :
        redirect_pc_o};
    assign issue_pc_o[k]         = issue_predictions[k].pc;
    assign issue_target_o[k]     = issue_predictions[k].target;
    assign issue_hit_o[k]        = issue_predictions[k].hit;
    assign issue_taken_o[k]      = issue_predictions[k].taken;
  end
  assign config_issues_o = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  assign config_depth_o  = Len5Cfg.RAS_DEPTH;
  assign config_xlen_o   = len5_pkg::XLEN;
  assign config_alen_o   = len5_pkg::ALEN;
  assign config_ilen_o   = len5_pkg::ILEN;
  // Retain the existing driver input while the cycle-exact oracle is migrated.
  logic unused_legacy_feedback;
  assign unused_legacy_feedback = ^{early_jump_target_i, call_confirm_i, ret_confirm_i, res_link_addr_i};

  typedef `LEN5_FETCH_TARGETS_T(Len5Cfg) targets_t;
  typedef `LEN5_FETCH_STEERING_T(Len5Cfg, targets_t) steering_t;
  steering_t steering;
  localparam int N = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  logic [(N > 1 ? $clog2(N) : 1)-1:0] first_slot;
  logic first_taken;
  logic [63:0] followed;
  always_comb begin
    followed = predictions[0].pc + 4*N;
    first_slot = '0;
    first_taken = 0;
    for (int i = 0; i < N; i++) begin
      if (valid_instr_i[i] && predictions[i].hit && predictions[i].taken) begin
        first_slot = $bits(first_slot)'(i);
        first_taken = 1;
        followed = tb_fetch_pkg::short_target(predictions[i].pc, compact_pred[i].offset);
        break;
      end
    end
  end
  fetch_target_encoder #(.Len5Cfg(Len5Cfg)) u_encoder (
    .active_i(valid_instr_i), .primary_i(compact_pred), .l0_i('0), .extended_i('0),
    .extended_target_i('0), .first_taken_i(first_taken), .first_slot_i(first_slot),
    .first_pred_i(compact_pred[first_slot]), .first_extended_i(1'b0),
    .followed_i(fetch_pkg::aligned_pc_t'(followed >> 2)), .steering_o(steering)
  );

  fetch_prediction_unit #(
      .Len5Cfg(Len5Cfg)
  ) dut (
      .clk_i              (clk_i),
      .rst_ni             (rst_ni),
      .flush_i            (flush_i),
      .instr_i            (instructions),
      .instr_valid_i      (instr_valid_i),
      .issue_ready_i      (issue_ready_i),
      .bundle_pc_i        (pred_pc_i[0]),
      .steering_i         (steering),
      .dir_valid_i        ('0),
      .dir_taken_i        ('0),
      .history_count_o    (unused_history_count),
      .history_taken_o    (unused_history_taken),
      .valid_instr_i      (valid_instr_i),
      .valid_instr_o      (valid_instr_o),
      .except_raised_i('0),
      .action_id_i        (ras_action_id_i),
      .safe_frontier_i    (ras_safe_frontier_i),
      .restore_ras_i      (ras_restore_i),
      .restore_cut_i      (ras_safe_frontier_i),
      .restore_ras_checkpoint_i(restore_checkpoint),
      .ras_checkpoint_o   (unused_ras_checkpoint),
      .taken_o            (selected_taken),
      .indirect_target_o  (selected_indirect),
      .redirect_valid_o,
      .discard_younger_o,
      .redirect_pc_o
  );
endmodule
