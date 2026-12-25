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
// File: len5_config_pkg.sv
// Author: Michele Caon
// Date: 04/11/2021

package len5_config_pkg;
  // --------------------
  // GLOBAL CONFIGURATION
  // --------------------

  // Boot memory translation mode
  // ----------------------------
  typedef enum logic [1:0] {
    BARE,
    SV39,
    SV48
  } boot_mode_t;

  // ------------------------------
  // BRANCH PREDICTOR CONFIGURATION
  // ------------------------------

  // Direction predictor
  // -------------------
  typedef enum logic [1:0] {
    BP_OFF,
    BP_GSHARE,
    BP_TAGE
  } bp_dir_e;

  // The alternate is the next shorter tagged hit, or the BIM on a miss.
  typedef enum logic [1:0] {
    TAGE_ALWAYS_PROVIDER,  // Keep the longest tagged hit
    TAGE_WEAK_BIM,         // Use the BIM for a lone weak hit
    TAGE_WEAK_ALTERNATE,   // Use the alternate for any weak hit
    TAGE_WEAK_USELESS      // Use the alternate for a weak hit with zero usefulness
  } tage_weak_policy_t;

  // TAGE table parameters
  // ---------------------
  localparam int unsigned MAX_TAGE_TABLES = 8;

  typedef struct packed {
    int unsigned rows;
    int unsigned history_bits;
    int unsigned tag_bits;
    int unsigned counter_bits;
    int unsigned useful_bits;
  } tage_table_cfg_t;

  typedef tage_table_cfg_t [MAX_TAGE_TABLES-1:0] tage_tables_t;

  // Branch predictor parameters
  // ---------------------------
  typedef struct packed {
    bit L0_EN;
    int unsigned L0_ENTRIES;
    int unsigned L0_TAG_BITS;
    int unsigned L0_OFFSET_BITS;
    bit L1_EN;
    int unsigned L1_SETS;
    int unsigned L1_WAYS;
    int unsigned L1_TAG_BITS;
    int unsigned L1_OFFSET_BITS;
    int unsigned EBTB_ENTRIES;
    bp_dir_e DIR_PRED;
    int unsigned HISTORY_BITS;
    int unsigned HISTORY_CAPACITY;
    int unsigned DIR_ROWS;
    int unsigned DIR_CTR_BITS;
    int unsigned TAGE_N;
    tage_weak_policy_t TAGE_WEAK_POLICY;
    bit RAS_EN;
    int unsigned BTQ_DEPTH;
    int unsigned BTQ_ALLOC_WIDTH;
    tage_tables_t TAGE_TABLES;
  } branch_predictor_cfg_t;

  // TAGE training metadata
  // ----------------------
  typedef struct packed {
    int unsigned counter_bits;
    int unsigned useful_bits;
  } tage_training_cfg_t;

  function automatic tage_training_cfg_t tage_training_geometry(bp_dir_e mode, int unsigned count,
                                                                tage_tables_t tables);
    tage_training_cfg_t geometry;

    geometry = '{counter_bits: 1, useful_bits: 1};

    if (mode == BP_TAGE)
      for (int unsigned i = 0; i < count && i < MAX_TAGE_TABLES; i++) begin
        if (tables[i].counter_bits > geometry.counter_bits)
          geometry.counter_bits = tables[i].counter_bits;
        if (tables[i].useful_bits > geometry.useful_bits)
          geometry.useful_bits = tables[i].useful_bits;
      end

    return geometry;
  endfunction

  typedef enum {
    TAGE_COUNTER,
    TAGE_USEFUL
  } tage_training_field_e;

  function automatic int unsigned tage_training_width(
      bp_dir_e mode, int unsigned count, tage_tables_t tables, tage_training_field_e field);
    tage_training_cfg_t geometry;

    geometry = tage_training_geometry(mode, count, tables);

    case (field)
      TAGE_COUNTER: return geometry.counter_bits;
      default:      return geometry.useful_bits;
    endcase
  endfunction

  // Predictor address widths
  // ------------------------
  localparam int unsigned BP_TARGET_OFFSET_BITS = 13;

  function automatic int unsigned btq_index_bits(int unsigned depth);
    return depth > 1 ? $clog2(depth) : 1;
  endfunction

  // Bundle bits select the predictor row and tag. Low word bits select its column.
  function automatic int unsigned bp_pc_key_bits(branch_predictor_cfg_t unused_bp,
                                                 int unsigned fetch_width);
    int unsigned key_bits, table_bits;

    key_bits   = unused_bp.L0_EN ? unused_bp.L0_TAG_BITS : 0;
    table_bits = $clog2(unused_bp.L1_SETS) + unused_bp.L1_TAG_BITS;

    if (unused_bp.L1_EN && table_bits > key_bits) key_bits = table_bits;

    table_bits = $clog2(unused_bp.DIR_ROWS);

    if (unused_bp.DIR_PRED != BP_OFF && table_bits > key_bits) key_bits = table_bits;

    if (unused_bp.DIR_PRED == BP_TAGE)
      for (int i = 0; i < unused_bp.TAGE_N && i < MAX_TAGE_TABLES; i++) begin
        table_bits = $clog2(unused_bp.TAGE_TABLES[i].rows) + unused_bp.TAGE_TABLES[i].tag_bits;

        if (table_bits > key_bits) key_bits = table_bits;
      end

    key_bits += $clog2(fetch_width);

    return key_bits == 0 ? 1 : key_bits;
  endfunction

  // Branch predictor defaults
  // -------------------------
  localparam branch_predictor_cfg_t DEFAULT_BRANCH_PREDICTOR_CFG = '{
      L0_EN: 1'b1,
      L0_ENTRIES: 8,
      L0_TAG_BITS: 12,
      L0_OFFSET_BITS: BP_TARGET_OFFSET_BITS,
      L1_EN: 1'b1,
      L1_SETS: 128,
      L1_WAYS: 2,
      L1_TAG_BITS: 18,
      L1_OFFSET_BITS: BP_TARGET_OFFSET_BITS,
      EBTB_ENTRIES: 64,
      DIR_PRED: BP_GSHARE,
      HISTORY_BITS: 64,
      HISTORY_CAPACITY: 0,
      DIR_ROWS: 256,
      DIR_CTR_BITS: 2,
      TAGE_N: 6,
      TAGE_WEAK_POLICY: TAGE_WEAK_BIM,
      RAS_EN: 1'b1,
      BTQ_DEPTH: 16,
      BTQ_ALLOC_WIDTH: 0,
      TAGE_TABLES: '{
          0: '{128, 2, 7, 3, 2},
          1: '{128, 4, 7, 3, 2},
          2: '{256, 8, 8, 3, 2},
          3: '{256, 16, 8, 3, 2},
          4: '{128, 32, 9, 3, 2},
          5: '{128, 64, 9, 3, 2},
          default: '0
      }
  };

  // -----------------------
  // RESULT PORT CONNECTIONS
  // -----------------------
  // Station order matches expipe_pkg::cdb_source_t. Byte zero denotes
  // padding. The least significant byte has the highest priority.
  localparam int unsigned CDB_CHANNELS = 8;
  localparam int unsigned CDB_RANKS    = 8;
  localparam int unsigned CDB_STATIONS = 7;

  typedef logic [7:0]                          cdb_pair_t;
  typedef cdb_pair_t  [CDB_RANKS-1:0]          cdb_row_t;
  typedef cdb_row_t   [CDB_CHANNELS-1:0]       cdb_rows_t;
  typedef logic       [CDB_STATIONS-1:0][7:0] cdb_masks_t;

  localparam cdb_pair_t CDB_NONE   = 0;
  localparam cdb_pair_t PORT_STORE = 1;
  localparam cdb_pair_t PORT_LOAD  = 2;
  localparam cdb_pair_t PORT_BR    = 3;
  localparam cdb_pair_t PORT_ALU   = 4;
  localparam cdb_pair_t PORT_MUL   = 5;
  localparam cdb_pair_t PORT_DIV   = 6;
  localparam cdb_pair_t PORT_FPU   = 7;
  localparam cdb_row_t  CDB_AUTO   = '1;

  // Local result selection is independent of the global CDB rank.
  localparam int unsigned EU_STATIC   = 0;
  localparam int unsigned RS_STATIC   = 1;
  localparam int unsigned RS_SHARED   = 2;
  localparam int unsigned RESULT_AUTO = 3;

  // ------------------
  // USER CONFIGURATION
  // ------------------
  localparam int unsigned BB_MERGE_OFF      = 0;
  localparam int unsigned BB_MERGE_BACKWARD = 1;
  localparam int unsigned BB_MERGE_FORWARD  = 2;

  typedef struct packed {
    boot_mode_t BOOT_VM_MODE;  // BARE|SV39|SV48

    // Boot program counter
    logic [63:0] BOOT_PC;

    // ----------------
    // FEATURE SWITCHES
    // ----------------

    // Multi-issue architecture
    // ------------------------
    int unsigned LEN5_MULTIPLE_ISSUES;  // instructions per fetch bundle
    int unsigned ISSUE_WIDTH;  // maximum instructions dispatched per cycle
    bit ISSUE_DECODE_SPILL_EN;
    bit ALU_USE_FIFO;
    int unsigned ALU_FIFO_DEPTH;
    int unsigned ALU_ISSUE_WIDTH;
    bit MULT_USE_FIFO;
    int unsigned MULT_FIFO_DEPTH;
    int unsigned MULT_ISSUE_WIDTH;
    bit DIV_USE_FIFO;
    int unsigned DIV_FIFO_DEPTH;
    int unsigned DIV_ISSUE_WIDTH;
    bit FPU_USE_FIFO;
    int unsigned FPU_FIFO_DEPTH;
    int unsigned FPU_ISSUE_WIDTH;
    bit BU_USE_FIFO;
    int unsigned BU_FIFO_DEPTH;
    int unsigned BU_ISSUE_WIDTH;
    bit LSU_USE_FIFO;
    int unsigned LSU_FIFO_DEPTH;
    int unsigned LSU_ISSUE_WIDTH;
    int unsigned LDBUFF_ISSUE_WIDTH;
    int unsigned STBUFF_ISSUE_WIDTH;

    // Enable M extension support
    // --------------------------
    bit LEN5_M_EN;    // integer hardware multiplication and division
    bit LEN5_DIV_EN;  // integer division (not compliant if set to 0)

    // Enable floating-point support (F,D extensions)
    // ----------------------------------------------
    bit LEN5_F_EN;  // single-precision instructions
    bit LEN5_D_EN;  // double-precision instructions

    // Enable C extension support
    // --------------------------
    // NOTE: CURRENTLY UNSUPPORTED
    bit LEN5_C_EN;  // compressed instructions

    // Enable A extension support
    // --------------------------
    // NOTE: CURRENTLY UNSUPPORTED
    bit LEN5_A_EN;  // atomic instructions

    // Enable store-to-load forwarding
    // -------------------------------
    // This switch instantiates a small cache with the same size as store buffer
    // inside the Load-Store Unit. This cache records the store buffer entry
    // containing the latest instruction that wrote a certain memory location.
    // When a load instruction accesses the same location, the forwarding of the
    // stored result is attempted.
    // IMPORTANT: this feature breaks reads from memory-mapped devices, therefore
    // it is only applied to memory addresses outside of the region masked by
    // 'MMAP_MASK' (defined above).
    bit LEN5_STORE_LOAD_FWD_EN;

    // Maximum number of execution units
    // ---------------------------------
    // load buffer, store buffer, branch unit, ALU, MULT, DIV, FPU
    int unsigned MAX_EU_N;

    // Memory
    // ------
    // If defined, instantiate a byte selector in the load buffer. All memory
    // accesses are aligned on 64 bits, and the selector picks the correct
    // word/halfword/byte from it the fetched doubleword.
    bit ONLY_DOUBLEWORD_MEM_ACCESSES;

    // CSRs
    // ----
    // If defined, instantiate additional performance counters (mcycle and
    // minstret are always instantiated). See 'csrs.sv' to see what counters are
    // available in LEN5.
    bit LEN5_CSR_HPMCOUNTERS_EN;

    // Memory-mapped devices
    // ---------------------
    // Address mask for memory-mapped devices
    // This mask defines the address range that is reserved to memory-mapped
    // devices. Store-to-load forwarding (see below) in this region is not
    // performed. This must be consistent with PERI_BASE in `len5.h`.
    logic [63:0] MMAP_MASK;  // above 512MB

    // Frontend parameters
    // -------------------
    // BPU g-share predictor global history length
    int unsigned BPU_HLEN;
    // BPU Branch Target Buffer (BTB) addressing bits (the remaining ones are used
    // as tag)
    int unsigned BPU_BTB_BITS;

    // -------------------
    // PIPELINE PARAMETERS
    // -------------------
    // The following switches enable or disable some of the sequential elements
    // inside some functional units, therefore reducing the latency at the
    // expense of increased delay on the involved lines. The increased delay
    // may impact on the operation frequency if the combinational unit enters
    // the processor critical path. The pipeline of the processor can handle
    // functional units with arbitrary latency, including 0-cycle, so this
    // changes do not require any modification.

    // Fetch stage
    // -----------
    // Return Address Stack (RAS) depth
    int unsigned RAS_DEPTH;

    // Fetch memory interface
    int unsigned FETCH_MEMIF_FIFO_DEPTH;  // completion queue entries (positive power of two)
    // Drain ordered fetch responses when memory cannot cancel accepted requests.
    bit FETCH_MEM_DRAIN_ON_FLUSH;
    // Retain accepted load tags across flush when the memory cannot cancel requests.
    bit LOAD_BUFFER_DRAIN_ON_FLUSH;
    // NOTE: if the memory is 0-latency, at least one of the fetch unit registers
    // must be enabled (i.e., not skipped). Therefore, at least one of the
    // following switches must be commented in this case.
    bit FETCH_REQ_SPILL_SKIP; // memory requests from the fetch unit are directly passed to the memory
    bit FETCH_ANS_SPILL_SKIP;  // fetched instructions are directly passed to the issue stage

    // ------------------
    // EXECUTION PIPELINE
    // ------------------

    // Issue queue
    // -----------
    int unsigned IQ_DEPTH;  // number of entries in the issue queue

    // Load/store unit
    // ---------------
    int unsigned LDBUFF_DEPTH;  // number of entries in the load buffer (positive power of two)
    int unsigned STBUFF_DEPTH;  // number of entries in the store buffer (positive power of two)
    bit LSU_SPILL_SKIP;  // make address adder fully combinational
    bit LDBUFF_RR_ARBITER;  // round-robin load address selection instead of fixed priority
    bit LDBUFF_PIPE_DEP_EN;  // register the load dependency decision before requesting memory

    // Common data bus
    // ---------------
    int unsigned NUM_CDB;
    cdb_rows_t   CDB_ROWS;  // CDB_AUTO or one packed priority list per channel
    int unsigned ALU_RESULT_POLICY;
    int unsigned MULT_RESULT_POLICY;
    int unsigned DIV_RESULT_POLICY;
    int unsigned FPU_RESULT_POLICY;

    // Integer ALU
    // -----------
    int unsigned ALU_NUM_UNITS;
    int unsigned ALU_RS_DEPTH;
    bit ALU_SPILL_SKIP;  // make the ALU fully combinational
    bit ALU_RR_ARBITER;  // round-robin arbiter for the reservation station

    // Integer multiplier
    // ------------------
    int unsigned MULT_NUM_UNITS;
    int unsigned MULT_RS_DEPTH;
    bit LEN5_MULT_SERIAL;
    int unsigned MULT_PIPE_DEPTH;  // pipeline stages (only if 'LEN5_MULT_SERIAL' is 0)
    bit MULT_RR_ARBITER;  // round-robin arbiter for the reservation station

    // Integer divider
    // ---------------
    int unsigned DIV_NUM_UNITS;
    int unsigned DIV_RS_DEPTH;
    bit DIV_RR_ARBITER;  // round-robin arbiter for the reservation station

    // Floating-point unit
    // -------------------
    int unsigned FPU_NUM_UNITS;
    int unsigned FPU_RS_DEPTH;
    bit FPU_RR_ARBITER;  // round-robin arbiter for the reservation station
    int unsigned FPU_PIPE_DEPTH;  // pipeline stages
    int unsigned FPU_PIPE_CONFIG;  // FPnew placement (0 BEFORE, 1 AFTER, 2 INSIDE, 3 DISTRIBUTED)
    bit FPU_SPILL_SKIP;  // skip input registers

    // Branch unit
    // -----------
    int unsigned BU_RS_DEPTH;
    bit BU_SPILL_SKIP;  // make the target address adder fully combinational
    bit BU_EX_RR_ARBITER;
    bit BU_CDB_RR_ARBITER;

    // Basic blocks
    // ------------
    bit BB_COMMIT_EN;
    int unsigned BB_MERGE_MODE;
    int unsigned BB_DEPTH;
    int unsigned BB_MAX_INSTR;
    int unsigned BB_MAX_STORES;

    // Regions guaranteed to accept aligned writes
    // -------------------------------------------
    // A zero size with no legacy memory forces precise store replay.
    logic [63:0] BB_DMEM_BASE;
    int unsigned BB_DMEM_SIZE;
    bit BB_LEGACY_MEM;
    logic [63:0] BB_SERIAL_ADDR;
    logic [63:0] BB_EXIT_ADDR;

    // Commit stage
    // ------------
    int unsigned PHYS_REGS;
    int unsigned CHECKPOINT_DEPTH;
    int unsigned ROB_DEPTH;  // Number of entries in the ROB
    bit COMMIT_SPILL_SKIP;  // directly connect the commit CU to the ROB output
    logic [1:0] BPU_INIT_C2B;
    branch_predictor_cfg_t BP;
  } len5_user_cfg_t;

  // ------------------------
  // ELABORATED CONFIGURATION
  // ------------------------
  typedef struct packed {
    boot_mode_t BOOT_VM_MODE;
    logic [63:0] BOOT_PC;
    int unsigned LEN5_MULTIPLE_ISSUES;
    int unsigned ISSUE_WIDTH;
    bit ISSUE_DECODE_SPILL_EN;
    bit ALU_USE_FIFO;
    int unsigned ALU_FIFO_DEPTH;
    int unsigned ALU_ISSUE_WIDTH;
    bit MULT_USE_FIFO;
    int unsigned MULT_FIFO_DEPTH;
    int unsigned MULT_ISSUE_WIDTH;
    bit DIV_USE_FIFO;
    int unsigned DIV_FIFO_DEPTH;
    int unsigned DIV_ISSUE_WIDTH;
    bit FPU_USE_FIFO;
    int unsigned FPU_FIFO_DEPTH;
    int unsigned FPU_ISSUE_WIDTH;
    bit BU_USE_FIFO;
    int unsigned BU_FIFO_DEPTH;
    int unsigned BU_ISSUE_WIDTH;
    bit LSU_USE_FIFO;
    int unsigned LSU_FIFO_DEPTH;
    int unsigned LSU_ISSUE_WIDTH;
    int unsigned LDBUFF_ISSUE_WIDTH;
    int unsigned STBUFF_ISSUE_WIDTH;

    bit LEN5_M_EN;
    bit LEN5_DIV_EN;
    bit LEN5_F_EN;
    bit LEN5_D_EN;
    bit LEN5_C_EN;
    bit LEN5_A_EN;
    bit LEN5_STORE_LOAD_FWD_EN;
    int unsigned MAX_EU_N;
    bit ONLY_DOUBLEWORD_MEM_ACCESSES;
    bit LEN5_CSR_HPMCOUNTERS_EN;
    logic [63:0] MMAP_MASK;
    int unsigned BPU_HLEN;
    int unsigned BPU_BTB_BITS;
    int unsigned RAS_DEPTH;
    int unsigned FETCH_MEMIF_FIFO_DEPTH;
    bit FETCH_MEM_DRAIN_ON_FLUSH;
    bit LOAD_BUFFER_DRAIN_ON_FLUSH;
    bit FETCH_REQ_SPILL_SKIP;
    bit FETCH_ANS_SPILL_SKIP;
    int unsigned IQ_DEPTH;
    int unsigned LDBUFF_DEPTH;
    int unsigned STBUFF_DEPTH;
    bit LSU_SPILL_SKIP;
    bit LDBUFF_RR_ARBITER;
    bit LDBUFF_PIPE_DEP_EN;
    int unsigned NUM_CDB;
    cdb_rows_t   CDB_ROWS;
    int unsigned ALU_RESULT_POLICY;
    int unsigned MULT_RESULT_POLICY;
    int unsigned DIV_RESULT_POLICY;
    int unsigned FPU_RESULT_POLICY;
    int unsigned ALU_NUM_UNITS;
    int unsigned ALU_RS_DEPTH;
    bit ALU_SPILL_SKIP;
    bit ALU_RR_ARBITER;
    int unsigned MULT_NUM_UNITS;
    int unsigned MULT_RS_DEPTH;
    bit LEN5_MULT_SERIAL;
    int unsigned MULT_PIPE_DEPTH;
    bit MULT_RR_ARBITER;
    int unsigned DIV_NUM_UNITS;
    int unsigned DIV_RS_DEPTH;
    bit DIV_RR_ARBITER;
    int unsigned FPU_NUM_UNITS;
    int unsigned FPU_RS_DEPTH;
    bit FPU_RR_ARBITER;
    int unsigned FPU_PIPE_DEPTH;
    int unsigned FPU_PIPE_CONFIG;
    bit FPU_SPILL_SKIP;
    int unsigned BU_RS_DEPTH;
    bit BU_SPILL_SKIP;
    bit BU_EX_RR_ARBITER;
    bit BU_CDB_RR_ARBITER;
    bit BB_COMMIT_EN;
    int unsigned BB_MERGE_MODE;
    int unsigned BB_DEPTH;
    int unsigned BB_MAX_INSTR;
    int unsigned BB_MAX_STORES;
    logic [63:0] BB_DMEM_BASE;
    int unsigned BB_DMEM_SIZE;
    bit BB_LEGACY_MEM;
    logic [63:0] BB_SERIAL_ADDR;
    logic [63:0] BB_EXIT_ADDR;
    int unsigned PHYS_REGS;
    int unsigned CHECKPOINT_DEPTH;
    int unsigned ROB_DEPTH;
    bit COMMIT_SPILL_SKIP;
    logic [1:0] BPU_INIT_C2B;
    branch_predictor_cfg_t BP;

    // Computed once by build_config; consumers reuse these fields.
    int unsigned LEN5_MULTIPLE_ISSUES_BITS;
    int unsigned CFI_ID_BITS;
    int unsigned LWIDTH;
    int unsigned FLEN;
    int unsigned LDBUFF_TAG_W;
    int unsigned STBUFF_TAG_W;
    int unsigned BUFF_IDX_LEN;
    int unsigned ROB_IDX_LEN;
    int unsigned COMMIT_UNIT_DEPTH;
    int unsigned IQ_IDX_LEN;
    int unsigned MULT_EU_N;
    int unsigned DIV_EU_N;
    int unsigned FP_EU_N;
    int unsigned EU_N;
    int unsigned CDB_PORTS;
    cdb_masks_t  CDB_OUTPUTS;
    cdb_masks_t  CDB_MASK;
    int unsigned REGSTAT_CNT_W;
    int unsigned IMEM_DATA_WIDTH;
    int unsigned TAG_COUNT;
    int unsigned AXI_COUNT_WIDTH;
  } len5_cfg_t;
  typedef len5_cfg_t len5_cfg;

  // --------------------------
  // DEFAULT USER CONFIGURATION
  // --------------------------
  localparam len5_user_cfg_t DEFAULT_LEN5_USER_CFG = '{
      BOOT_VM_MODE: BARE,
      BOOT_PC: 64'h180,
      LEN5_MULTIPLE_ISSUES: 32'd8,
      ISSUE_WIDTH: 32'd1,
      ISSUE_DECODE_SPILL_EN: 1'b1,
      ALU_USE_FIFO: 1'b0,
      ALU_FIFO_DEPTH: 32'd4,
      ALU_ISSUE_WIDTH: 32'd1,
      MULT_USE_FIFO: 1'b0,
      MULT_FIFO_DEPTH: 32'd4,
      MULT_ISSUE_WIDTH: 32'd1,
      DIV_USE_FIFO: 1'b0,
      DIV_FIFO_DEPTH: 32'd4,
      DIV_ISSUE_WIDTH: 32'd1,
      FPU_USE_FIFO: 1'b0,
      FPU_FIFO_DEPTH: 32'd4,
      FPU_ISSUE_WIDTH: 32'd1,
      BU_USE_FIFO: 1'b0,
      BU_FIFO_DEPTH: 32'd4,
      BU_ISSUE_WIDTH: 32'd1,
      LSU_USE_FIFO: 1'b0,
      LSU_FIFO_DEPTH: 32'd4,
      LSU_ISSUE_WIDTH: 32'd1,
      LDBUFF_ISSUE_WIDTH: 32'd1,
      STBUFF_ISSUE_WIDTH: 32'd1,

      LEN5_M_EN: 1'b1,
      LEN5_DIV_EN: 1'b1,
      LEN5_F_EN: 1'b1,
      LEN5_D_EN: 1'b1,
      LEN5_C_EN: 1'b0,
      LEN5_A_EN: 1'b0,
      LEN5_STORE_LOAD_FWD_EN: 1'b1,
      MAX_EU_N: 32'd6,
      ONLY_DOUBLEWORD_MEM_ACCESSES: 1'b0,
      LEN5_CSR_HPMCOUNTERS_EN: 1'b0,
      MMAP_MASK: 64'hffffffffe0000000,
      BPU_HLEN: 32'd4,
      BPU_BTB_BITS: 32'd4,
      RAS_DEPTH: 32'd4,
      FETCH_MEMIF_FIFO_DEPTH: 32'd8,
      FETCH_MEM_DRAIN_ON_FLUSH: 1'b1,
      LOAD_BUFFER_DRAIN_ON_FLUSH: 1'b1,
      FETCH_REQ_SPILL_SKIP: 1'b1,
      FETCH_ANS_SPILL_SKIP: 1'b0,
      IQ_DEPTH: 32'd16,
      LDBUFF_DEPTH: 32'd8,
      STBUFF_DEPTH: 32'd16,
      LSU_SPILL_SKIP: 1'b1,
      LDBUFF_RR_ARBITER: 1'b0,
      LDBUFF_PIPE_DEP_EN: 1'b0,
      NUM_CDB: 32'd1,
      CDB_ROWS: '1,
      ALU_RESULT_POLICY: RESULT_AUTO,
      MULT_RESULT_POLICY: RESULT_AUTO,
      DIV_RESULT_POLICY: RESULT_AUTO,
      FPU_RESULT_POLICY: RESULT_AUTO,
      ALU_NUM_UNITS: 32'd1,
      ALU_RS_DEPTH: 32'd8,
      ALU_SPILL_SKIP: 1'b1,
      ALU_RR_ARBITER: 1'b1,
      MULT_NUM_UNITS: 32'd1,
      MULT_RS_DEPTH: 32'd4,
      LEN5_MULT_SERIAL: 1'b0,
      MULT_PIPE_DEPTH: 32'd1,
      MULT_RR_ARBITER: 1'b1,
      DIV_NUM_UNITS: 32'd1,
      DIV_RS_DEPTH: 32'd4,
      DIV_RR_ARBITER: 1'b1,
      FPU_NUM_UNITS: 32'd1,
      FPU_RS_DEPTH: 32'd8,
      FPU_RR_ARBITER: 1'b1,
      FPU_PIPE_DEPTH: 32'd4,
      FPU_PIPE_CONFIG: 32'd0,
      FPU_SPILL_SKIP: 1'b1,
      BU_RS_DEPTH: 32'd4,
      BU_SPILL_SKIP: 1'b1,
      BU_EX_RR_ARBITER: 1'b0,
      BU_CDB_RR_ARBITER: 1'b0,
      BB_COMMIT_EN: 1'b0,
      BB_MERGE_MODE: BB_MERGE_OFF,
      BB_DEPTH: 32'd8,
      BB_MAX_INSTR: 32'd8,
      BB_MAX_STORES: 32'd1,
      BB_DMEM_BASE: '0,
      BB_DMEM_SIZE: '0,
      BB_LEGACY_MEM: '0,
      BB_SERIAL_ADDR: '0,
      BB_EXIT_ADDR: '0,
      PHYS_REGS: 32'd128,
      CHECKPOINT_DEPTH: 32'd8,
      ROB_DEPTH: 32'd32,
      COMMIT_SPILL_SKIP: 1'b1,
      BPU_INIT_C2B: 2'd2,
      BP: DEFAULT_BRANCH_PREDICTOR_CFG
  };

  // ------------------------
  // CONFIGURATION DERIVATION
  // ------------------------
  // A merged entry can retain one terminal CFI per original block, even
  // after all their ROB tags have been reused. Replay still needs a full ROB.
  function automatic int unsigned cfi_window_bound(int unsigned fetch_width, int unsigned iq_depth,
                                                   int unsigned rob_depth, bit block_commit,
                                                   int unsigned block_depth, bit merge,
                                                   bit decode_spill, bit commit_spill_skip);
    int unsigned block_bound, backend_bound;

    block_bound   = merge ? block_depth * block_depth : block_depth;
    backend_bound = block_commit && block_bound > rob_depth ? block_bound : rob_depth;

    return (5 + (decode_spill ? 2 : 0)) * fetch_width +
        iq_depth + 2 * backend_bound + (commit_spill_skip ? 0 : 2);
  endfunction

  // All routing helpers are evaluated on parameters only.
  // Retain unit grouping when every connected output has a producer.
  function automatic int unsigned result_policy(int unsigned requested, logic [7:0] outputs, int unsigned unit_count);
    if (requested != RESULT_AUTO) return requested;
    return $countones(outputs) > unit_count ? RS_SHARED : EU_STATIC;
  endfunction

  function automatic cdb_pair_t cdb_pair(cdb_pair_t station, int unsigned local_port = 0);
    if (station < PORT_STORE || station > PORT_FPU || local_port >= 8)
      $fatal(1, "Invalid CDB station or local port");
    return station + cdb_pair_t'(8 * local_port);
  endfunction

  function automatic int unsigned cdb_channel(len5_cfg unused_cfg, logic [2:0] station, int unsigned local_port);
    for (int k = 0; k < CDB_CHANNELS; k++) begin
      for (int r = 0; r < CDB_RANKS; r++) begin
        if (unused_cfg.CDB_ROWS[k][r] == cdb_pair(cdb_pair_t'(station) + 8'd1, local_port)) return k;
      end
    end

    return CDB_CHANNELS;
  endfunction

  // Defaults list one path per singleton and one ALU path per connected
  // unit, up to the channel count. Shared groups are formed by the RS.
  function automatic cdb_row_t default_cdb_row(len5_user_cfg_t unused_cfg, int unsigned k);
    cdb_row_t row;
    cdb_pair_t alu, mul, div, fpu;
    int rank;

    row  = '0;
    alu  = k < unused_cfg.ALU_NUM_UNITS ? cdb_pair(PORT_ALU, k) : CDB_NONE;
    mul  = unused_cfg.LEN5_M_EN ? PORT_MUL : CDB_NONE;
    div  = unused_cfg.LEN5_DIV_EN ? PORT_DIV : CDB_NONE;
    fpu  = unused_cfg.LEN5_F_EN || unused_cfg.LEN5_D_EN ? PORT_FPU : CDB_NONE;
    rank = 0;

    if (k < unused_cfg.NUM_CDB) begin
      if (unused_cfg.NUM_CDB == 1) row = {CDB_NONE, fpu, div, mul, alu, PORT_BR, PORT_LOAD, PORT_STORE};
      else begin
        case (k)
          0: row[3:0] = {unused_cfg.NUM_CDB == 2 ? PORT_BR : CDB_NONE, div, mul, alu};
          1: row[3:0] = {unused_cfg.NUM_CDB == 2 ? fpu : CDB_NONE, unused_cfg.NUM_CDB == 2 ? PORT_STORE : CDB_NONE, alu, PORT_LOAD};
          2: row[3:0] = {unused_cfg.NUM_CDB == 3 ? fpu : CDB_NONE, PORT_STORE, alu, PORT_BR};
          3: row[1:0] = {alu, fpu};
          default: row[0] = alu;
        endcase
      end
    end

    // Omit disabled stations without leaving gaps in a default list.
    default_cdb_row = '0;

    for (int r = 0; r < CDB_RANKS; r++) begin
      if (row[r] != CDB_NONE) begin
        default_cdb_row[rank] = row[r];
        rank++;
      end
    end
  endfunction

  function automatic len5_cfg build_config(len5_user_cfg_t user_cfg);
    len5_cfg cfg;
    int unsigned cfi_bound;

    cfg.BOOT_VM_MODE = user_cfg.BOOT_VM_MODE;
    cfg.BOOT_PC = user_cfg.BOOT_PC;
    cfg.LEN5_MULTIPLE_ISSUES = user_cfg.LEN5_MULTIPLE_ISSUES;
    cfg.ISSUE_WIDTH = user_cfg.ISSUE_WIDTH;
    cfg.ALU_USE_FIFO = user_cfg.ALU_USE_FIFO;
    cfg.ALU_FIFO_DEPTH = user_cfg.ALU_FIFO_DEPTH;
    cfg.ALU_ISSUE_WIDTH = user_cfg.ALU_ISSUE_WIDTH;
    cfg.MULT_USE_FIFO = user_cfg.MULT_USE_FIFO;
    cfg.MULT_FIFO_DEPTH = user_cfg.MULT_FIFO_DEPTH;
    cfg.MULT_ISSUE_WIDTH = user_cfg.MULT_ISSUE_WIDTH;
    cfg.DIV_USE_FIFO = user_cfg.DIV_USE_FIFO;
    cfg.DIV_FIFO_DEPTH = user_cfg.DIV_FIFO_DEPTH;
    cfg.DIV_ISSUE_WIDTH = user_cfg.DIV_ISSUE_WIDTH;
    cfg.FPU_USE_FIFO = user_cfg.FPU_USE_FIFO;
    cfg.FPU_FIFO_DEPTH = user_cfg.FPU_FIFO_DEPTH;
    cfg.FPU_ISSUE_WIDTH = user_cfg.FPU_ISSUE_WIDTH;
    cfg.BU_USE_FIFO = user_cfg.BU_USE_FIFO;
    cfg.BU_FIFO_DEPTH = user_cfg.BU_FIFO_DEPTH;
    cfg.BU_ISSUE_WIDTH = user_cfg.BU_ISSUE_WIDTH;
    cfg.LSU_USE_FIFO = user_cfg.LSU_USE_FIFO;
    cfg.LSU_FIFO_DEPTH = user_cfg.LSU_FIFO_DEPTH;
    cfg.LSU_ISSUE_WIDTH = user_cfg.LSU_ISSUE_WIDTH;
    cfg.LDBUFF_ISSUE_WIDTH = user_cfg.LDBUFF_ISSUE_WIDTH;
    cfg.STBUFF_ISSUE_WIDTH = user_cfg.STBUFF_ISSUE_WIDTH;

    cfg.ISSUE_DECODE_SPILL_EN = user_cfg.ISSUE_DECODE_SPILL_EN;
    cfg.LEN5_M_EN = user_cfg.LEN5_M_EN;
    cfg.LEN5_DIV_EN = user_cfg.LEN5_DIV_EN;
    cfg.LEN5_F_EN = user_cfg.LEN5_F_EN;
    cfg.LEN5_D_EN = user_cfg.LEN5_D_EN;
    cfg.LEN5_C_EN = user_cfg.LEN5_C_EN;
    cfg.LEN5_A_EN = user_cfg.LEN5_A_EN;
    cfg.LEN5_STORE_LOAD_FWD_EN = user_cfg.LEN5_STORE_LOAD_FWD_EN;
    cfg.MAX_EU_N = user_cfg.MAX_EU_N;
    cfg.ONLY_DOUBLEWORD_MEM_ACCESSES = user_cfg.ONLY_DOUBLEWORD_MEM_ACCESSES;
    cfg.LEN5_CSR_HPMCOUNTERS_EN = user_cfg.LEN5_CSR_HPMCOUNTERS_EN;
    cfg.MMAP_MASK = user_cfg.MMAP_MASK;
    cfg.BPU_HLEN = user_cfg.BPU_HLEN;
    cfg.BPU_BTB_BITS = user_cfg.BPU_BTB_BITS;
    cfg.RAS_DEPTH = user_cfg.RAS_DEPTH;
    cfg.FETCH_MEMIF_FIFO_DEPTH = user_cfg.FETCH_MEMIF_FIFO_DEPTH;
    cfg.FETCH_MEM_DRAIN_ON_FLUSH = user_cfg.FETCH_MEM_DRAIN_ON_FLUSH;
    cfg.LOAD_BUFFER_DRAIN_ON_FLUSH = user_cfg.LOAD_BUFFER_DRAIN_ON_FLUSH;
    cfg.FETCH_REQ_SPILL_SKIP = user_cfg.FETCH_REQ_SPILL_SKIP;
    cfg.FETCH_ANS_SPILL_SKIP = user_cfg.FETCH_ANS_SPILL_SKIP;
    cfg.IQ_DEPTH = user_cfg.IQ_DEPTH;
    cfg.LDBUFF_DEPTH = user_cfg.LDBUFF_DEPTH;
    cfg.STBUFF_DEPTH = user_cfg.STBUFF_DEPTH;
    cfg.LSU_SPILL_SKIP = user_cfg.LSU_SPILL_SKIP;
    cfg.LDBUFF_RR_ARBITER = user_cfg.LDBUFF_RR_ARBITER;
    cfg.LDBUFF_PIPE_DEP_EN = user_cfg.LDBUFF_PIPE_DEP_EN;

    // Connected output indices and destination channels can differ.
    // The destination mask population bounds simultaneous transfers.
    cfg.NUM_CDB       = user_cfg.NUM_CDB;
    cfg.CDB_ROWS      = user_cfg.CDB_ROWS;
    cfg.CDB_PORTS     = 1;
    cfg.CDB_OUTPUTS   = '0;
    cfg.CDB_MASK      = '0;

    for (int k = 0; k < CDB_CHANNELS; k++) begin
      if (cfg.CDB_ROWS[k] == CDB_AUTO) cfg.CDB_ROWS[k] = default_cdb_row(user_cfg, k);

      for (int r = 0; r < CDB_RANKS; r++) begin
        cdb_pair_t pair;
        int unsigned station, port_idx;

        pair     = cfg.CDB_ROWS[k][r];
        station  = 32'(pair[2:0]) - 1;
        port_idx = 32'(pair[7:3]);

        if (station < CDB_STATIONS && port_idx < 8) begin
          cfg.CDB_OUTPUTS[station][port_idx] = 1'b1;
          cfg.CDB_MASK[station][k]           = 1'b1;
          if (port_idx >= cfg.CDB_PORTS) cfg.CDB_PORTS = port_idx + 1;
        end
      end
    end

    cfg.ALU_RESULT_POLICY  = result_policy(user_cfg.ALU_RESULT_POLICY, cfg.CDB_OUTPUTS[PORT_ALU-1], user_cfg.ALU_NUM_UNITS);
    cfg.MULT_RESULT_POLICY = result_policy(user_cfg.MULT_RESULT_POLICY, cfg.CDB_OUTPUTS[PORT_MUL-1], user_cfg.MULT_NUM_UNITS);
    cfg.DIV_RESULT_POLICY  = result_policy(user_cfg.DIV_RESULT_POLICY, cfg.CDB_OUTPUTS[PORT_DIV-1], user_cfg.DIV_NUM_UNITS);
    cfg.FPU_RESULT_POLICY  = result_policy(user_cfg.FPU_RESULT_POLICY, cfg.CDB_OUTPUTS[PORT_FPU-1], user_cfg.FPU_NUM_UNITS);

    cfg.ALU_NUM_UNITS = user_cfg.ALU_NUM_UNITS;
    cfg.ALU_RS_DEPTH = user_cfg.ALU_RS_DEPTH;
    cfg.ALU_SPILL_SKIP = user_cfg.ALU_SPILL_SKIP;
    cfg.ALU_RR_ARBITER = user_cfg.ALU_RR_ARBITER;
    cfg.MULT_NUM_UNITS = user_cfg.MULT_NUM_UNITS;
    cfg.MULT_RS_DEPTH = user_cfg.MULT_RS_DEPTH;
    cfg.LEN5_MULT_SERIAL = user_cfg.LEN5_MULT_SERIAL;
    cfg.MULT_PIPE_DEPTH = user_cfg.MULT_PIPE_DEPTH;
    cfg.MULT_RR_ARBITER = user_cfg.MULT_RR_ARBITER;
    cfg.DIV_NUM_UNITS = user_cfg.DIV_NUM_UNITS;
    cfg.DIV_RS_DEPTH = user_cfg.DIV_RS_DEPTH;
    cfg.DIV_RR_ARBITER = user_cfg.DIV_RR_ARBITER;
    cfg.FPU_NUM_UNITS = user_cfg.FPU_NUM_UNITS;
    cfg.FPU_RS_DEPTH = user_cfg.FPU_RS_DEPTH;
    cfg.FPU_RR_ARBITER = user_cfg.FPU_RR_ARBITER;
    cfg.FPU_PIPE_DEPTH = user_cfg.FPU_PIPE_DEPTH;
    cfg.FPU_PIPE_CONFIG = user_cfg.FPU_PIPE_CONFIG;
    cfg.FPU_SPILL_SKIP = user_cfg.FPU_SPILL_SKIP;
    cfg.BU_RS_DEPTH = user_cfg.BU_RS_DEPTH;
    cfg.BU_SPILL_SKIP = user_cfg.BU_SPILL_SKIP;
    cfg.BU_EX_RR_ARBITER = user_cfg.BU_EX_RR_ARBITER;
    cfg.BU_CDB_RR_ARBITER = user_cfg.BU_CDB_RR_ARBITER;
    cfg.BB_COMMIT_EN = user_cfg.BB_COMMIT_EN;
    cfg.BB_MERGE_MODE = user_cfg.BB_COMMIT_EN ? user_cfg.BB_MERGE_MODE : BB_MERGE_OFF;
    cfg.BB_DEPTH = user_cfg.BB_DEPTH;
    cfg.BB_MAX_INSTR = user_cfg.BB_MAX_INSTR;
    cfg.BB_MAX_STORES = user_cfg.BB_MAX_STORES;
    cfg.BB_DMEM_BASE = user_cfg.BB_DMEM_BASE;
    cfg.BB_DMEM_SIZE = user_cfg.BB_DMEM_SIZE;
    cfg.BB_LEGACY_MEM = user_cfg.BB_LEGACY_MEM;
    cfg.BB_SERIAL_ADDR = user_cfg.BB_SERIAL_ADDR;
    cfg.BB_EXIT_ADDR = user_cfg.BB_EXIT_ADDR;
    cfg.PHYS_REGS = user_cfg.PHYS_REGS;
    cfg.CHECKPOINT_DEPTH = user_cfg.CHECKPOINT_DEPTH;
    cfg.ROB_DEPTH = user_cfg.ROB_DEPTH;
    cfg.COMMIT_SPILL_SKIP = user_cfg.COMMIT_SPILL_SKIP;
    cfg.BPU_INIT_C2B = user_cfg.BPU_INIT_C2B;
    cfg.BP = user_cfg.BP;

    if (user_cfg.BP.BTQ_ALLOC_WIDTH == 0) cfg.BP.BTQ_ALLOC_WIDTH = user_cfg.BU_ISSUE_WIDTH;

    cfi_bound = cfi_window_bound(
        cfg.LEN5_MULTIPLE_ISSUES,
        cfg.IQ_DEPTH,
        cfg.ROB_DEPTH,
        cfg.BB_COMMIT_EN,
        cfg.BB_DEPTH,
        cfg.BB_MERGE_MODE != BB_MERGE_OFF,
        cfg.ISSUE_DECODE_SPILL_EN,
        cfg.COMMIT_SPILL_SKIP
    );
    cfg.CFI_ID_BITS = $clog2(2 * cfi_bound + 1);

    if (cfg.BP.HISTORY_CAPACITY == 0)
      cfg.BP.HISTORY_CAPACITY = 32'd1 << $clog2(cfg.BP.HISTORY_BITS + cfi_bound);

    cfg.LEN5_MULTIPLE_ISSUES_BITS = $clog2(user_cfg.LEN5_MULTIPLE_ISSUES);
    cfg.LWIDTH = 32 * user_cfg.LEN5_MULTIPLE_ISSUES;
    cfg.FLEN = user_cfg.LEN5_D_EN ? 64 : 32;
    cfg.LDBUFF_TAG_W = user_cfg.LDBUFF_DEPTH > 1 ? $clog2(user_cfg.LDBUFF_DEPTH) : 1;
    cfg.STBUFF_TAG_W = user_cfg.STBUFF_DEPTH > 1 ? $clog2(user_cfg.STBUFF_DEPTH) : 1;
    cfg.BUFF_IDX_LEN = cfg.LDBUFF_TAG_W > cfg.STBUFF_TAG_W ? cfg.LDBUFF_TAG_W : cfg.STBUFF_TAG_W;
    cfg.ROB_IDX_LEN = $clog2(user_cfg.ROB_DEPTH);
    cfg.COMMIT_UNIT_DEPTH = user_cfg.ROB_DEPTH;
    cfg.IQ_IDX_LEN = $clog2(user_cfg.IQ_DEPTH);
    cfg.MULT_EU_N = user_cfg.LEN5_M_EN ? 1 : 0;
    cfg.DIV_EU_N = user_cfg.LEN5_DIV_EN ? 1 : 0;
    cfg.FP_EU_N = (user_cfg.LEN5_D_EN | user_cfg.LEN5_F_EN) ? 1 : 0;
    cfg.EU_N = 3 + cfg.MULT_EU_N + cfg.DIV_EU_N + cfg.FP_EU_N;
    cfg.REGSTAT_CNT_W = $clog2(cfg.COMMIT_UNIT_DEPTH);
    cfg.IMEM_DATA_WIDTH = user_cfg.LEN5_MULTIPLE_ISSUES > 2 ? 32 * user_cfg.LEN5_MULTIPLE_ISSUES : 64;
    cfg.TAG_COUNT = 1 << cfg.BUFF_IDX_LEN;
    cfg.AXI_COUNT_WIDTH = $clog2((cfg.TAG_COUNT > user_cfg.FETCH_MEMIF_FIFO_DEPTH ? cfg.TAG_COUNT : user_cfg.FETCH_MEMIF_FIFO_DEPTH) + 1
        );

    return cfg;
  endfunction

  // --------------------
  // CONFIGURATION CHECKS
  // --------------------

  // Power of two check
  // ------------------
  function automatic bit positive_power_of_two(int unsigned n);
    return n != 0 && (n & (n - 1)) == 0;
  endfunction

  // Branch predictor checks
  // -----------------------
  function automatic bit check_branch_predictor(
      branch_predictor_cfg_t bp, int unsigned fetch_bits,
      int unsigned ras_depth, int unsigned issue_width
  );
    int unsigned bundle_bits, previous_history;

    bundle_bits = 2 + fetch_bits;

    if (!(bp.DIR_PRED inside {BP_OFF, BP_GSHARE, BP_TAGE}))
      $fatal(1, "Invalid branch direction predictor");
    if (bp.DIR_PRED != BP_OFF && !(bp.L0_EN || bp.L1_EN))
      $fatal(1, "A branch direction predictor requires L0 or L1");

    if (bp.L0_EN &&
        (!positive_power_of_two(bp.L0_ENTRIES) ||
         !(bp.L0_TAG_BITS inside {[1 : 64 - bundle_bits]}) ||
         bp.L0_OFFSET_BITS != BP_TARGET_OFFSET_BITS))
      $fatal(1, "Invalid L0 predictor geometry");

    if (bp.L1_EN &&
        (!positive_power_of_two(bp.L1_SETS) || !positive_power_of_two(bp.L1_WAYS) ||
         !(bp.L1_TAG_BITS inside {[1 : 64 - bundle_bits - $clog2(bp.L1_SETS)]}) ||
         bp.L1_OFFSET_BITS != BP_TARGET_OFFSET_BITS ||
         (bp.EBTB_ENTRIES != 0 &&
          (!positive_power_of_two(bp.EBTB_ENTRIES) || bp.EBTB_ENTRIES > bp.L1_SETS))))
      $fatal(1, "Invalid L1 or EBTB geometry");

    if (bp.DIR_PRED != BP_OFF &&
        (bp.HISTORY_BITS == 0 ||
         (bp.HISTORY_CAPACITY != 0 && !positive_power_of_two(bp.HISTORY_CAPACITY)) ||
         !positive_power_of_two(bp.DIR_ROWS) ||
         bp.DIR_CTR_BITS < 2))
      $fatal(1, "Invalid direction predictor geometry");

    if (bp.DIR_PRED == BP_TAGE) begin
      if ($isunknown(bp.TAGE_WEAK_POLICY))
        $fatal(1, "Invalid TAGE weak provider policy");

      if (!(bp.TAGE_N inside {[1 : MAX_TAGE_TABLES]}))
        $fatal(1, "Invalid TAGE table count");

      previous_history = 0;

      for (int unsigned i = 0; i < bp.TAGE_N; i++) begin
        if (!positive_power_of_two(bp.TAGE_TABLES[i].rows) ||
            !(bp.TAGE_TABLES[i].tag_bits inside
              {[1 : 64 - bundle_bits - $clog2(bp.TAGE_TABLES[i].rows)]}) ||
            bp.TAGE_TABLES[i].history_bits <= previous_history ||
            bp.TAGE_TABLES[i].history_bits > bp.HISTORY_BITS ||
            bp.TAGE_TABLES[i].counter_bits < 2 || bp.TAGE_TABLES[i].useful_bits == 0)
          $fatal(1, "Invalid TAGE table %0d geometry or history length", i);

        previous_history = bp.TAGE_TABLES[i].history_bits;
      end
    end

    if (bp.RAS_EN && !positive_power_of_two(ras_depth))
      $fatal(1, "Invalid RAS depth");

    if ((bp.L0_EN || bp.L1_EN || bp.DIR_PRED != BP_OFF) &&
        (!positive_power_of_two(bp.BTQ_DEPTH) ||
         !(bp.BTQ_ALLOC_WIDTH inside {[1 : issue_width]})))
      $fatal(1, "Invalid BTQ depth or allocation width");

    return 1'b1;
  endfunction

  // Common data bus checks
  // ----------------------
  function automatic bit check_cdb(len5_cfg unused_cfg);
    int unsigned unit_count[CDB_STATIONS];
    int unsigned rs_depth[CDB_STATIONS];
    int unsigned policy[CDB_STATIONS];
    logic [63:0] seen;
    logic [63:0][2:0] first_channel, first_rank;
    int unsigned station, port_idx;
    cdb_pair_t pair;

    if (unused_cfg.NUM_CDB == 0 || unused_cfg.NUM_CDB > CDB_CHANNELS)
      $fatal(1, "NUM_CDB must be in 1..8");
    if (unused_cfg.NUM_CDB > unused_cfg.ISSUE_WIDTH)
      $fatal(1, "NUM_CDB exceeds the number of PRF write ports (ISSUE_WIDTH)");

    unit_count = '{
        1, 1, 1, unused_cfg.ALU_NUM_UNITS,
        unused_cfg.LEN5_M_EN ? unused_cfg.MULT_NUM_UNITS : 0,
        unused_cfg.LEN5_DIV_EN ? unused_cfg.DIV_NUM_UNITS : 0,
        unused_cfg.LEN5_F_EN || unused_cfg.LEN5_D_EN ? unused_cfg.FPU_NUM_UNITS : 0
    };
    rs_depth = '{
        1, 1, 1, unused_cfg.ALU_RS_DEPTH, unused_cfg.MULT_RS_DEPTH, unused_cfg.DIV_RS_DEPTH, unused_cfg.FPU_RS_DEPTH
    };
    policy = '{
        EU_STATIC, EU_STATIC, EU_STATIC, unused_cfg.ALU_RESULT_POLICY, unused_cfg.MULT_RESULT_POLICY,
        unused_cfg.DIV_RESULT_POLICY, unused_cfg.FPU_RESULT_POLICY
    };

    seen          = '0;
    first_channel = '0;
    first_rank    = '0;

    for (int k = 0; k < CDB_CHANNELS; k++) begin
      bit padding;

      padding = 1'b0;

      for (int r = 0; r < CDB_RANKS; r++) begin
        pair     = unused_cfg.CDB_ROWS[k][r];
        station  = 32'(pair[2:0]) - 1;
        port_idx = 32'(pair[7:3]);

        if (pair == CDB_NONE) padding = 1'b1;
        else begin
          if (k >= unused_cfg.NUM_CDB) $fatal(1, "CDB[%0d] is outside NUM_CDB", k);
          if (padding) $fatal(1, "CDB[%0d] rank %0d follows NONE", k, r);
          if (station >= CDB_STATIONS || port_idx >= 8 || (station < 3 && port_idx != 0))
            $fatal(1, "CDB[%0d] rank %0d has an invalid station or local port", k, r);
          if (unit_count[station] == 0) $fatal(1, "CDB[%0d] rank %0d names a disabled station", k, r);
          if (seen[pair[5:0]])
            $fatal(1, "Duplicate CDB binding at CDB[%0d] rank %0d and CDB[%0d] rank %0d",
                   first_channel[pair[5:0]], first_rank[pair[5:0]], k, r);

          seen[pair[5:0]]          = 1'b1;
          first_channel[pair[5:0]] = 3'(k);
          first_rank[pair[5:0]]    = 3'(r);
        end
      end
    end

    for (int s = 0; s < CDB_STATIONS; s++) begin
      if (unit_count[s] != 0 && unused_cfg.CDB_OUTPUTS[s] == '0)
        $fatal(1, "Missing CDB path for enabled station %0d", s);
      if (policy[s] > RS_SHARED)
        $fatal(1, "Invalid result policy for station %0d", s);
      if (policy[s] == EU_STATIC && $countones(unused_cfg.CDB_OUTPUTS[s]) > unit_count[s])
        $fatal(1, "EU_STATIC needs at least one execution unit per output for station %0d", s);
      if (policy[s] != EU_STATIC && $countones(unused_cfg.CDB_OUTPUTS[s]) > rs_depth[s])
        $fatal(1, "RS selection needs at least one RS entry per output for station %0d", s);
    end

    return 1'b1;
  endfunction

  // Processor configuration checks
  // ------------------------------
  // Use explicit fatal checks so constant evaluation also rejects invalid builds without --assert.
  function automatic bit check_build(len5_cfg cfg, int rs_fifo_eu = -1);
    int unsigned depths          [3];
    int unsigned max_outstanding;
    bit          derived_valid;

    if (!check_cdb(cfg)) $fatal(1, "Invalid CDB configuration");

    // IDs follow expipe_pkg::issue_eu_t; that package depends on this one.
    // Operand count and payload shape are fixed by the validated FIFO role.
    if (rs_fifo_eu != -1 && !(rs_fifo_eu inside {[0 : 6]}))
      $fatal(1, "check_build: invalid RS FIFO execution unit");
    if (cfg.ALU_ISSUE_WIDTH < 1 || cfg.ALU_ISSUE_WIDTH > cfg.ISSUE_WIDTH)
      $fatal(1, "ALU_ISSUE_WIDTH must be in 1..ISSUE_WIDTH");
    if (cfg.ALU_USE_FIFO && (cfg.ALU_FIFO_DEPTH == 0 ||
        (cfg.ALU_FIFO_DEPTH & (cfg.ALU_FIFO_DEPTH - 1)) != 0))
      $fatal(1, "ALU_FIFO_DEPTH must be positive power of two");
    if (cfg.MULT_ISSUE_WIDTH < 1 || cfg.MULT_ISSUE_WIDTH > cfg.ISSUE_WIDTH)
      $fatal(1, "MULT_ISSUE_WIDTH must be in 1..ISSUE_WIDTH");
    if (cfg.MULT_USE_FIFO && (cfg.MULT_FIFO_DEPTH == 0 ||
        (cfg.MULT_FIFO_DEPTH & (cfg.MULT_FIFO_DEPTH - 1)) != 0))
      $fatal(1, "MULT_FIFO_DEPTH must be positive power of two");
    if (cfg.DIV_ISSUE_WIDTH < 1 || cfg.DIV_ISSUE_WIDTH > cfg.ISSUE_WIDTH)
      $fatal(1, "DIV_ISSUE_WIDTH must be in 1..ISSUE_WIDTH");
    if (cfg.DIV_USE_FIFO && (cfg.DIV_FIFO_DEPTH == 0 ||
        (cfg.DIV_FIFO_DEPTH & (cfg.DIV_FIFO_DEPTH - 1)) != 0))
      $fatal(1, "DIV_FIFO_DEPTH must be positive power of two");
    if (cfg.FPU_ISSUE_WIDTH < 1 || cfg.FPU_ISSUE_WIDTH > cfg.ISSUE_WIDTH)
      $fatal(1, "FPU_ISSUE_WIDTH must be in 1..ISSUE_WIDTH");
    if (cfg.FPU_PIPE_CONFIG > 3)
      $fatal(1, "FPU_PIPE_CONFIG must be in 0..3");
    if (cfg.FPU_USE_FIFO && (cfg.FPU_FIFO_DEPTH == 0 ||
        (cfg.FPU_FIFO_DEPTH & (cfg.FPU_FIFO_DEPTH - 1)) != 0))
      $fatal(1, "FPU_FIFO_DEPTH must be positive power of two");
    if (cfg.BU_ISSUE_WIDTH < 1 || cfg.BU_ISSUE_WIDTH > cfg.ISSUE_WIDTH)
      $fatal(1, "BU_ISSUE_WIDTH must be in 1..ISSUE_WIDTH");
    if (cfg.BU_USE_FIFO && (cfg.BU_FIFO_DEPTH == 0 ||
        (cfg.BU_FIFO_DEPTH & (cfg.BU_FIFO_DEPTH - 1)) != 0))
      $fatal(1, "BU_FIFO_DEPTH must be positive power of two");
    if (cfg.BU_RS_DEPTH == 0 || (cfg.BU_RS_DEPTH & (cfg.BU_RS_DEPTH - 1)) != 0)
      $fatal(1, "BU_RS_DEPTH must be a positive power of two");
    if (cfg.LSU_ISSUE_WIDTH < 1 || cfg.LSU_ISSUE_WIDTH > cfg.ISSUE_WIDTH)
      $fatal(1, "LSU_ISSUE_WIDTH must be in 1..ISSUE_WIDTH");
    if (cfg.LDBUFF_ISSUE_WIDTH < 1 || cfg.LDBUFF_ISSUE_WIDTH > cfg.LSU_ISSUE_WIDTH)
      $fatal(1, "LDBUFF_ISSUE_WIDTH must be in 1..LSU_ISSUE_WIDTH");
    if (cfg.STBUFF_ISSUE_WIDTH < 1 || cfg.STBUFF_ISSUE_WIDTH > cfg.LSU_ISSUE_WIDTH)
      $fatal(1, "STBUFF_ISSUE_WIDTH must be in 1..LSU_ISSUE_WIDTH");
    if (cfg.LSU_USE_FIFO && (cfg.LSU_FIFO_DEPTH == 0 ||
        (cfg.LSU_FIFO_DEPTH & (cfg.LSU_FIFO_DEPTH - 1)) != 0))
      $fatal(1, "LSU_FIFO_DEPTH must be positive power of two");
    if ($isunknown(cfg)) $fatal(1, "check_build: LEN5 configuration contains unknown bits");
    if (!(cfg.LEN5_MULTIPLE_ISSUES inside {1, 2, 4, 8}))
      $fatal(1, "check_build: LEN5_MULTIPLE_ISSUES must be 1, 2, 4 or 8");
    if (cfg.ISSUE_WIDTH == 0 || (cfg.ISSUE_WIDTH & (cfg.ISSUE_WIDTH - 1)) != 0)
      $fatal(1, "check_build: ISSUE_WIDTH must be a positive power of two");
    if (cfg.BOOT_VM_MODE > SV48) $fatal(1, "check_build: invalid BOOT_VM_MODE");
    if (cfg.LEN5_C_EN || cfg.LEN5_A_EN)
      $fatal(1, "check_build: compressed and atomic instructions are currently unsupported");
    if (cfg.FETCH_MEMIF_FIFO_DEPTH == 0 ||
        (cfg.FETCH_MEMIF_FIFO_DEPTH & (cfg.FETCH_MEMIF_FIFO_DEPTH - 1)) != 0)
      $fatal(1, "check_build: FETCH_MEMIF_FIFO_DEPTH must be a positive power of two");
    if (cfg.IQ_DEPTH < 2) $fatal(1, "check_build: IQ_DEPTH must be at least two");
    if (cfg.ALU_NUM_UNITS == 0 || (cfg.LEN5_M_EN && cfg.MULT_NUM_UNITS == 0) ||
        (cfg.LEN5_DIV_EN && cfg.DIV_NUM_UNITS == 0) ||
        ((cfg.LEN5_F_EN || cfg.LEN5_D_EN) && cfg.FPU_NUM_UNITS == 0))
      $fatal(
          1, "check_build: enabled execution-unit categories require at least one physical unit"
      );
    if (cfg.LDBUFF_DEPTH == 0 || (cfg.LDBUFF_DEPTH & (cfg.LDBUFF_DEPTH - 1)) != 0)
      $fatal(1, "check_build: LDBUFF_DEPTH must be a positive power of two");
    if (cfg.STBUFF_DEPTH == 0 || (cfg.STBUFF_DEPTH & (cfg.STBUFF_DEPTH - 1)) != 0)
      $fatal(1, "check_build: STBUFF_DEPTH must be a positive power of two");

    if (cfg.BB_MERGE_MODE > BB_MERGE_FORWARD)
      $fatal(1, "BB_MERGE_MODE must be 0, 1 or 2");
    if (cfg.BB_DEPTH < 2)
      $fatal(1, "BB_DEPTH must be at least two");
    if (cfg.BB_MAX_INSTR == 0)
      $fatal(1, "BB_MAX_INSTR must be positive");
    if (cfg.BB_MAX_STORES == 0 || cfg.BB_MAX_STORES > cfg.BB_MAX_INSTR)
      $fatal(1, "BB_MAX_STORES must be in [1, BB_MAX_INSTR]");

    // After all 63 writable registers are mapped, one spare guarantees progress.
    if (cfg.PHYS_REGS < 64)
      $fatal(1, "PHYS_REGS must be at least 64");
    if (cfg.CHECKPOINT_DEPTH == 0)
      $fatal(1, "CHECKPOINT_DEPTH must be positive");
    if (cfg.ROB_DEPTH <= cfg.ISSUE_WIDTH || (cfg.ROB_DEPTH & (cfg.ROB_DEPTH - 1)) != 0)
      $fatal(1, "ROB_DEPTH must be a power of two greater than ISSUE_WIDTH");

    depths = '{cfg.ALU_RS_DEPTH, cfg.BU_RS_DEPTH, cfg.ROB_DEPTH};

    foreach (depths[i]) begin
      if (depths[i] < 2)
        $fatal(1, "check_build: ROB and reservation-station depths must be at least two");
    end

    if ((cfg.LEN5_M_EN && cfg.MULT_RS_DEPTH < 2) ||
        (cfg.LEN5_DIV_EN && cfg.DIV_RS_DEPTH < 2) ||
        ((cfg.LEN5_F_EN || cfg.LEN5_D_EN) && cfg.FPU_RS_DEPTH < 2))
      $fatal(
          1,
          "check_build: enabled execution units require reservation-station depths of at least two"
      );
    if (cfg.MAX_EU_N < 6)
      $fatal(
          1,
          "check_build: MAX_EU_N must accommodate all six architectural execution-unit identifiers"
      );
    if (cfg.BPU_HLEN <= cfg.LEN5_MULTIPLE_ISSUES_BITS || cfg.BPU_HLEN >= 32 ||
        cfg.BPU_BTB_BITS == 0 || cfg.BPU_BTB_BITS >= 32)
      $fatal(1, "check_build: invalid BPU_HLEN or BPU_BTB_BITS");

    if (!check_branch_predictor(
            cfg.BP, cfg.LEN5_MULTIPLE_ISSUES_BITS, cfg.RAS_DEPTH, cfg.ISSUE_WIDTH
        ))
      return 1'b0;
    if (cfg.BP.DIR_PRED != BP_OFF &&
        cfg.BP.HISTORY_CAPACITY < cfg.BP.HISTORY_BITS + cfi_window_bound(
            cfg.LEN5_MULTIPLE_ISSUES,
            cfg.IQ_DEPTH,
            cfg.ROB_DEPTH,
            cfg.BB_COMMIT_EN,
            cfg.BB_DEPTH,
            cfg.BB_MERGE_MODE != BB_MERGE_OFF,
            cfg.ISSUE_DECODE_SPILL_EN,
            cfg.COMMIT_SPILL_SKIP
        ))
      $fatal(1, "History ring must cover the history window and all unconfirmed CFIs");

    derived_valid = cfg.LEN5_MULTIPLE_ISSUES_BITS == $clog2(cfg.LEN5_MULTIPLE_ISSUES);
    derived_valid &= cfg.LWIDTH == 32 * cfg.LEN5_MULTIPLE_ISSUES;
    derived_valid &= cfg.FLEN == (cfg.LEN5_D_EN ? 64 : 32);
    derived_valid &= cfg.LDBUFF_TAG_W == (cfg.LDBUFF_DEPTH > 1 ? $clog2(cfg.LDBUFF_DEPTH) : 1);
    derived_valid &= cfg.STBUFF_TAG_W == (cfg.STBUFF_DEPTH > 1 ? $clog2(cfg.STBUFF_DEPTH) : 1);
    derived_valid &= cfg.BUFF_IDX_LEN == (cfg.LDBUFF_TAG_W > cfg.STBUFF_TAG_W ? cfg.LDBUFF_TAG_W : cfg.STBUFF_TAG_W);
    derived_valid &= cfg.ROB_IDX_LEN == $clog2(cfg.ROB_DEPTH);
    derived_valid &= cfg.COMMIT_UNIT_DEPTH == cfg.ROB_DEPTH;
    derived_valid &= cfg.IQ_IDX_LEN == $clog2(cfg.IQ_DEPTH);
    derived_valid &= cfg.REGSTAT_CNT_W == $clog2(cfg.COMMIT_UNIT_DEPTH);
    derived_valid &= cfg.MULT_EU_N == (cfg.LEN5_M_EN ? 1 : 0);
    derived_valid &= cfg.DIV_EU_N == (cfg.LEN5_DIV_EN ? 1 : 0);
    derived_valid &= cfg.FP_EU_N == ((cfg.LEN5_F_EN || cfg.LEN5_D_EN) ? 1 : 0);
    derived_valid &= cfg.EU_N == 3 + cfg.MULT_EU_N + cfg.DIV_EU_N + cfg.FP_EU_N;
    derived_valid &= cfg.IMEM_DATA_WIDTH == (cfg.LEN5_MULTIPLE_ISSUES > 2 ? 32 * cfg.LEN5_MULTIPLE_ISSUES : 64);
    derived_valid &= cfg.TAG_COUNT == (1 << cfg.BUFF_IDX_LEN);
    max_outstanding = cfg.TAG_COUNT > cfg.FETCH_MEMIF_FIFO_DEPTH ? cfg.TAG_COUNT : cfg.FETCH_MEMIF_FIFO_DEPTH;
    derived_valid &= cfg.AXI_COUNT_WIDTH == $clog2(max_outstanding + 1);

    if (!derived_valid)
      $fatal(
          1, "check_build: inconsistent derived LEN5 fields; construct Len5Cfg with build_config()"
      );

    return 1'b1;
  endfunction

  localparam len5_cfg DEFAULT_LEN5_CFG = build_config(DEFAULT_LEN5_USER_CFG);
endpackage
