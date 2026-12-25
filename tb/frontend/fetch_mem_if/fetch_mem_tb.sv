// SPDX-License-Identifier: Apache-2.0 WITH SHL-2.1
`include "len5_typedef.svh"
// Public ports and static configuration only. No hierarchical DUT observations.
module fetch_mem_tb #(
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
            FETCH_MEM_DRAIN_ON_FLUSH: 1'b0,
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
    input  logic                                    clk_i,
    rst_ni,
    flush_i,
    fetch_valid_i,
    instr_ready_i,
    instr_valid_i,
    issue_ready_i,
    input  logic [                            63:0] pred_pc_i      [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input  logic [                            63:0] pred_target_i  [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input  logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] pred_hit_i,
    pred_taken_i,
    valid_instr_i,
    instr_except_raised_i,
    input  logic [                            31:0] instr_words_i  [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    input  logic [                             4:0] instr_causes_i [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic                                    fetch_ready_o,
    instr_ready_o,
    instr_valid_o,
    instr_we_o,
    issue_valid_o,
    output logic [                            63:0] instr_addr_o,
    output logic [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0] valid_instr_o,
    issue_hit_o,
    issue_taken_o,
    issue_except_raised_o,
    output logic [                            63:0] issue_pc_o     [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [                            63:0] issue_target_o [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [                            31:0] issue_words_o  [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [                             4:0] issue_causes_o [Len5Cfg.LEN5_MULTIPLE_ISSUES],
    output logic [                            31:0] config_issues_o,
    config_depth_o,
    config_xlen_o,
    config_ilen_o,
    config_cause_bits_o,
    config_req_skip_o,
    config_ans_skip_o
);
  initial begin : check_configuration
    if (MEM_DEPTH == 0 || (MEM_DEPTH & (MEM_DEPTH - 1)) != 0)
      $fatal(1, "Fetch completion queue requires a positive power-of-two capacity");
  end
  localparam int N = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  fetch_pkg::prediction_t [N-1:0] predictions, issue_predictions;
  len5_pkg::instr_t [N-1:0]       instructions;
  logic             [N-1:0][31:0] words;
  len5_pkg::except_code_t [N-1:0] causes, issue_causes;
  for (genvar k = 0; k < N; k++) begin : gen_lanes
    assign predictions[k].pc     = pred_pc_i[k];
    assign predictions[k].target = pred_target_i[k];
    assign predictions[k].hit    = pred_hit_i[k];
    assign predictions[k].taken  = pred_taken_i[k];
    assign words[k]              = instr_words_i[k];
    assign causes[k]             = len5_pkg::except_code_t'(instr_causes_i[k]);
    assign issue_pc_o[k]         = issue_predictions[k].pc;
    assign issue_target_o[k]     = issue_predictions[k].target;
    assign issue_hit_o[k]        = issue_predictions[k].hit;
    assign issue_taken_o[k]      = issue_predictions[k].taken;
    assign issue_words_o[k]      = instructions[k].raw;
    assign issue_causes_o[k]     = issue_causes[k];
  end
  assign config_issues_o     = N;
  assign config_depth_o      = MEM_DEPTH;
  assign config_xlen_o       = len5_pkg::XLEN;
  assign config_ilen_o       = len5_pkg::ILEN;
  assign config_cause_bits_o = len5_pkg::EXCEPT_TYPE_LEN;
  assign config_req_skip_o   = 32'(Len5Cfg.FETCH_REQ_SPILL_SKIP);
  assign config_ans_skip_o   = 32'(Len5Cfg.FETCH_ANS_SPILL_SKIP);
  // This existing oracle models a memory that cancels requests on flush.
  typedef `LEN5_FETCH_TARGETS_T(Len5Cfg) targets_t;
  typedef `LEN5_FETCH_STEERING_T(Len5Cfg, targets_t) steering_t;
  logic unused_head_reply;
  `LEN5_MEM_IF_ANS_REG_T(Len5Cfg, steering_t) unused_answer;
  steering_t steering;
  always_comb begin
    steering = '0;
    steering.targets.format = fetch_pkg::FIRST_FULL_NO_ALT;
    steering.targets.wide_data = fetch_pkg::aligned_pc_t'((predictions[0].pc + 4*N) >> 2);
    for (int i = 0; i < N; i++) begin
      steering.branch_taken[i] = predictions[i].hit && predictions[i].taken;
      if (!steering.first_taken && valid_instr_i[i] && steering.branch_taken[i]) begin
        steering.first_slot = $bits(steering.first_slot)'(i);
        steering.first_taken = 1;
        steering.targets.wide_data = predictions[i].target[63:2];
      end
    end
  end
  for (genvar lane = 0; lane < N; lane++) begin : gen_prediction
    assign issue_predictions[lane] = '{pc: unused_answer.bundle_pc + 64'(4*lane),
        hit: unused_answer.steering.first_taken && int'(unused_answer.steering.first_slot) == lane,
        taken: unused_answer.steering.branch_taken[lane],
        target: {unused_answer.steering.targets.wide_data, 2'b00}};
    assign instructions[lane].raw = unused_answer.instr[lane];
  end
  assign valid_instr_o = unused_answer.valid_instr;
  assign issue_except_raised_o = unused_answer.except_raised;
  assign issue_causes = unused_answer.except_code;
  fetch_mem_if #(
      .Len5Cfg(Len5Cfg),
      .RawRequests(1'b1)
  ) dut (
      .clk_i,
      .rst_ni,
      .discard_younger_i(1'b0),
      .delayed_valid_i(1'b0),
      .steering_i(steering),
      .hold_prediction_i(1'b0), .head_reply_o(unused_head_reply),
      .delayed_snapshot_valid_i('0),
      .delayed_counter_i('0),
      .delayed_way_i('0),
      .issue_bundle_o(unused_answer),
      .flush_i,
      .fetch_valid_i,
      .fetch_ready_o,
      .fetch_request_i      ({valid_instr_i, predictions[0].pc}),
      .issue_valid_o,
      .issue_ready_i,
      .instr_valid_i,
      .instr_ready_i,
      .instr_ready_o,
      .instr_valid_o,
      .instr_we_o,
      .instr_rdata_i      (words),
      .instr_addr_o,
      .instr_except_raised_i,
      .instr_except_code_i(causes)
  );
endmodule
