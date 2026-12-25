`include "tb_typedef.svh"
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
// File: tb_bare.sv
// Author: Michele Caon
// Date: 17/08/2022


module tb_bare #(
  parameter int unsigned MEMORY_BACKEND = int'(tb_config_pkg::DefaultTbCfg.MEMORY_BACKEND),
  parameter int unsigned AXI_CLOCK_HALF_PERIOD_PS = tb_config_pkg::DefaultTbCfg.AXI_CLOCK_HALF_PERIOD_PS,
  parameter logic [31:0] IMEM_BASE_ADDR_HI = 32'((tb_config_pkg::DefaultTbCfg.IMEM_BASE_ADDR) >> 32),
  parameter logic [31:0] IMEM_BASE_ADDR_LO = 32'(tb_config_pkg::DefaultTbCfg.IMEM_BASE_ADDR),
  parameter logic [63:0] IMEM_BASE_ADDR = {IMEM_BASE_ADDR_HI, IMEM_BASE_ADDR_LO},
  parameter int unsigned IMEM_SIZE_BYTES = tb_config_pkg::DefaultTbCfg.IMEM_SIZE_BYTES,
  parameter int unsigned IMEM_LATENCY = tb_config_pkg::DefaultTbCfg.IMEM_LATENCY,
  parameter logic [31:0] DMEM_BASE_ADDR_HI = 32'((tb_config_pkg::DefaultTbCfg.DMEM_BASE_ADDR) >> 32),
  parameter logic [31:0] DMEM_BASE_ADDR_LO = 32'(tb_config_pkg::DefaultTbCfg.DMEM_BASE_ADDR),
  parameter logic [63:0] DMEM_BASE_ADDR = {DMEM_BASE_ADDR_HI, DMEM_BASE_ADDR_LO},
  parameter int unsigned DMEM_SIZE_BYTES = tb_config_pkg::DefaultTbCfg.DMEM_SIZE_BYTES,
  parameter int unsigned DMEM_LATENCY = tb_config_pkg::DefaultTbCfg.DMEM_LATENCY,
  parameter logic [31:0] SERIAL_ADDR_HI = 32'((tb_config_pkg::DefaultTbCfg.SERIAL_ADDR) >> 32),
  parameter logic [31:0] SERIAL_ADDR_LO = 32'(tb_config_pkg::DefaultTbCfg.SERIAL_ADDR),
  parameter logic [63:0] SERIAL_ADDR = {SERIAL_ADDR_HI, SERIAL_ADDR_LO},
  parameter logic [31:0] EXIT_ADDR_HI = 32'((tb_config_pkg::DefaultTbCfg.EXIT_ADDR) >> 32),
  parameter logic [31:0] EXIT_ADDR_LO = 32'(tb_config_pkg::DefaultTbCfg.EXIT_ADDR),
  parameter logic [63:0] EXIT_ADDR = {EXIT_ADDR_HI, EXIT_ADDR_LO},
  parameter tb_config_pkg::tb_cfg_t TbCfg = tb_config_pkg::build_config(
      '{
          MEMORY_BACKEND: tb_config_pkg::memory_backend_t'(MEMORY_BACKEND),
          AXI_CLOCK_HALF_PERIOD_PS: AXI_CLOCK_HALF_PERIOD_PS,
          IMEM_BASE_ADDR: IMEM_BASE_ADDR,
          IMEM_SIZE_BYTES: IMEM_SIZE_BYTES,
          IMEM_LATENCY: IMEM_LATENCY,
          DMEM_BASE_ADDR: DMEM_BASE_ADDR,
          DMEM_SIZE_BYTES: DMEM_SIZE_BYTES,
          DMEM_LATENCY: DMEM_LATENCY,
          SERIAL_ADDR: SERIAL_ADDR,
          EXIT_ADDR: EXIT_ADDR
      },
      Len5Cfg.IMEM_DATA_WIDTH
  ),
  parameter string SRAM_SIM_INIT = tb_config_pkg::DefaultSramSimInit,
  parameter logic [31:0] BOOT_PC_HI = 32'((IMEM_BASE_ADDR + len5_config_pkg::DEFAULT_LEN5_CFG.BOOT_PC) >> 32),
  parameter logic [31:0] BOOT_PC_LO = 32'(IMEM_BASE_ADDR + len5_config_pkg::DEFAULT_LEN5_CFG.BOOT_PC),
  parameter longint unsigned BOOT_PC = {BOOT_PC_HI, BOOT_PC_LO},
  parameter int unsigned BOOT_VM_MODE = int'(len5_config_pkg::DEFAULT_LEN5_CFG.BOOT_VM_MODE),
  parameter int unsigned LEN5_MULTIPLE_ISSUES = len5_config_pkg::DEFAULT_LEN5_CFG.LEN5_MULTIPLE_ISSUES,
  `include "len5_cdb_params.svh"
  parameter int unsigned ISSUE_WIDTH = len5_config_pkg::DEFAULT_LEN5_CFG.ISSUE_WIDTH,
  parameter bit ISSUE_DECODE_SPILL_EN = len5_config_pkg::DEFAULT_LEN5_CFG.ISSUE_DECODE_SPILL_EN,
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
  parameter bit BP_L0_EN =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L0_EN,
  parameter int unsigned BP_L0_ENTRIES =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L0_ENTRIES,
  parameter int unsigned BP_L0_TAG_BITS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L0_TAG_BITS,
  parameter int unsigned BP_L0_OFFSET_BITS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L0_OFFSET_BITS,
  parameter bit BP_L1_EN =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L1_EN,
  parameter int unsigned BP_L1_SETS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L1_SETS,
  parameter int unsigned BP_L1_WAYS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L1_WAYS,
  parameter int unsigned BP_L1_TAG_BITS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L1_TAG_BITS,
  parameter int unsigned BP_L1_OFFSET_BITS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.L1_OFFSET_BITS,
  parameter int unsigned BP_EBTB_ENTRIES =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.EBTB_ENTRIES,
  parameter int unsigned BP_DIR_PRED =
      int'(len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.DIR_PRED),
  parameter int unsigned BP_HISTORY_BITS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.HISTORY_BITS,
  parameter int unsigned BP_HISTORY_CAPACITY =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.HISTORY_CAPACITY,
  parameter int unsigned BP_DIR_ROWS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.DIR_ROWS,
  parameter int unsigned BP_DIR_CTR_BITS =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.DIR_CTR_BITS,
  parameter int unsigned BP_TAGE_N =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.TAGE_N,
  // Keep the old enable as an alias for the tagged alternate policy.
  parameter bit BP_TAGE_WEAK_TAGGED_ALT_EN = 1'b0,
  parameter int unsigned BP_TAGE_WEAK_POLICY = BP_TAGE_WEAK_TAGGED_ALT_EN ?
      int'(len5_config_pkg::TAGE_WEAK_ALTERNATE) :
      int'(len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.TAGE_WEAK_POLICY),
  parameter bit BP_RAS_EN =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.RAS_EN,
  parameter int unsigned BP_BTQ_DEPTH =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.BTQ_DEPTH,
  parameter int unsigned BP_BTQ_ALLOC_WIDTH =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.BTQ_ALLOC_WIDTH,
  parameter len5_config_pkg::tage_tables_t BP_TAGE_TABLES =
      len5_config_pkg::DEFAULT_BRANCH_PREDICTOR_CFG.TAGE_TABLES,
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
          NUM_CDB: NUM_CDB,
          ALU_RESULT_POLICY: ALU_RESULT_POLICY,
          MULT_RESULT_POLICY: MULT_RESULT_POLICY,
          DIV_RESULT_POLICY: DIV_RESULT_POLICY,
          FPU_RESULT_POLICY: FPU_RESULT_POLICY,
          CDB_ROWS: CDB_ROWS,
          ISSUE_WIDTH: ISSUE_WIDTH,
          ISSUE_DECODE_SPILL_EN: ISSUE_DECODE_SPILL_EN,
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
          BP: '{
              L0_EN: BP_L0_EN,
              L0_ENTRIES: BP_L0_ENTRIES,
              L0_TAG_BITS: BP_L0_TAG_BITS,
              L0_OFFSET_BITS: BP_L0_OFFSET_BITS,
              L1_EN: BP_L1_EN,
              L1_SETS: BP_L1_SETS,
              L1_WAYS: BP_L1_WAYS,
              L1_TAG_BITS: BP_L1_TAG_BITS,
              L1_OFFSET_BITS: BP_L1_OFFSET_BITS,
              EBTB_ENTRIES: BP_EBTB_ENTRIES,
              DIR_PRED: len5_config_pkg::bp_dir_e'(BP_DIR_PRED),
              HISTORY_BITS: BP_HISTORY_BITS,
              HISTORY_CAPACITY: BP_HISTORY_CAPACITY,
              DIR_ROWS: BP_DIR_ROWS,
              DIR_CTR_BITS: BP_DIR_CTR_BITS,
              TAGE_N: BP_TAGE_N,
              TAGE_WEAK_POLICY: len5_config_pkg::tage_weak_policy_t'(BP_TAGE_WEAK_POLICY),
              RAS_EN: BP_RAS_EN,
              BTQ_DEPTH: BP_BTQ_DEPTH,
              BTQ_ALLOC_WIDTH: BP_BTQ_ALLOC_WIDTH,
              TAGE_TABLES: BP_TAGE_TABLES
          },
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
          ALU_NUM_UNITS: ALU_NUM_UNITS,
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
          BB_DMEM_BASE: DMEM_BASE_ADDR,
          BB_DMEM_SIZE: (MEMORY_BACKEND == int'(tb_config_pkg::MEM_BACKEND_AXI_SIM)) ? 0 : DMEM_SIZE_BYTES,
          BB_LEGACY_MEM: MEMORY_BACKEND == int'(tb_config_pkg::MEM_BACKEND_LEGACY),
          BB_SERIAL_ADDR: SERIAL_ADDR,
          BB_EXIT_ADDR: EXIT_ADDR,
          PHYS_REGS: PHYS_REGS,
          CHECKPOINT_DEPTH: CHECKPOINT_DEPTH,
          ROB_DEPTH: ROB_DEPTH,
          COMMIT_SPILL_SKIP: COMMIT_SPILL_SKIP,
          BPU_INIT_C2B: 2'(BPU_INIT_C2B)
      }
  ),

  localparam type dmem_axi_aw_chan_t = `LEN5_DMEM_AXI_AW_CHAN_T(Len5Cfg),
  localparam type dmem_axi_w_chan_t = `LEN5_DMEM_AXI_W_CHAN_T(Len5Cfg),
  localparam type dmem_axi_ar_chan_t = `LEN5_DMEM_AXI_AR_CHAN_T(Len5Cfg),
  localparam type dmem_axi_b_chan_t = `LEN5_DMEM_AXI_B_CHAN_T(Len5Cfg),
  localparam type dmem_axi_r_chan_t = `LEN5_DMEM_AXI_R_CHAN_T(Len5Cfg),
  localparam type imem_axi_aw_chan_t = `LEN5_IMEM_AXI_AW_CHAN_T(Len5Cfg),
  localparam type imem_axi_w_chan_t = `LEN5_IMEM_AXI_W_CHAN_T(Len5Cfg),
  localparam type imem_axi_ar_chan_t = `LEN5_IMEM_AXI_AR_CHAN_T(Len5Cfg),
  localparam type imem_axi_b_chan_t = `LEN5_IMEM_AXI_B_CHAN_T(Len5Cfg),
  localparam type imem_axi_r_chan_t = `LEN5_IMEM_AXI_R_CHAN_T(Len5Cfg),
  localparam type dmem_axi_req_t =
  `AXI_DECL_REQ_T(dmem_axi_aw_chan_t, dmem_axi_w_chan_t, dmem_axi_ar_chan_t),
  localparam type dmem_axi_resp_t = `AXI_DECL_RESP_T(dmem_axi_b_chan_t, dmem_axi_r_chan_t),
  localparam type imem_axi_req_t =
  `AXI_DECL_REQ_T(imem_axi_aw_chan_t, imem_axi_w_chan_t, imem_axi_ar_chan_t),
  localparam type imem_axi_resp_t = `AXI_DECL_RESP_T(imem_axi_b_chan_t, imem_axi_r_chan_t),
  localparam type memory_response_t = `LEN5_MEMORY_RESPONSE_T(Len5Cfg),
  localparam type rob_idx_t = `LEN5_ROB_IDX_T(Len5Cfg),
  parameter string MEM_DUMP_FILE = "mem_dump.txt",
  parameter string TRACE_FILE = "logs/sim-trace.log",
  parameter int unsigned EXIT_TIMEOUT = 50
) (
  input logic clk_i,      // simulation clock
  input logic rst_ni,     // simulation reset
  input bit   trace_en_i  // trace enable
);

  import len5_pkg::*;
  import expipe_pkg::*;
  import memory_pkg::*;
  import csr_pkg::*;
  import len5_config_pkg::*;
  import tb_config_pkg::*;
  `include "len5_utils.svh"

  export "DPI-C" function tb_len5_clock_half_period;
  function automatic longint unsigned tb_len5_clock_half_period();
    return TbCfg.MEMORY_BACKEND == MEM_BACKEND_AXI_SIM ? 64'(TbCfg.AXI_CLOCK_HALF_PERIOD_PS) : 64'd1;
  endfunction

  // ----------------
  // TB CONFIGURATION
  // ----------------
  // Memory emulator configuration
  localparam int unsigned MemDumpT = 0;  // memory dump period (in cycles, 0 to disable)
  localparam int unsigned MemPipeNum = 0;  // memory latency

  localparam bit MemEmuSkipInstrOutReg = 1'b0;

  // INTERNAL SIGNALS
  // ----------------
  // Memory file path
  string                                                        mem_file = "firmware.hex";

  // Number of cycles to simulate
  longint unsigned                                              curr_cycle;

  // Serial monitor
  bit                                                           serial_recv;
  byte                                                          serial_char;
  string                                                        serial_str;

  // Exit monitor
  bit                                                           exit_code_recv;
  byte                                                          exit_code_q;
  bit                                                           exit_cnt_en;
  int unsigned                                                  exit_cnt_q;

  // Trace logger
  int                                                           trace_fd;

  // Memory monitor
  longint unsigned                                              num_instr_loads;
  longint unsigned                                              num_data_loads;
  longint unsigned                                              num_data_stores;

  // LEN5 Interface
  len5_data_t                                                   cpu_data;

  // Memory Emulator <--> Datapath
  logic                                                         dp2mem_flush;
  logic                                                         dp2mem_instr_valid;
  logic                                                         mem2dp_instr_ready;
  logic                                                         dp2mem_instr_ready;
  logic                                                         mem2dp_instr_valid;
  logic            [                        XLEN-1:0]           dp2mem_instr_addr;
  logic            [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0][ILEN-1:0] mem2dp_instr_rdata;
  logic            [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0]           mem2dp_instr_except_raised;
  except_code_t    [Len5Cfg.LEN5_MULTIPLE_ISSUES-1:0]           mem2dp_instr_except_code;

  logic                                                         dp2mem_load_valid;
  logic                                                         mem2dp_load_ready;
  logic                                                         mem2dp_load_valid;
  logic                                                         dp2mem_load_ready;
  logic            [                        XLEN-1:0]           dp2mem_load_addr;
  logic            [                             7:0]           dp2mem_load_be;
  logic            [        Len5Cfg.BUFF_IDX_LEN-1:0]           dp2mem_load_tag;
  logic            [                        XLEN-1:0]           mem2dp_load_rdata;
  logic            [        Len5Cfg.BUFF_IDX_LEN-1:0]           mem2dp_load_tag;
  logic                                                         mem2dp_load_except_raised;
  except_code_t                                                 mem2dp_load_except_code;

  logic                                                         dp2mem_store_valid;
  logic                                                         mem2dp_store_ready;
  logic                                                         dp2mem_store_ready;
  logic                                                         mem2dp_store_valid;
  logic                                                         dp2mem_store_we;
  logic            [                        XLEN-1:0]           dp2mem_store_addr;
  logic            [        Len5Cfg.BUFF_IDX_LEN-1:0]           dp2mem_store_tag;
  logic            [                             7:0]           dp2mem_store_be;
  logic            [                        XLEN-1:0]           dp2mem_store_wdata;
  logic            [        Len5Cfg.BUFF_IDX_LEN-1:0]           mem2dp_store_tag;
  logic                                                         mem2dp_store_except_raised;
  except_code_t                                                 mem2dp_store_except_code;

  logic sram_initialized, mmio_write;
  logic imem_initialized, dmem_initialized;
  logic                               imem_req;
  logic [  TbCfg.IMEM_ADDR_WIDTH-1:0] imem_addr;
  logic [Len5Cfg.IMEM_DATA_WIDTH-1:0] imem_rdata;
  logic [1:0] dmem_req, dmem_we;
  logic [1:0][TbCfg.DMEM_ADDR_WIDTH-1:0] dmem_addr;
  logic [1:0][63:0] dmem_wdata, dmem_rdata;
  logic [1:0][7:0] dmem_be;
  localparam int unsigned MemoryCountWidth = TbCfg.MEMORY_BACKEND == MEM_BACKEND_AXI_SIM ?
      Len5Cfg.AXI_COUNT_WIDTH : TbCfg.SRAM_COUNT_WIDTH;
  logic [2:0][MemoryCountWidth-1:0] memory_outstanding, memory_occupancy;
  memory_response_t memory_response  /* verilator split_var */;
  logic             monitor_store;
  assign monitor_store = TbCfg.MEMORY_BACKEND == MEM_BACKEND_LEGACY ?
                         dp2mem_store_valid && mem2dp_store_ready : mmio_write;

  // ----
  // BODY
  // ----

  if (BP_TAGE_WEAK_POLICY > int'(len5_config_pkg::TAGE_WEAK_USELESS)) begin : gen_invalid_weak_policy
    $fatal(1, "BP_TAGE_WEAK_POLICY must be in the range 0 to 3");
  end else if (BP_TAGE_WEAK_TAGGED_ALT_EN &&
      BP_TAGE_WEAK_POLICY != int'(len5_config_pkg::TAGE_WEAK_ALTERNATE)) begin : gen_conflicting_weak_policy
    $fatal(1, "BP_TAGE_WEAK_TAGGED_ALT_EN requires TAGE_WEAK_ALTERNATE");
  end

  if (!tb_config_pkg::check_build(Len5Cfg, TbCfg, SRAM_SIM_INIT)) begin : gen_invalid_configuration
    $fatal(1, "Invalid LEN5/TB configuration");
  end

  // Command-line options and configuration
  // --------------------------------------
  initial begin
    $display(
        "[CFG] issues=%0d rob=%0d load=%0d store=%0d fetch=%0d flen=%0d backend=%0d imem_latency=%0d dmem_latency=%0d boot=0x%h",
        i_len5_datapath.Len5Cfg.LEN5_MULTIPLE_ISSUES,
        i_len5_datapath.u_backend.u_commit_stage.Len5Cfg.ROB_DEPTH,
        i_len5_datapath.u_backend.u_exec_stage.u_load_store_unit.Len5Cfg.LDBUFF_DEPTH,
        i_len5_datapath.u_backend.u_exec_stage.u_load_store_unit.Len5Cfg.STBUFF_DEPTH,
        i_len5_datapath.u_fetch_stage.Len5Cfg.FETCH_MEMIF_FIFO_DEPTH, Len5Cfg.FLEN,
        TbCfg.MEMORY_BACKEND, TbCfg.IMEM_LATENCY, TbCfg.DMEM_LATENCY,
        i_len5_datapath.Len5Cfg.BOOT_PC);
    // Set the firmware file path
    $value$plusargs("firmware=%s", mem_file);

    // Print firmware file being used
    $display("[TB] Firmware: %s", mem_file);

    // Print boot program counter
    $display("[TB] Boot program counter: 0x%x", Len5Cfg.BOOT_PC);

    // Print memory file being used
    $display("[TB] Memory image: %s", mem_file);

    // Print the serial monitor base address
    $display("[TB] Serial regiter memory address: 0x%h", TbCfg.SERIAL_ADDR);

    // Print the exit monitor base address
    $display("[TB] Exit register memory address: 0x%h", TbCfg.EXIT_ADDR);

    // Print M extension information
    $display("[TB] M extension: %s", (Len5Cfg.LEN5_M_EN && Len5Cfg.LEN5_DIV_EN) ? "YES" : "NO");

    // Print FP extension information
    $display("[TB] F extension: %s", (Len5Cfg.LEN5_F_EN) ? "YES" : "NO");
    $display("[TB] D extension: %s", (Len5Cfg.LEN5_D_EN) ? "YES" : "NO");


  end

  // Watchdog
  // --------
  always_ff @(posedge clk_i) begin
    curr_cycle <= curr_cycle + 1;
  end

  // Memory monitor
  // --------------
  // Track the number of issued memory requests
  always_ff @(posedge clk_i) begin : mem_monitor
    if (dp2mem_load_valid && mem2dp_load_ready) begin
      num_data_loads <= num_data_loads + 1;
    end
    if (dp2mem_store_valid && mem2dp_store_ready) begin
      num_data_stores <= num_data_stores + 1;
    end
    if (dp2mem_instr_valid && mem2dp_instr_ready) begin
      num_instr_loads <= num_instr_loads + 1;
    end
  end

  // Serial monitor
  // --------------
  always_ff @(posedge clk_i) begin : serial_monitor
    // Sniff SERIAL ADDRESS and print content
    if (monitor_store && dp2mem_store_addr == TbCfg.SERIAL_ADDR) begin
      serial_recv <= 1'b1;
      serial_char <= dp2mem_store_wdata[7:0];
    end else begin
      serial_recv <= 1'b0;
    end

    if (serial_recv) begin
      // if (serial_char == "\n" || serial_char == "\r") begin
      //   $display("[%8t] SERIAL MONITOR > detected newline:         [0x%h]", $time, serial_char);
      // end else if (serial_char == 8'h0) begin
      //   $display("[%8t] SERIAL MONITOR > detected end of string:   [0x%h]", $time, serial_char);
      // end else begin
      //   $display("[%8t] SERIAL MONITOR > detected character:     %c [0x%h]", $time, serial_char,
      //            serial_char);
      // end

      // Check for end-of-string
      if ((serial_char == 8'h0 || serial_char == "\n" || serial_char == "\r") && serial_str.len() > 0) begin
        $display("\033[1m[%8t] SERIAL MONITOR > received string:\033[0m \"%s\"", $time, serial_str);
        serial_str <= "";
      end else begin
        serial_str <= {serial_str, serial_char};
      end
    end
  end

  // Exit monitor
  // ------------
  // Stop the simulation after a certain memory location is written
  always_ff @(posedge clk_i) begin : exit_monitor
    if ((TbCfg.MEMORY_BACKEND == MEM_BACKEND_LEGACY ? dp2mem_store_valid : monitor_store) && dp2mem_store_addr == TbCfg.EXIT_ADDR) begin
      exit_code_q    <= dp2mem_store_wdata[7:0];
      exit_code_recv <= 1'b1;
    end else begin
      exit_code_recv <= 1'b0;
    end

    if (exit_code_recv) begin
      // Get execution stats
      cpu_data    <= tb_len5_get_data(num_instr_loads, num_data_loads, num_data_stores);
      exit_cnt_en <= 1'b1;
    end
  end

  // Exit timer
  // ----------
  // The EXIT write fixes the measurement interval. Code after EXIT can
  // still publish stores during the grace period. Let the checker observe
  // every irreversible write and response before closing the simulation.
  logic draining_stores, stop_fetch, instr_req;
  logic [Len5Cfg.STBUFF_DEPTH-1:0] authorizing;

  // Observe the authorization edge even when the optional HPM counters are absent.
  for (genvar i = 0; i < Len5Cfg.STBUFF_DEPTH; i++) begin : gen_authorizing
    assign authorizing[i] = i_len5_datapath.u_backend.u_exec_stage.u_load_store_unit.u_store_buffer.sq_speculative_o[i] &&
        i_len5_datapath.u_backend.u_exec_stage.u_load_store_unit.u_store_buffer.sq_block_o[i] == i_len5_datapath.u_backend.bb_head;
  end

  assign draining_stores = Len5Cfg.BB_COMMIT_EN && (i_len5_datapath.u_backend.stores_busy ||
      (i_len5_datapath.u_backend.bb_publish && |authorizing) ||
      (!i_len5_datapath.u_backend.block_mode && i_len5_datapath.u_backend.pending_instr.effects.stores));

  // Firmware can loop over stores after EXIT. Once the grace period ends,
  // finish any offered fetch and stop replenishing the instruction queue.
  // Accepted memory traffic continues through the normal response checks.
  always_ff @(posedge clk_i or negedge rst_ni) begin : finish_fetch
    if (!rst_ni) stop_fetch <= 1'b0;
    else if (exit_cnt_en && exit_cnt_q >= EXIT_TIMEOUT && (!instr_req || mem2dp_instr_ready)) stop_fetch <= 1'b1;
  end

  assign dp2mem_instr_valid = instr_req && !stop_fetch;

  always_ff @(posedge clk_i or negedge rst_ni) begin : blockName
    if (!rst_ni) begin
      exit_cnt_q <= '0;
    end else if (exit_cnt_q >= EXIT_TIMEOUT && !draining_stores) begin
      // Print end of execution message
      if (exit_code_q == 0) begin
        $display("\n\033[1;32m[%8t] TB > Program exit with code: 0x%h (SUCCESS)\033[0m\n", $time,
                 exit_code_q);
      end else begin
        $display("\n\033[1;31m[%8t] TB > Program exit with code: 0x%h (FAILURE)\033[0m\n", $time,
                 exit_code_q);
      end

      // Print execution report
      tb_len5_print_report(cpu_data);

      // Clean up and terminate simulation
      $fclose(trace_fd);
      $finish();
    end else if (exit_cnt_en) begin
      exit_cnt_q <= exit_cnt_q + 1;
    end
  end

  // Execution trace logger
  // ----------------------
  // Create trace dump file
  initial begin
    if (trace_en_i) trace_fd = $fopen(TRACE_FILE, "w");
  end

  // Print the currently committing instruction and its program counter
  always_ff @(posedge clk_i) begin : trace_logger
    // Check if an instruction is committing
    tb_len5_update_commit(trace_en_i, trace_fd);
  end

  // Block publication records are complete after the consuming rising edge.
  always @(negedge clk_i) begin : log_publication
    if (rst_ni && trace_en_i) begin
      for (int i = 0; i < int'(i_len5_datapath.u_backend.bb_trace_count); i++) begin
        tb_len5_log_commit(trace_fd, i_len5_datapath.u_backend.bb_trace[i].pc,
            i_len5_datapath.u_backend.bb_trace[i].instruction, i_len5_datapath.u_backend.bb_trace[i].rd,
            i_len5_datapath.u_backend.bb_trace[i].write && !i_len5_datapath.u_backend.bb_trace[i].fp,
            i_len5_datapath.u_backend.bb_trace[i].value);
      end
    end
  end

  // -------
  // MODULES
  // -------

  // LEN5 BAREMETAL DATAPATH
  // -----------------------
  len5_top #(
    .Len5Cfg(Len5Cfg)
  ) i_len5_datapath (
    .clk_i                     (clk_i),
    .rst_ni                    (rst_ni),
    .mem_flush_o               (dp2mem_flush),
    .instr_req_o               (instr_req),
    .instr_gnt_i               (mem2dp_instr_ready && !stop_fetch),
    .instr_rvalid_i            (mem2dp_instr_valid),
    .instr_rready_o            (dp2mem_instr_ready),
    .instr_we_o                (),
    .instr_addr_o              (dp2mem_instr_addr),
    .instr_rdata_i             (mem2dp_instr_rdata),
    .instr_except_raised_i     (mem2dp_instr_except_raised),
    .instr_except_code_i       (mem2dp_instr_except_code),
    .data_load_req_o           (dp2mem_load_valid),
    .data_load_flush_o         (),
    .data_load_gnt_i           (mem2dp_load_ready),
    .data_load_rvalid_i        (mem2dp_load_valid),
    .data_load_rready_o        (dp2mem_load_ready),
    .data_load_we_o            (),
    .data_load_addr_o          (dp2mem_load_addr),
    .data_load_be_o            (dp2mem_load_be),
    .data_load_tag_o           (dp2mem_load_tag),
    .data_load_rdata_i         (mem2dp_load_rdata),
    .data_load_tag_i           (mem2dp_load_tag),
    .data_load_except_raised_i (mem2dp_load_except_raised),
    .data_load_except_code_i   (mem2dp_load_except_code),
    .data_store_req_o          (dp2mem_store_valid),
    .data_store_gnt_i          (mem2dp_store_ready),
    .data_store_rvalid_i       (mem2dp_store_valid),
    .data_store_rready_o       (dp2mem_store_ready),
    .data_store_we_o           (dp2mem_store_we),
    .data_store_addr_o         (dp2mem_store_addr),
    .data_store_tag_o          (dp2mem_store_tag),
    .data_store_be_o           (dp2mem_store_be),
    .data_store_wdata_o        (dp2mem_store_wdata),
    .data_store_tag_i          (mem2dp_store_tag),
    .data_store_except_raised_i(mem2dp_store_except_raised),
    .data_store_except_code_i  (mem2dp_store_except_code),
    .irq_i                     (),
    .irq_ack_o                 (),
    .irq_id_o                  (),
    .fetch_enable_i            (),
    .core_sleep_o              ()
  );

  memory_protocol_monitor #(

    .Len5Cfg(Len5Cfg),

    .TbCfg      (TbCfg),
    .COUNT_WIDTH(MemoryCountWidth)
  ) u_memory_monitor (
    .clk_i,
    .rst_ni,
    .flush_i(dp2mem_flush),
    .load_flush_i(1'b0),
    .stop_i(exit_code_recv),
    .retire_i(32'(tb_len5_get_committing()) + 32'(i_len5_datapath.u_backend.bb_retired)),
    .req_i({dp2mem_store_valid, dp2mem_load_valid, dp2mem_instr_valid}),
    .gnt_i({memory_response.store_gnt, memory_response.load_gnt, memory_response.instr_gnt}),
    .valid_i({
      memory_response.store_valid, memory_response.load_valid, memory_response.instr_valid
    }),
    .ready_i({dp2mem_store_ready, dp2mem_load_ready, dp2mem_instr_ready}),
    .occupancy_i(memory_occupancy)
  );

  // MEMORY EMULATOR
  // ---------------
  if (TbCfg.MEMORY_BACKEND == MEM_BACKEND_LEGACY) begin : gen_legacy
    wire unused_native = &{1'b0, sram_initialized, imem_initialized, dmem_initialized, imem_rdata, dmem_rdata,
    imem_req, imem_addr, dmem_req, dmem_we, dmem_addr, dmem_wdata, dmem_be, memory_outstanding, memory_response};
    assign sram_initialized             = 1'b0;
    assign imem_initialized             = 1'b0;
    assign dmem_initialized             = 1'b0;
    assign imem_rdata                   = '0;
    assign dmem_rdata                   = '0;
    assign imem_req                     = '0;
    assign imem_addr                    = '0;
    assign dmem_req                     = '0;
    assign dmem_we                      = '0;
    assign dmem_addr                    = '0;
    assign dmem_wdata                   = '0;
    assign dmem_be                      = '0;
    assign mmio_write                   = 1'b0;
    assign memory_outstanding           = '0;
    assign memory_occupancy             = '0;
    assign memory_response.instr_gnt    = mem2dp_instr_ready;
    assign memory_response.instr_valid  = mem2dp_instr_valid;
    assign memory_response.instr_data   = mem2dp_instr_rdata;
    assign memory_response.instr_except = mem2dp_instr_except_raised;
    assign memory_response.instr_code   = mem2dp_instr_except_code;
    assign memory_response.load_gnt     = mem2dp_load_ready;
    assign memory_response.load_valid   = mem2dp_load_valid;
    assign memory_response.load_data    = mem2dp_load_rdata;
    assign memory_response.load_tag     = mem2dp_load_tag;
    assign memory_response.load_except  = mem2dp_load_except_raised;
    assign memory_response.load_code    = mem2dp_load_except_code;
    assign memory_response.store_gnt    = mem2dp_store_ready;
    assign memory_response.store_valid  = mem2dp_store_valid;
    assign memory_response.store_tag    = mem2dp_store_tag;
    assign memory_response.store_except = mem2dp_store_except_raised;
    assign memory_response.store_code   = mem2dp_store_except_code;
    memory_bare_emu #(
      .Len5Cfg          (Len5Cfg),
      .DUMP_PERIOD      (MemDumpT),
      .PIPE_NUM         (MemPipeNum),
      .SKIP_INS_ANS_REG (MemEmuSkipInstrOutReg),
      .SKIP_DATA_ANS_REG(1'b1)
    ) u_memory_bare_emu (
      .clk_i                     (clk_i),
      .rst_ni                    (rst_ni),
      .instr_flush_i             (dp2mem_flush),
      .mem_file_i                (mem_file),
      .mem_dump_file_i           (MEM_DUMP_FILE),
      .instr_valid_i             (dp2mem_instr_valid),
      .instr_valid_o             (mem2dp_instr_valid),
      .instr_ready_o             (mem2dp_instr_ready),
      .instr_ready_i             (dp2mem_instr_ready),
      .instr_addr_i              (dp2mem_instr_addr),
      .instr_rdata_o             (mem2dp_instr_rdata),
      .instr_except_raised_o     (mem2dp_instr_except_raised),
      .instr_except_code_o       (mem2dp_instr_except_code),
      .data_load_valid_i         (dp2mem_load_valid),
      .data_load_ready_o         (mem2dp_load_ready),
      .data_load_valid_o         (mem2dp_load_valid),
      .data_load_ready_i         (dp2mem_load_ready),
      .data_load_addr_i          (dp2mem_load_addr),
      .data_load_be_i            (dp2mem_load_be),
      .data_load_tag_i           (dp2mem_load_tag),
      .data_load_rdata_o         (mem2dp_load_rdata),
      .data_load_tag_o           (mem2dp_load_tag),
      .data_load_except_raised_o (mem2dp_load_except_raised),
      .data_load_except_code_o   (mem2dp_load_except_code),
      .data_store_valid_i        (dp2mem_store_valid),
      .data_store_ready_o        (mem2dp_store_ready),
      .data_store_valid_o        (mem2dp_store_valid),
      .data_store_ready_i        (dp2mem_store_ready),
      .data_store_we_i           (dp2mem_store_we),
      .data_store_addr_i         (dp2mem_store_addr),
      .data_store_tag_i          (dp2mem_store_tag),
      .data_store_be_i           (dp2mem_store_be),
      .data_store_wdata_i        (dp2mem_store_wdata),
      .data_store_tag_o          (mem2dp_store_tag),
      .data_store_except_raised_o(mem2dp_store_except_raised),
      .data_store_except_code_o  (mem2dp_store_except_code)
    );
  end else begin : gen_native_memory
    wire unused_observation = &{1'b0, dp2mem_instr_addr, dp2mem_load_addr, dp2mem_load_be, dp2mem_load_tag,
      dp2mem_store_we, dp2mem_store_tag, dp2mem_store_be, dp2mem_store_wdata, memory_outstanding};
    assign mem2dp_instr_ready         = memory_response.instr_gnt;
    assign mem2dp_instr_valid         = memory_response.instr_valid;
    assign mem2dp_instr_rdata         = memory_response.instr_data;
    assign mem2dp_instr_except_raised = memory_response.instr_except;
    assign mem2dp_instr_except_code   = memory_response.instr_code;
    assign mem2dp_load_ready          = memory_response.load_gnt;
    assign mem2dp_load_valid          = memory_response.load_valid;
    assign mem2dp_load_rdata          = memory_response.load_data;
    assign mem2dp_load_tag            = memory_response.load_tag;
    assign mem2dp_load_except_raised  = memory_response.load_except;
    assign mem2dp_load_except_code    = memory_response.load_code;
    assign mem2dp_store_ready         = memory_response.store_gnt;
    assign mem2dp_store_valid         = memory_response.store_valid;
    assign mem2dp_store_tag           = memory_response.store_tag;
    assign mem2dp_store_except_raised = memory_response.store_except;
    assign mem2dp_store_except_code   = memory_response.store_code;
    if (TbCfg.MEMORY_BACKEND == MEM_BACKEND_TC_SRAM) begin : gen_storage
      tc_sram_adapter #(
        .Len5Cfg    (Len5Cfg),
        .TbCfg      (TbCfg),
        .SERIAL_ADDR(TbCfg.SERIAL_ADDR),
        .EXIT_ADDR  (TbCfg.EXIT_ADDR)
      ) u_adapter (
        .clk_i,
        .rst_ni,
        .initialized_i(sram_initialized),
        .instr_req_i  (dp2mem_instr_valid),
        .instr_ready_i(dp2mem_instr_ready),
        .instr_addr_i (dp2mem_instr_addr),
        .load_req_i   (dp2mem_load_valid),
        .load_ready_i (dp2mem_load_ready),
        .load_addr_i  (dp2mem_load_addr),
        .load_be_i    (dp2mem_load_be),
        .load_tag_i   (dp2mem_load_tag),
        .store_req_i  (dp2mem_store_valid),
        .store_ready_i(dp2mem_store_ready),
        .store_we_i   (dp2mem_store_we),
        .store_addr_i (dp2mem_store_addr),
        .store_data_i (dp2mem_store_wdata),
        .store_be_i   (dp2mem_store_be),
        .store_tag_i  (dp2mem_store_tag),
        .response_o   (memory_response),
        .imem_req_o   (imem_req),
        .imem_addr_o  (imem_addr),
        .imem_rdata_i (imem_rdata),
        .dmem_req_o   (dmem_req),
        .dmem_we_o    (dmem_we),
        .dmem_addr_o  (dmem_addr),
        .dmem_wdata_o (dmem_wdata),
        .dmem_be_o    (dmem_be),
        .dmem_rdata_i (dmem_rdata),
        .mmio_write_o (mmio_write),
        .outstanding_o(memory_outstanding),
        .occupancy_o  (memory_occupancy)
      );
      assign sram_initialized = imem_initialized && dmem_initialized;
      tc_sram_storage #(
        .SRAM_SIM_INIT   (SRAM_SIM_INIT),
        .Len5Cfg         (Len5Cfg),
        .TbCfg           (TbCfg),
        .BASE_ADDR       (TbCfg.IMEM_BASE_ADDR),
        .SIZE_BYTES      (TbCfg.IMEM_SIZE_BYTES),
        .LATENCY         (TbCfg.IMEM_LATENCY),
        .DATA_WIDTH      (Len5Cfg.IMEM_DATA_WIDTH),
        .NUM_PORTS       (1),
        .OTHER_BASE_ADDR (TbCfg.DMEM_BASE_ADDR),
        .OTHER_SIZE_BYTES(TbCfg.DMEM_SIZE_BYTES)
      ) u_imem (
        .clk_i,
        .req_i        (imem_req),
        .we_i         (1'b0),
        .addr_i       (imem_addr),
        .wdata_i      ('0),
        .be_i         ('0),
        .rdata_o      (imem_rdata),
        .initialized_o(imem_initialized)
      );
      tc_sram_storage #(
        .SRAM_SIM_INIT   (SRAM_SIM_INIT),
        .Len5Cfg         (Len5Cfg),
        .TbCfg           (TbCfg),
        .BASE_ADDR       (TbCfg.DMEM_BASE_ADDR),
        .SIZE_BYTES      (TbCfg.DMEM_SIZE_BYTES),
        .LATENCY         (TbCfg.DMEM_LATENCY),
        .DATA_WIDTH      (64),
        .NUM_PORTS       (2),
        .OTHER_BASE_ADDR (TbCfg.IMEM_BASE_ADDR),
        .OTHER_SIZE_BYTES(TbCfg.IMEM_SIZE_BYTES)
      ) u_dmem (
        .clk_i,
        .req_i        (dmem_req),
        .we_i         (dmem_we),
        .addr_i       (dmem_addr),
        .wdata_i      (dmem_wdata),
        .be_i         (dmem_be),
        .rdata_o      (dmem_rdata),
        .initialized_o(dmem_initialized)
      );
    end else if (TbCfg.MEMORY_BACKEND == MEM_BACKEND_AXI_SIM) begin : gen_axi
      imem_axi_req_t        axi_imem_req;
      imem_axi_resp_t       axi_imem_rsp;
      dmem_axi_req_t  [1:0] axi_dmem_req;
      dmem_axi_resp_t [1:0] axi_dmem_rsp;
      assign sram_initialized = imem_initialized && dmem_initialized;
      assign imem_rdata       = '0;
      assign dmem_rdata       = '0;
      assign imem_req         = '0;
      assign imem_addr        = '0;
      assign dmem_req         = '0;
      assign dmem_we          = '0;
      assign dmem_addr        = '0;
      assign dmem_wdata       = '0;
      assign dmem_be          = '0;
      wire unused_sram = &{1'b0, imem_rdata, dmem_rdata, imem_req, imem_addr,
                           dmem_req, dmem_we, dmem_addr, dmem_wdata, dmem_be};
      axi_sim_adapter #(
        .Len5Cfg    (Len5Cfg),
        .TbCfg      (TbCfg),
        .SERIAL_ADDR(TbCfg.SERIAL_ADDR),
        .EXIT_ADDR  (TbCfg.EXIT_ADDR)
      ) u_adapter (
        .clk_i,
        .rst_ni,
        .data_flush_i (i_len5_datapath.data_load_flush_o),
        .initialized_i(sram_initialized),
        .instr_req_i  (dp2mem_instr_valid),
        .instr_ready_i(dp2mem_instr_ready),
        .instr_addr_i (dp2mem_instr_addr),
        .load_req_i   (dp2mem_load_valid),
        .load_ready_i (dp2mem_load_ready),
        .load_addr_i  (dp2mem_load_addr),
        .load_be_i    (dp2mem_load_be),
        .load_tag_i   (dp2mem_load_tag),
        .store_req_i  (dp2mem_store_valid),
        .store_ready_i(dp2mem_store_ready),
        .store_we_i   (dp2mem_store_we),
        .store_addr_i (dp2mem_store_addr),
        .store_data_i (dp2mem_store_wdata),
        .store_be_i   (dp2mem_store_be),
        .store_tag_i  (dp2mem_store_tag),
        .response_o   (memory_response),
        .imem_req_o   (axi_imem_req),
        .imem_rsp_i   (axi_imem_rsp),
        .dmem_req_o   (axi_dmem_req),
        .dmem_rsp_i   (axi_dmem_rsp),
        .mmio_write_o (mmio_write),
        .outstanding_o(memory_outstanding),
        .occupancy_o  (memory_occupancy)
      );
      axi_sim_storage #(
        .Len5Cfg         (Len5Cfg),
        .TbCfg           (TbCfg),
        .BASE_ADDR       (TbCfg.IMEM_BASE_ADDR),
        .SIZE_BYTES      (TbCfg.IMEM_SIZE_BYTES),
        .OTHER_BASE_ADDR (TbCfg.DMEM_BASE_ADDR),
        .OTHER_SIZE_BYTES(TbCfg.DMEM_SIZE_BYTES),
        .DATA_WIDTH      (Len5Cfg.IMEM_DATA_WIDTH),
        .NUM_PORTS       (1),
        .AXI_REQ_T       (imem_axi_req_t),
        .AXI_RESP_T      (imem_axi_resp_t)
      ) u_imem (
        .clk_i,
        .rst_ni,
        .req_i        (axi_imem_req),
        .rsp_o        (axi_imem_rsp),
        .initialized_o(imem_initialized)
      );
      axi_sim_storage #(
        .Len5Cfg         (Len5Cfg),
        .TbCfg           (TbCfg),
        .BASE_ADDR       (TbCfg.DMEM_BASE_ADDR),
        .SIZE_BYTES      (TbCfg.DMEM_SIZE_BYTES),
        .OTHER_BASE_ADDR (TbCfg.IMEM_BASE_ADDR),
        .OTHER_SIZE_BYTES(TbCfg.IMEM_SIZE_BYTES),
        .DATA_WIDTH      (64),
        .NUM_PORTS       (2)
      ) u_dmem (
        .clk_i,
        .rst_ni,
        .req_i        (axi_dmem_req),
        .rsp_o        (axi_dmem_rsp),
        .initialized_o(dmem_initialized)
      );
    end else begin : gen_no_storage
      assign sram_initialized   = 1'b0;
      assign imem_initialized   = 1'b0;
      assign dmem_initialized   = 1'b0;
      assign imem_rdata         = '0;
      assign dmem_rdata         = '0;
      assign imem_req           = '0;
      assign imem_addr          = '0;
      assign dmem_req           = '0;
      assign dmem_we            = '0;
      assign dmem_addr          = '0;
      assign dmem_wdata         = '0;
      assign dmem_be            = '0;
      assign memory_response    = '0;
      assign mmio_write         = 1'b0;
      assign memory_outstanding = '0;
      assign memory_occupancy   = '0;
      $fatal(1, "Invalid MEMORY_BACKEND selection");
    end
  end
  // The accuracy population is the safe prefix, independent of BTQ sampling.
  `define BP_FE i_len5_datapath.u_fetch_stage
  `define BP_BE i_len5_datapath.u_backend
  `define BP_BU i_len5_datapath.u_backend.u_exec_stage.u_branch_unit
  typedef `LEN5_CFI_ID_T(Len5Cfg) bp_id_t;
  localparam int unsigned BpIds = 2 ** $bits(bp_id_t);
  localparam int unsigned BpWidth = Len5Cfg.LEN5_MULTIPLE_ISSUES;
  localparam int unsigned BpColumnBits = BpWidth > 1 ? $clog2(BpWidth) : 1;
  typedef enum int {BpL0, BpL1, BpDirection, BpRas, BpFinal} bp_source_e;
  localparam int unsigned BpSources = 5;

  typedef struct packed {
    logic present;
    logic resolved;
    logic tagged_provider;
    fetch_pkg::cfi_kind_t kind;
    fetch_pkg::ras_action_t hint;
    logic [ALEN-1:0] pc;
    logic [BpSources-1:0] covered;
    fetch_pkg::prediction_t [BpSources-1:0] prediction;
    fetch_pkg::resolution_t actual;
  } bp_sample_t;

  // Per-table accuracy needs the original predictions, including unselected slots.
  // Track them by accepted request order in the bench only.
  typedef struct packed {
    fetch_pkg::short_prediction_t [BpWidth-1:0] l0, l1;
    logic [BpWidth-1:0] extended;
    fetch_pkg::aligned_pc_t target;
  } bp_lookup_t;
  bp_lookup_t bp_lookups[$], lookup_reply;
  if (Len5Cfg.BP.L1_EN) begin : gen_bp_reply
    assign lookup_reply = '{l1: `BP_FE.gen_l1.l1_pred, extended: `BP_FE.gen_l1.extended,
        target: `BP_FE.gen_l1.extended_target, default: '0};
  end else begin : gen_no_bp_reply
    assign lookup_reply = '0;
  end
  bit bp_monitor_enable;
  bp_id_t bp_frontier;
  bp_sample_t bp_samples[BpIds];
  longint unsigned bp_covered[BpSources], bp_correct[BpSources];
  longint unsigned bp_type_count[4], bp_type_correct[4];
  longint unsigned bp_calls, bp_correct_calls, bp_returns, bp_correct_returns;
  longint unsigned bp_tagged, bp_tagged_correct, bp_mispredicts, bp_missing;
  longint unsigned bp_cycle, bp_detected_at, bp_first_issue_delay, bp_windows;
  bit bp_recovering, bp_restarted;

  initial bp_monitor_enable = $test$plusargs("bp_stats");

  function automatic bit bp_prediction_matches(
      logic predicted_taken, logic [ALEN-1:0] predicted_target,
      logic resolved_taken, logic [ALEN-1:0] resolved_target,
      bit check_target
  );
    return predicted_taken == resolved_taken &&
        (!check_target || !resolved_taken || predicted_target == resolved_target);
  endfunction

  /* verilator lint_off BLKSEQ */
  always @(posedge clk_i) begin : sample_bp_accuracy
    if (bp_monitor_enable && !rst_ni) begin
      bp_lookups.delete();
      bp_samples = '{default:bp_sample_t'('0)};
      bp_frontier = '1;
      bp_covered = '{default:0};
      bp_correct = '{default:0};
      bp_type_count = '{default:0};
      bp_type_correct = '{default:0};
      bp_calls = 0;
      bp_correct_calls = 0;
      bp_returns = 0;
      bp_correct_returns = 0;
      bp_tagged = 0;
      bp_tagged_correct = 0;
      bp_mispredicts = 0;
      bp_missing = 0;
      bp_cycle = 0;
      bp_windows = 0;
      bp_first_issue_delay = 0;
      bp_recovering = 0;
      bp_restarted = 0;
    end else if (bp_monitor_enable) begin
      bp_cycle++;
      if (`BP_FE.l1_reply && bp_lookups.size() != 0) begin
        bp_lookup_t reply;
        reply = lookup_reply;
        reply.l0 = bp_lookups[$].l0;
        bp_lookups[$] = reply;
      end
      if (`BP_FE.issue_valid && `BP_FE.spill_ready && !`BP_FE.flush_i) begin
        bp_id_t owner;
        owner = `BP_FE.mixer_spill.cfi_base;
        for (int lane = 0; lane < BpWidth; lane++) begin
          if (`BP_FE.delivered_cfi[lane]) begin
            bp_sample_t sample;
            int column;
            fetch_pkg::short_prediction_t l0, primary;
            sample = '0;
            sample.present = 1'b1;
            sample.pc = `BP_FE.mixer_spill.pred.first_pc + 64'(lane * ILEN_BYTE);
            sample.kind = tb_fetch_pkg::cfi_kind(`BP_FE.mixer_instr_spill[lane]);
            sample.hint = tb_fetch_pkg::ras_action(`BP_FE.mixer_instr_spill[lane], sample.kind);
            column = BpWidth == 1 ? 0 : int'(sample.pc[ILEN_BIT_SUFF+:BpColumnBits]);
            primary = bp_lookups[0].l1[column];
            l0 = bp_lookups[0].l0[column];
            sample.prediction[BpL0] = '{pc: sample.pc, hit: l0.hit, taken: l0.taken,
                target: tb_fetch_pkg::short_target(sample.pc, l0.offset)};
            sample.covered[BpL0] = Len5Cfg.BP.L0_EN && l0.hit && l0.kind == sample.kind;
            sample.prediction[BpL1] = '{pc: sample.pc, hit: primary.hit, taken: primary.taken,
                target: bp_lookups[0].extended[column] ?
                    (64'(bp_lookups[0].target) << ILEN_BIT_SUFF) :
                    tb_fetch_pkg::short_target(sample.pc, primary.offset)};
            sample.covered[BpL1] = Len5Cfg.BP.L1_EN && primary.hit &&
                primary.kind == sample.kind;
            sample.prediction[BpDirection].taken = `BP_FE.dir_taken[column];
            sample.covered[BpDirection] = `BP_FE.dir_valid[column] && sample.kind == fetch_pkg::CF_BRANCH;
            sample.tagged_provider = `BP_FE.direction_meta[column].tage_provider_valid;
            sample.prediction[BpFinal] = '{pc: sample.pc, hit: `BP_FE.mixer_spill.pred.taken[lane],
                taken: `BP_FE.mixer_spill.pred.taken[lane],
                target: `BP_FE.mixer_spill.pred.taken[lane] ? `BP_FE.predecode_redirect_pc : '0};
            sample.covered[BpFinal] = 1'b1;
            sample.prediction[BpRas] = sample.prediction[BpFinal];
            sample.covered[BpRas] = `BP_FE.u_fetch_prediction_unit.use_ras &&
                column == int'(`BP_FE.u_fetch_prediction_unit.selected_slot);
            bp_samples[owner] = sample;
            owner++;
          end
        end
      end

      if (`BP_FE.flush_i || `BP_FE.predecode_discard_younger) bp_lookups.delete();
      else begin
        if (`BP_FE.issue_valid && `BP_FE.spill_ready) void'(bp_lookups.pop_front());
        if (`BP_FE.pcgen_memif_valid && `BP_FE.memif_pcgen_ready)
          bp_lookups.push_back('{l0: `BP_FE.l0_pred, default: '0});
      end

      if (`BP_BE.branch_exec.valid && !`BP_BE.branch_exec.fault) begin
        bp_id_t owner;
        fetch_pkg::resolution_t actual;
        owner = `BP_BU.rs_bu_cfi_id;
        actual = '{pc: `BP_BU.rs_bu_curr_pc, taken: `BP_BE.branch_exec.taken,
            target: `BP_BU.res_target, mispredict: `BP_BU.res_mispredicted};
        if (bp_samples[owner].present && bp_samples[owner].pc == actual.pc) begin
          assert (actual.mispredict == !bp_prediction_matches(
              bp_samples[owner].prediction[BpFinal].taken,
              bp_samples[owner].prediction[BpFinal].target,
              actual.taken, actual.target, 1'b1))
            else $fatal(1, "Branch resolution disagrees with the full fetched prediction for %h", actual.pc);
          bp_samples[owner].resolved = 1'b1;
          bp_samples[owner].actual = actual;
        end
        if (actual.mispredict) begin
          bp_detected_at = bp_cycle;
          bp_recovering = 1;
          bp_restarted = 0;
        end
      end

      if (`BP_BE.fetch_safe_frontier_o != bp_frontier) begin
        int unsigned distance;
        distance = int'(bp_id_t'(`BP_BE.fetch_safe_frontier_o - bp_frontier));
        assert (distance < BpIds / 2);
        for (int unsigned next_id = 1; next_id <= distance; next_id++) begin
          bp_id_t owner;
          bp_sample_t sample;
          bit correct_final;
          owner = bp_frontier + bp_id_t'(next_id);
          sample = bp_samples[owner];
          if (sample.present && sample.resolved && sample.pc == sample.actual.pc) begin
            for (int source = 0; source < BpSources; source++) begin
              if (sample.covered[source]) begin
                bp_covered[source]++;
                bp_correct[source] += 64'(bp_prediction_matches(sample.prediction[source].taken,
                    sample.prediction[source].target, sample.actual.taken,
                    sample.actual.target, source != BpDirection));
              end
            end
            correct_final = bp_prediction_matches(sample.prediction[BpFinal].taken,
                    sample.prediction[BpFinal].target, sample.actual.taken,
                    sample.actual.target, 1'b1);
            bp_mispredicts += 64'(sample.actual.mispredict);
            bp_type_count[sample.kind]++;
            bp_type_correct[sample.kind] += 64'(correct_final);
            bp_calls += 64'(sample.hint[0]);
            bp_correct_calls += 64'(sample.hint[0] && correct_final);
            bp_returns += 64'(sample.hint[1]);
            bp_correct_returns += 64'(sample.hint[1] && correct_final);
            bp_tagged += 64'(sample.covered[BpDirection] && sample.tagged_provider);
            bp_tagged_correct += 64'(sample.covered[BpDirection] && sample.tagged_provider &&
                bp_prediction_matches(sample.prediction[BpDirection].taken,
                    sample.prediction[BpDirection].target, sample.actual.taken,
                    sample.actual.target, 1'b0));
          end else bp_missing++;
          bp_samples[owner].present = 1'b0;
        end
        bp_frontier = `BP_BE.fetch_safe_frontier_o;
      end

      if (i_len5_datapath.be_fe_cfi_restart) begin
        for (int entry = 0; entry < BpIds; entry++) begin
          if ($signed(bp_id_t'(entry) - i_len5_datapath.be_fe_cfi_cut) > 0)
            bp_samples[entry].present = 1'b0;
        end
        if (i_len5_datapath.be_fe_except_flush) bp_recovering = 0;
        else if (bp_recovering) bp_restarted = 1;
      end else if (bp_recovering && bp_restarted &&
          |(`BP_BE.issue_comm_valid & `BP_BE.comm_issue_ready)) begin
        bp_windows++;
        bp_first_issue_delay += bp_cycle - bp_detected_at;
        bp_recovering = 0;
      end
    end
  end
  /* verilator lint_on BLKSEQ */

  final if (bp_monitor_enable) begin
    $display("BP_ACCURACY %m source_order=l0,l1,direction,ras,final covered=%p correct=%p", bp_covered, bp_correct);
    $display("BP_ACCURACY %m cfi_order=none,branch,jal,jalr covered=%p correct=%p", bp_type_count, bp_type_correct);
    $display("BP_ACCURACY %m calls=%0d correct_calls=%0d returns=%0d correct_returns=%0d tagged_provider=%0d tagged_correct=%0d",
        bp_calls, bp_correct_calls, bp_returns, bp_correct_returns, bp_tagged, bp_tagged_correct);
    $display("BP_RECOVERY %m mispredicts=%0d restart_windows=%0d first_correct_issue_cycles=%0d missing_samples=%0d",
        bp_mispredicts, bp_windows, bp_first_issue_delay, bp_missing);
  end
  `undef BP_FE
  `undef BP_BE
  `undef BP_BU

endmodule
