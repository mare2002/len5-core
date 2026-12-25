// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"
// Public dynamic ports and static elaboration constants only.
module fetch_stage_tb #(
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
            FETCH_MEMIF_FIFO_DEPTH: MEM_DEPTH,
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
    ),
    parameter int unsigned MEM_DEPTH = 2
) (
    input logic clk_i,
    rst_ni,
    flush_i,
    flush_bpu_i,
    input logic instr_ready_i,
    instr_valid_i,
    issue_ready_i,
    input logic bu_bpu_valid_i,
    bu_pcgen_valid_i,
    bu_call_confirm_i,
    bu_ret_confirm_i,
    input logic res_taken_i,
    res_mispredict_i,
    comm_except_raised_i,
    input logic [63:0] res_pc_i,
    res_target_i,
    bu_link_addr_i,
    comm_except_pc_i,
    input logic train_valid_i,
    input logic [1:0] train_kind_i,
    input logic [63:0] train_pc_i,
    input logic [63:0] train_target_i,
    input logic train_taken_i,
    input logic train_dir_valid_i,
    input `LEN5_BP_PTR_T(Len5Cfg) train_history_ptr_i,
    output logic [$clog2(Len5Cfg.BP.DIR_ROWS)-1:0] train_row_o,
    input logic [1:0] train_counter_i,
    input logic train_l1_valid_i,
    input `LEN5_L1_WAY_T(Len5Cfg) train_way_i,
    input logic [1:0] train_l1_counter_i,
    input logic recovery_i,
    input logic [Len5Cfg.CFI_ID_BITS-1:0] recovery_cut_i,
    input `LEN5_BP_PTR_T(Len5Cfg) recovery_ptr_i,
    input logic recovery_resolve_i,
    input logic recovery_taken_i,
    input logic [Len5Cfg.CFI_ID_BITS-1:0] safe_cfi_i,
    input `LEN5_RAS_SP_T(Len5Cfg) recovery_sp_i,
    input `LEN5_RAS_COUNT_T(Len5Cfg) recovery_count_i,
    input logic recovery_top_valid_i,
    input logic [63:0] recovery_top_i,
    input logic [Len5Cfg.CFI_ID_BITS-1:0] recovery_writer_i,
    input logic [31:0] instr_words_i[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input logic [4:0] instr_causes_i[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] instr_except_raised_i,
    output logic instr_valid_o,
    instr_ready_o,
    instr_we_o,
    issue_valid_o,
    output logic predecode_discard_younger_o,
    bu_pcgen_ready_o,
    output logic [63:0] instr_addr_o,
    output logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_valid_instr_o,
    output logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] issue_hit_o,
    issue_taken_o,
    issue_except_raised_o,
    output logic [63:0] issue_pc_o[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [63:0] issue_target_o[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [31:0] issue_words_o[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [4:0] issue_causes_o[Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [31:0] config_issues_o,
    config_depth_o,
    config_xlen_o,
    config_ilen_o,
    output logic [31:0] config_hlen_o,
    config_btb_bits_o,
    config_initial_o,
    config_ras_depth_o,
    output logic [31:0] config_req_skip_o,
    config_ans_skip_o,
    config_cause_bits_o,
    output logic config_drain_on_flush_o,
    output logic [63:0] config_boot_o,
    output logic [31:0] config_cfi_bits_o
);
  initial begin : check_configuration
    if (MEM_DEPTH == 0 || (MEM_DEPTH & (MEM_DEPTH - 1)) != 0)
      $fatal(1, "Fetch completion queue requires a positive power-of-two capacity");
  end
  localparam int N = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  logic                   [N-1:0][31:0] words;
  len5_pkg::instr_t       [N-1:0]       instructions;
  `LEN5_FETCH_PRED_T(Len5Cfg) predictions;
  len5_pkg::except_code_t [N-1:0] causes, output_causes;
  fetch_pkg::resolution_t resolution;
  assign resolution = {res_pc_i, res_mispredict_i, res_taken_i, res_target_i};
  for (genvar k = 0; k < N; k++) begin : gen_lanes
    assign words[k]          = instr_words_i[k];
    assign causes[k]         = len5_pkg::except_code_t'(instr_causes_i[k]);
    assign issue_pc_o[k]     = (predictions.first_pc + 64'(4*k));
    assign issue_target_o[k] = !predictions.taken[k] ? '0 :
        tb_fetch_pkg::cfi_kind(instructions[k]) == fetch_pkg::CF_JALR ? {predictions.indirect_target, 2'b0} :
        issue_pc_o[k] + tb_fetch_pkg::cfi_displacement(instructions[k], tb_fetch_pkg::cfi_kind(instructions[k]));
    assign issue_hit_o[k]    = predictions.taken[k];
    assign issue_taken_o[k]  = predictions.taken[k];
    assign issue_words_o[k]  = instructions[k].raw;
    assign issue_causes_o[k] = output_causes[k];
  end
  assign config_issues_o     = N;
  assign config_depth_o      = MEM_DEPTH;
  assign config_xlen_o       = len5_pkg::XLEN;
  assign config_ilen_o       = len5_pkg::ILEN;
  assign config_hlen_o       = Len5Cfg.BPU_HLEN;
  assign config_btb_bits_o   = Len5Cfg.BPU_BTB_BITS;
  assign config_initial_o    = 32'(fetch_pkg::c2b_t'(Len5Cfg.BPU_INIT_C2B));
  assign config_ras_depth_o  = Len5Cfg.RAS_DEPTH;
  assign config_req_skip_o   = 32'(Len5Cfg.FETCH_REQ_SPILL_SKIP);
  assign config_ans_skip_o   = 32'(Len5Cfg.FETCH_ANS_SPILL_SKIP);
  assign config_cause_bits_o = len5_pkg::EXCEPT_TYPE_LEN;
  assign config_drain_on_flush_o = Len5Cfg.FETCH_MEM_DRAIN_ON_FLUSH;
  assign config_boot_o       = BOOT_PC;
  assign config_cfi_bits_o   = Len5Cfg.CFI_ID_BITS;
  typedef logic [Len5Cfg.CFI_ID_BITS-1:0] cfi_id_t;
  cfi_id_t unused_cfi_base;
  typedef `LEN5_RAS_CHECKPOINT_T(Len5Cfg) ras_checkpoint_t;
  ras_checkpoint_t recovery_checkpoint;
  assign recovery_checkpoint = '{sp: recovery_sp_i, count: recovery_count_i,
      top: recovery_top_i, top_valid: recovery_top_valid_i,
      writer: cfi_id_t'(recovery_writer_i), default: '0};
  typedef `LEN5_BP_META_T(Len5Cfg) bp_meta_t;
  bp_meta_t [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] unused_bp_meta;
  bp_meta_t train_meta;
  fetch_pkg::target_training_t training;
  assign training = '{valid: train_valid_i, kind: fetch_pkg::cfi_kind_t'(train_kind_i),
                      pc: train_pc_i, taken: train_taken_i, target: train_target_i};
  assign train_meta = '{dir_valid: train_dir_valid_i,
      dir_counter: train_counter_i, l1_valid: train_l1_valid_i, l1_way: train_way_i,
      l1_counter: train_l1_counter_i, default: '0};
  `LEN5_RAS_CHECKPOINT_T(Len5Cfg) unused_ras_checkpoint;
  logic unused_direction_train_ready;
  typedef `LEN5_BP_PTR_T(Len5Cfg) history_ptr_t;
  history_ptr_t unused_issue_history_ptr;
  `LEN5_BP_RESOLVE_T(Len5Cfg) history_resolve;
  assign history_resolve = '{recovery_i && recovery_resolve_i,
                             recovery_ptr_i - history_ptr_t'(1), recovery_taken_i};
  assign predecode_discard_younger_o = dut.predecode_discard_younger;
  assign train_row_o = dut.gen_late_direction.gen_gshare.u_direction.train_row;

  logic unused_legacy_feedback;
  assign unused_legacy_feedback = ^{flush_bpu_i, bu_bpu_valid_i, bu_call_confirm_i,
      bu_ret_confirm_i, bu_link_addr_i};

  fetch_stage #(
      .Len5Cfg(Len5Cfg)
  ) dut (
      .clk_i,
      .rst_ni,
      .flush_i,
      .instr_valid_i,
      .instr_ready_i,
      .instr_ready_o,
      .instr_valid_o,
      .instr_we_o,
      .instr_rdata_i      (words),
      .instr_addr_o,
      .instr_except_raised_i,
      .instr_except_code_i(causes),
      .issue_ready_i,
      .issue_valid_o,
      .issue_valid_instr_o,
      .issue_instr_o      (instructions),
      .issue_pred_o       (predictions),
      .cfi_restart_i(recovery_i),
      .cfi_cut_i(cfi_id_t'(recovery_cut_i)),
      .target_train_i(tb_fetch_pkg::compact_training(training)),
      .l1_train_valid_i(train_valid_i),
      .issue_cfi_base_o(unused_cfi_base),
      .issue_ras_checkpoint_o(unused_ras_checkpoint),
      .restore_ras_checkpoint_i(recovery_checkpoint),
      .safe_frontier_i(cfi_id_t'(safe_cfi_i)),
      .issue_bp_meta_o(unused_bp_meta),
      .bp_dir_train_ready_o(unused_direction_train_ready),
      .bp_train_meta_i(train_meta),
      .bp_dir_train_valid_i(train_valid_i && train_dir_valid_i &&
                           training.kind == fetch_pkg::CF_BRANCH),
      .restore_history_ptr_i(recovery_ptr_i), .history_resolve_i(history_resolve),
      .issue_history_ptr_o(unused_issue_history_ptr), .bp_train_history_ptr_i(train_history_ptr_i),
      .issue_except_raised_o,
      .issue_except_code_o(output_causes),
      .bu_pcgen_ready_o,
      .bu_pcgen_valid_i,
      .bu_res_i           (resolution),
      .comm_except_raised_i,
      .comm_except_pc_i
  );
endmodule
